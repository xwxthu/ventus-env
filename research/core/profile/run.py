#!/usr/bin/env python3
"""Single-warp, paired Linux profiling of RTL, GVM and optional GVM coverage.

Build only the guest assembly and a tiny launcher. Record equal-seed runs of
each configuration in a randomized balanced order. See README.md for scope.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import re
import resource
import struct
import subprocess
import sys
import time

from analyze import summarize

ROOT = Path(__file__).resolve().parent
ARMS = ("rtl", "base", "off", "on")


def now():
    return datetime.now(timezone.utc).isoformat()


def write(path, data):
    with path.open("x") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def cpu_topology(cpus):
    result = {}
    for i in sorted(cpus):
        root = Path(f"/sys/devices/system/cpu/cpu{i}")
        result[i] = dict(node=next(root.glob("node*")).name,
                         siblings=(root/"topology/thread_siblings_list").read_text().strip())
    if len(result) != 8 or len({v["siblings"] for v in result.values()}) != 8:
        raise ValueError("Choose eight logical CPU IDs on distinct physical cores")
    if len({v["node"] for v in result.values()}) != 1:
        raise ValueError("Use a single NUMA node")
    return result


def cpu_snapshot(cpus):
    fields = {f"cpu{i}" for i in cpus}
    data = {x[0]: list(map(int, x[1:9])) for line in Path("/proc/stat").read_text().splitlines()
            if (x := line.split()) and x[0] in fields}
    return dict(utc=now(), load=os.getloadavg(), per_cpu_ticks=data)


def schedule(seed, repeats):
    if repeats < 4 or repeats % 4:
        raise ValueError("Number of recorded blocks must be a positive multiple of 4")
    rng = random.Random(seed)
    warmup = list(ARMS)
    rng.shuffle(warmup)
    result = [warmup]
    for _ in range(repeats // 4):
        names = list(ARMS)
        rng.shuffle(names)
        rows = [[names[(n + offset) % 4] for n in (0, 1, 3, 2)] for offset in range(4)]
        rng.shuffle(rows)
        result.extend(rows)
    return result


def make_data(rounds, seed):
    rng = random.Random(seed)
    inputs = [0, 0xffffffff, 0x80000000, 0x7fffffff] + [rng.getrandbits(32) for _ in range(28)]
    result = []
    for lane, x in enumerate(inputs):
        for _ in range(rounds):
            t = (x + lane + 1) & 0xffffffff
            x = t ^ (t >> 7)
        result.append(x)
    return struct.pack("<32I", *inputs), struct.pack("<64I", *inputs, *result)


def environment(prefix, seed):
    return {**{k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ},
            "LC_ALL": "C", "VENTUS_INSTALL_PREFIX": str(prefix),
            "LD_LIBRARY_PATH": str(prefix/"lib"), "VENTUS_SPIKE_LOG": "0",
            "VENTUS_VERILATOR_SEED": str(seed)}


def expected_libs(arm, prefix, overlay, base_overlay=None):
    libs = prefix/"lib"
    paths = [libs/"libauto_select_driver.so"]
    if arm == "rtl":
        paths += [libs/"librtlsim_driver.so", libs/"libVentusRTL-nocache.so"]
    else:
        impl = (base_overlay or prefix) if arm == "base" else overlay
        paths += [libs/"libgvm_driver.so", libs/"libgvmref.so", impl/"lib/libVentusGVM-nocache.so"]
    return sorted({str(p.resolve(strict=True)) for p in paths})


def build(args):
    prefix, out = args.prefix, args.out
    env = environment(prefix, args.seed)
    inputs, answer = make_data(args.rounds, args.seed)
    (out/"input.bin").write_bytes(inputs)
    (out/"expected.bin").write_bytes(answer)
    linker = prefix/"lib/ldscripts/ventus/elf32lriscv.ld"
    commands = [
        ["c++", "-O2", "-std=c++17", "-I", prefix/"include", ROOT/"loader.cc",
         "-L", prefix/"lib", "-lventus_driver", "-o", "loader"],
        [prefix/"bin/clang", "-target", "riscv32", "-mcpu=ventus-gpgpu",
         f"-DROUNDS={args.rounds}", ROOT/"work.S", "-nostdlib", "-Wl,-T," + str(linker),
         "-o", "kernel.riscv"],
        [prefix/"bin/llvm-objdump", "-d", "--mattr=+v,+zfinx", "kernel.riscv"]]
    with (out/"build.log").open("x") as log, (out/"kernel.dump").open("x") as listing:
        for cmd in commands:
            print(json.dumps(list(map(str, cmd))), file=log, flush=True)
            subprocess.run(cmd, cwd=out, env=env, stdout=listing if cmd is commands[-1] else log,
                           stderr=log, check=True)
    asm = (out/"kernel.dump").read_text()
    if any(f"{addr} <{name}>:" not in asm for addr, name in (
            ("80000000", "_start"), ("80000018", "probe"), ("80000030", "again"))):
        raise RuntimeError("Unexpected assembly layout")
    if len(re.findall("^8000[0-9a-f]{4}:", asm, re.M)) != 21:
        raise RuntimeError("Unexpected static instruction count")
    return commands


def process(arm, wd, args, *, settings=None):
    env = environment(args.prefix, args.seed)
    env["VENTUS_BACKEND"] = "rtl-no-cache" if arm == "rtl" else "gvm-no-cache"
    if arm in ("on", "off"):
        env["LD_LIBRARY_PATH"] = f"{args.overlay}/lib:" + env["LD_LIBRARY_PATH"]
    if arm == "base" and args.base_overlay:
        env["LD_LIBRARY_PATH"] = f"{args.base_overlay}/lib:" + env["LD_LIBRARY_PATH"]
    if arm == "on":
        env["VENTUS_GVM_COVERAGE"] = str(wd/"coverage.jsonl")
    if settings:
        env.update(settings)
    cmd = ["/usr/bin/time", "-o", "resources.txt", "-f", "%M %c %w %F %R",
           "timeout", "-k", "5s", f"{args.timeout}s", str(args.out/"loader"), "80000018"]
    write(wd/"run.json", dict(command=cmd, env={k:v for k,v in env.items() if k not in ("PATH","HOME")}))
    with (wd/"sim.log").open("xb") as log:
        start = cpu_snapshot(args.cpus)
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        t0 = time.monotonic()
        status = subprocess.run(cmd, cwd=wd, env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT)
        elapsed = time.monotonic() - t0
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        end = cpu_snapshot(args.cpus)
    usage = dict(start=start, end=end, wall_s=elapsed, rc=status.returncode,
                 user_s=after.ru_utime-before.ru_utime, system_s=after.ru_stime-before.ru_stime)
    usage["cpu_s"] = usage["user_s"] + usage["system_s"]
    if not status.returncode:
        rss, preempt, voluntary, major, minor = map(int, (wd/"resources.txt").read_text().split())
        launch_wall, launch_cpu = map(int, (wd/"launch.txt").read_text().split())
        usage.update(peak_kib=rss, preemptions=preempt, voluntary=voluntary,
                     faults_major=major, faults_minor=minor, launch_wall_s=launch_wall/1e6,
                     launch_cpu_s=launch_cpu/1e6)
    return usage


def facts(wd, backend, cfg):
    is_gvm = backend != "rtl"
    log = (wd/"sim.log").read_text(errors="replace")
    issued = re.findall(r"\[TESTCASE TOTAL\] \[INST\+CYCLE\] total issued\s*:\s*(\d+)", log)
    active = re.findall(r"\[TESTCASE TOTAL\] \[INST\+CYCLE\] active cycles\s*:\s*(\d+)", log)
    retire = re.findall(r"GVM retire: .*?dispatch_id: (\d+), pc: (0x[0-9a-f]+), insn: (0x[0-9a-f]+)", log)
    problems = []
    n = cfg["rounds"]
    if issued != [str(5*n+16)] or len(active) != 1 or int(active[0]) < 1:
        problems.append("missing counters or wrong issue count")
    if re.search(r"GVM (?:ERROR|WARN|INTERNAL error)|UNDEFINED INSTRUCTION", log, re.I):
        problems.append("diagnostic")
    expected = [] if not is_gvm else list(range(1, 5*n+16))
    if [int(row[0]) for row in retire] != expected:
        problems.append("unmatched GVM retirement sequence")
    sig = hashlib.sha256(json.dumps(retire).encode()).hexdigest()
    libs = sorted({line for line in (wd/"libraries.txt").read_text().splitlines()
                   if re.search(r"/lib(?:Ventus|gvmref|.*_driver\.so|spike_main)", line)})
    if libs != cfg["libraries"][backend]:
        problems.append("unexpected loaded libraries")
    pins = (wd/"pins.txt").read_text().splitlines()
    if pins[0] != "threads 8 cpus 8" or [int(line.split()[1]) for line in pins[1:]] != cfg["cpus"]:
        problems.append("wrong affinity")
    result = sha(wd/"result.bin")
    if result != cfg["digests"]["expected.bin"]:
        problems.append("memory contents")
    for name in ("kernel.riscv", "input.bin"):
        if sha(wd/name) != cfg["digests"][name]:
            problems.append(f"{name} changed")
    path = wd/"coverage.jsonl"
    metrics = None
    if backend == "on":
        coverage = json.loads(path.read_text())
        metrics = coverage["totals"]
        expected_stats = dict(tracked=5*n+15, retired=5*n+15, compared=4*n+13, passed=4*n+13,
                              skipped=n+2, unknown=0, failed=0, pending=0, unretired=0)
        if (coverage["schema"] != "ventus.gvm.coverage" or coverage["event"] != "finish" or
                coverage["backend"] != "gvm-no-cache" or coverage["pc_mismatches"] != 0 or
                coverage["dispatch_events"] != 5*n+16 or coverage["endprg"] != 1 or
                any(metrics[k] != v for k,v in expected_stats.items())):
            problems.append("coverage")
    elif path.exists():
        problems.append("coverage should be disabled")
    return dict(problems=problems, ok=not problems, libraries=libs, result_sha256=result,
                issued=int(issued[0]) if issued else None, active_cycles=int(active[0]) if active else None,
                retired=len(retire), retire_sha256=sig if is_gvm else None, metrics=metrics,
                log_bytes=(wd/"sim.log").stat().st_size, log_sha256=sha(wd/"sim.log"))


def main(args):
    out = args.out
    if not (1 <= args.rounds <= 2047 and args.timeout >= 5 and 1 <= args.seed <= 2147483647):
        raise ValueError("Use 1..2047 rounds, timeout >=5 seconds, positive 31-bit seed")
    order = schedule(args.seed, args.repeats)
    cpus = args.cpus
    if not set(cpus).issubset(os.sched_getaffinity(0)):
        raise ValueError("CPUs must be a subset of the current affinity")
    topology = cpu_topology(cpus)
    os.sched_setaffinity(0, set(cpus))
    os.nice(max(0, 13-os.nice(0)))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    out.mkdir()
    libraries = {arm: expected_libs(arm, args.prefix, args.overlay, args.base_overlay) for arm in ARMS}
    lib_checks = {name: sha(Path(name)) for group in libraries.values() for name in group}
    sources = {name: sha(ROOT/name) for name in ("run.py", "loader.cc", "work.S", "analyze.py")}
    build(args)
    cfg = dict(start=now(), argv=sys.argv, cpus=cpus, topology=topology, load=os.getloadavg(),
               base_overlay=str(args.base_overlay) if args.base_overlay else None,
               nice=os.nice(0), seed=args.seed, rounds=args.rounds, timeout=args.timeout,
               order=order, warmup_blocks=1, libraries=libraries, library_sha256=lib_checks,
               sources=sources, digests={name: sha(out/name) for name in
               ("loader","kernel.riscv","input.bin","expected.bin","kernel.dump")})
    write(out/"plan.json", cfg)
    with (out/"records.jsonl").open("x") as records:
        for i, group in enumerate(order):
            for j, arm in enumerate(group):
                wd = out/f"{i:03d}-{j}-{arm}"
                wd.mkdir()
                for name in ("kernel.riscv","input.bin"):
                    (wd/name).symlink_to("../"+name)
                row = dict(folder=wd.name, warmup=i == 0, block=i, position=j, arm=arm)
                row.update(process(arm, wd, args))
                try:
                    if row["rc"]:
                        raise ValueError(f"exit {row['rc']}")
                    row.update(facts(wd, arm, cfg))
                except (ValueError, IndexError, KeyError, OSError) as error:
                    row.update(ok=False, problems=[str(error)])
                write(wd/"record.json", row)
                print(json.dumps(row), file=records, flush=True)
                print(wd.name, row["ok"], round(row["wall_s"], 3), row["problems"], flush=True)
    if any(sha(Path(name)) != digest for name, digest in lib_checks.items()):
        raise ValueError("Loaded library changed during the experiment")
    write(out/"finished.json", dict(end=now(), load=os.getloadavg()))
    result = summarize(out)
    write(out/"summary.json", result)
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prefix", type=Path, required=True, help="Built baseline Ventus installation")
    p.add_argument("--overlay", type=Path, required=True, help="Instrumented GVM overlay")
    p.add_argument("--base-overlay", type=Path, help="Use an isolated corrected baseline instead of stock")
    p.add_argument("--cpus", required=True, help="Eight comma-separated CPU IDs on the same NUMA node")
    p.add_argument("--seed", type=int, default=10086)
    p.add_argument("--rounds", type=int, default=96)
    p.add_argument("--repeats", type=int, default=12)
    p.add_argument("--timeout", type=int, default=60)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    args.cpus = sorted(map(int, args.cpus.split(",")))
    args.out, args.prefix, args.overlay = (v.resolve() for v in (args.out, args.prefix, args.overlay))
    if args.base_overlay:
        args.base_overlay = args.base_overlay.resolve()
    sys.exit(main(args))
