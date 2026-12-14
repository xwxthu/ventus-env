#!/usr/bin/env python3
"""Assemble H01 probes, inspect their opcodes and check writeback, diagnostics and memory."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import struct
import subprocess
import sys

from cases import CASES, DEFAULT, WORDS

ROOT = Path(__file__).resolve().parent
BACKENDS = ("spike", "rtl", "rtl-no-cache", "gvm", "gvm-no-cache")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def libraries(args):
    lib = args.prefix / "lib"
    kind = args.backend.split("-")[0]
    drv = {"spike": "spike", "rtl": "rtlsim", "gvm": "gvm"}[kind]
    required = [lib / "libventus_driver.so", lib / f"lib{drv}_driver.so"]
    if kind == "spike":
        if args.overlay or args.expect == "regressed":
            raise ValueError("Spike is a software reference. Use the prefix without overlay.")
        return [*required, lib / "libspike_main.so"], str(lib)
    if kind == "gvm":
        required.append(lib / "libgvmref.so")
    variant = "nocache" if args.backend.endswith("-no-cache") else "withcache"
    base = args.overlay / "lib" if args.overlay else lib
    if args.overlay and any((base / p.name).exists() for p in required):
        raise ValueError("An overlay must not replace drivers or the GVM reference")
    soname = f"libVentus{kind.upper()}-{variant}.so"
    path = os.pathsep.join(map(str, [base, lib])) if args.overlay else str(lib)
    return [*required, base / soname], path


def build(cmd, directory, env, output=None):
    with (directory / "build.log").open("a") as log:
        print(json.dumps(list(map(str, cmd))), file=log, flush=True)
        subprocess.run(cmd, cwd=directory, env=env, check=True, stderr=log, stdout=output or log)


def assemble(case, directory, prefix, env):
    tools = prefix / "bin"
    linker = prefix / "lib/ldscripts/ventus/elf32lriscv.ld"
    build([tools / "clang", "-target", "riscv32", "-mcpu=ventus-gpgpu", *case.flags,
           ROOT / "start.S", ROOT / "probe.S", "-nostdlib", "-Wl,-T," + str(linker),
           "-o", "kernel.riscv"], directory, env)
    dump = directory / "kernel.dump"
    with dump.open("w") as out:
        build([tools / "llvm-objdump", "-d", "--mattr=+v,+zfinx", "kernel.riscv"],
              directory, env, out)
    listing = dump.read_text()
    symbols = {s: int(addr, 16) for addr, s in re.findall(r"^([0-9a-f]+) <(\w+)>:", listing, re.M)}
    code = {int(addr, 16): int.from_bytes(bytes.fromhex(word), "little")
            for addr, word in re.findall(r"^([0-9a-f]+):\s*((?:[0-9a-f]{2}\s+){4})", listing, re.M)}
    pc = symbols["subject"]
    prev = code[pc-4]
    valid = (prev & 0x707f) != 0x200b if case.plain else prev == (0x200b | (case.prefix << 20))
    if not valid or symbols["_start"] != 0x80000000 or code[pc] != case.insn:
        raise ValueError(f"Unexpected entry, extension or subject encoding in {dump}")
    return f'{symbols["probe"]:08x}', f"0x{pc:08x}"


def launch(directory, entry, env, timeout):
    command = [directory.parent / "loader", entry]
    env = dict(env, VENTUS_GVM_COVERAGE=str(directory / "metrics.jsonl"))
    (directory / "command.json").write_text(json.dumps(list(map(str, command))) + "\n")
    with (directory / "sim.log").open("wb") as log:
        proc = subprocess.Popen(command, cwd=directory, env=env, stdout=log,
                                stderr=log, start_new_session=True)
        try:
            return proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            return None


def analyze(lines, case, pc):
    word = f"0x{case.insn:08x}"
    wb = re.compile(rf"\bsm\s+0\s+warp\s+0\s+{pc}\s+{word}\s+v\s*(\d+)\s+([01]+)\s+(.+)")
    idx = re.compile(r"DUT reg_idx: (\d+), REF reg_idx: (\d+), DUT mask: ([01]+), REF mask: ([01]+)")
    writes, errors, retired, hit = [], [], 0, False
    alarm_time, hang = None, None
    for line in lines:
        stalled = re.search(r"PMU watchdog detected HANG: no issue/memory progress for (\d+) time units, "
                            r"time=(\d+), issued=(\d+), mem_issued=(\d+)", line)
        if stalled:
            hang = dict(zip(("interval", "time", "issued", "mem_issued"), map(int, stalled.groups())))
        match = wb.search(line)
        if match:
            rd, mask, values = match.groups()
            data = tuple(int(w, 16) for w in reversed(values.split()))
            writes.append((int(rd), mask == "1" * 32, data == case.writeback()))
        if "GVM retire:" in line and f"pc: {pc}, insn: {word}" in line:
            retired += 1
        if any(s in line for s in ("GVM ERROR", "GVM INTERNAL", "GVM FATAL", "UNDEFINED")):
            errors.append(line.strip())
            match = idx.search(line)
            if match and "GVM ERROR[VREG]" in line and f"pc {pc}, insn {word}," in line:
                hit |= match.groups() == (str(case.low), str(case.vd), "1" * 32, "1" * 32)
                stamp = re.search(r"\]@(\d+) ", line)
                if hit and stamp and alarm_time is None:
                    alarm_time = int(stamp[1])
    rd, mask_ok, data_ok = writes[0] if len(writes) == 1 else (None, False, False)
    return dict(dut_vd=rd, mask_ok=mask_ok, data_ok=data_ok, writes=len(writes), retired=retired,
                errors=len(errors), first_error=errors[0] if errors else None, index_alarm=hit,
                alarm_time=alarm_time, hang=hang)


def evaluate(args, name, directory, env, required):
    case = CASES[name]
    directory.mkdir()
    entry, pc = assemble(case, directory, args.prefix, env)
    block = struct.pack("<32I", *WORDS)
    (directory / "input.bin").write_bytes(block)
    rc = launch(directory, entry, env, args.timeout)
    maps = directory / "libraries.txt"
    mapped = set(maps.read_text().splitlines()) if maps.exists() else set()
    missing = [p.name for p in required if str(p.resolve()) not in mapped]
    with (directory / "sim.log").open(errors="replace") as lines:
        diag = analyze(lines, case, pc)
    actual = directory / "result.bin"
    data = actual.read_bytes() if actual.exists() else b""
    outputs = struct.unpack("<32I", data[128:]) if len(data) == 256 else None
    clean, bad = case.output(False), case.output(True)
    final = "missing"
    if outputs is not None:
        final = "clean" if outputs == clean else "alias" if outputs == bad else "other"
    is_gvm = args.backend.startswith("gvm")
    stalled = args.expect == "stalled"
    regressed = (args.expect == "regressed" or stalled) and case.activates
    expected = bad if regressed else clean
    ok = rc == 0 and not missing and len(data) == 256 and data[:128] == block
    metrics = directory / "metrics.jsonl"
    coverage = json.loads(metrics.read_text()) if metrics.exists() else None
    if stalled:
        ok = rc == 1 and not missing and not actual.exists() and diag["hang"] is not None
        # The pinned Verilator drivers sample PMU counters every five simulation
        # units. An off-grid threshold first becomes observable at the next sample.
        ok = ok and diag["hang"]["interval"] == ((args.watchdog + 4) // 5) * 5
    if args.expect != "observe":
        ok &= outputs == expected
        if args.backend != "spike":
            ok &= diag["mask_ok"] and diag["data_ok"]
            ok &= diag["dut_vd"] == (case.low if regressed else case.vd)
        if is_gvm:
            ok &= diag["retired"] == 1
            ok &= (diag["hang"] is not None) == stalled
        alarm = is_gvm and regressed and args.comparator == "fixed"
        ok &= diag["errors"] == int(alarm) and diag["index_alarm"] == alarm
        if is_gvm and args.comparator != "legacy":
            if coverage is None:
                ok = False
            else:
                totals = coverage["totals"]
                ok &= coverage["event"] == ("sim_error" if stalled else "finish")
                ok &= coverage["fp_repair_calls"] == 0 and coverage["endprg"] == int(not stalled)
                ok &= totals["failed"] == int(alarm) and totals["compared"] > 0
                ok &= totals["passed"] + totals["failed"] == totals["compared"]
                ok &= all(totals[k] == 0 for k in ("pending", "unretired", "discarded_pending",
                                                   "discarded_unretired"))
    if args.backend == "spike":
        diag.update(mask_ok=None, data_ok=None, writes=None)
    if not is_gvm:
        diag.update(retired=None, index_alarm=None)
    return dict(case=name, vd=case.vd, source=case.source, observe=case.observe, op=case.op,
                pc=pc, insn=f"0x{case.insn:08x}", injected_site=case.activates,
                exit_code=rc, timeout=rc is None, missing_libs=missing, final=final,
                changed_lanes=sum(a != b for a, b in zip(outputs, clean)) if outputs else None,
                input_sha256=digest(directory / "input.bin"),
                kernel_sha256=digest(directory / "kernel.riscv"),
                output_sha256=digest(actual) if actual.exists() else None,
                coverage=coverage["totals"] if coverage else None,
                coverage_file=metrics.name if metrics.exists() else None, **diag, ok=ok)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, required=True)
    parser.add_argument("--overlay", type=Path, help="root containing lib/libVentus*.so")
    parser.add_argument("--backend", required=True, choices=BACKENDS)
    parser.add_argument("--case", action="append", choices=CASES, help="repeatable, default excludes direct33")
    parser.add_argument("--expect", choices=("clean", "regressed", "observe", "stalled"), default="clean")
    parser.add_argument("--comparator", choices=("legacy", "fixed", "mask-only"), default="legacy")
    parser.add_argument("--watchdog", type=int, help="PMU inactivity interval for direct33, in simulator ticks")
    parser.add_argument("--trace-end", type=int, help="capture a local FST through this simulation time")
    parser.add_argument("--seed", type=int, default=10086)
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    prefix = args.prefix = args.prefix.resolve()
    if args.overlay:
        args.overlay = args.overlay.resolve()
    required, libs = libraries(args)
    tests = list(dict.fromkeys(args.case or DEFAULT))
    if args.expect == "regressed" and "direct33" in tests:
        parser.error("direct33 reads a potentially blocked register. Use --expect observe separately.")
    if args.watchdog or args.trace_end or args.expect == "stalled":
        if tests != ["direct33"] or not args.backend.startswith("gvm") or (args.watchdog or 0) <= 0:
            parser.error("PMU experiments require --case direct33, a GVM backend and a positive --watchdog")
    report = dict(version=2, backend=args.backend, seed=args.seed, prefix=str(prefix),
                  watchdog=args.watchdog, trace_end=args.trace_end,
                  overlay=str(args.overlay) if args.overlay else None, expect=args.expect,
                  comparator=args.comparator, timeout=args.timeout,
                  source_sha256={f: digest(ROOT / f) for f in
                                 ("cases.py", "run.py", "probe.S", "start.S", "loader.cc")},
                  library_sha256={p.name: digest(p) for p in required}, results=[])
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VENTUS_", "GVM_"))}
    env.update(VENTUS_INSTALL_PREFIX=str(prefix), LD_LIBRARY_PATH=libs, VENTUS_BACKEND=args.backend,
               VENTUS_SPIKE_LOG="0", VENTUS_VERILATOR_SEED=str(args.seed), TMPDIR=str(out))
    if args.watchdog:
        env.update(VENTUS_WATCHDOG_TIMEOUT=str(args.watchdog))
    if args.trace_end:
        env.update(VENTUS_WAVEFORM_BEGIN="0", VENTUS_WAVEFORM_END=str(args.trace_end))
    build(["c++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-I", prefix / "include",
           ROOT / "loader.cc", "-L", prefix / "lib", "-lventus_driver", "-o", "loader"], out, env)
    columns = "case pc insn vd dut_vd mask_ok data_ok retired errors index_alarm final changed_lanes exit_code timeout ok"
    with (out / "results.csv").open("w", newline="") as table:
        csvout = csv.DictWriter(table, columns.split(), extrasaction="ignore", lineterminator="\n")
        csvout.writeheader()
        for name in tests:
            row = evaluate(args, name, out / name, env, required)
            report["results"].append(row)
            csvout.writerow(row)
            table.flush()
    failed = [r["case"] for r in report["results"] if not r["ok"]]
    report.update(ok=not failed, failed=failed)
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{args.backend} {args.expect} {len(tests) - len(failed)}/{len(tests)} failed={failed}")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
