#!/usr/bin/env python3
"""Paired R12 and R13 scalar writeback tests on both Verilated GPUs."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
from itertools import product
import json
import os
from pathlib import Path
import re
import resource
import shutil
import struct
import sys

from build import HERE, REPO, BUILD, REF, BACKENDS, sha
from check import MODES, PREFIX, LIBS
from run import execute, loaded, GUARD

STORE = REPO / "research/core/store"
SOURCE = struct.pack("<32I", 0x9abcfedc, *range(1, 32))
PREFIXES = ("regext", "regexti")
DESTS = (0, 1, 31, 32, 33, 64, 96, 128, 160, 192, 224, 255)
# Independent data oracle for little-endian 0x9abcfedc, plus ADDI by 1.
OPS = {"lw": (0x52003, 0x9abcfedc), "addi": (0x138013, 0x9abcfedd),
       "lb": (0x50003, 0xffffffdc), "lh": (0x51003, 0xfffffedc),
       "lbu": (0x54003, 0xdc), "lhu": (0x55003, 0xfedc)}
VERSIONS = ("r12", "r13")
CHANGES = ("normal", "data", "index")
EVENT = re.compile(r"OBSERVE pc=80000028 word=(\w+) id=(\d+) dest=(\d+) data=(\w+) sent_dest=(\d+) sent_data=(\w+)")
ENV = dict(PATH=f"{PREFIX / 'bin'}:/usr/bin:/bin", HOME=str(Path.home()), LD_LIBRARY_PATH=str(PREFIX / "lib"))


def asm(op, prefix, dest):
    head, tail = (STORE / "kernel.S").read_text().split("probe:\n")
    hi, lo = divmod(dest, 32)
    # x42 holds the buffer pointer and x39 holds the test value. With REGEXT,
    # the test always reads an extended source, including the x0 control.
    # REGEXTI reads the corresponding x10 or x7, with immHigh cleared.
    ext = (0x0080200b if prefix == "regext" else 0x300b) | (hi << 20)
    word = OPS[op][0] | (lo << 7)
    return head + f"""probe:
  lw t2,0(a0)
  .word 0x0010200b
  addi a0,a0,0  // x42 <- x10
  .word 0x0010200b
  addi t2,t2,0  // x39 <- x7
  .word {ext:#010x}
  .word {word:#010x}  // {op} x{dest}
  .word {0x200b | (hi << 23):#010x}
  .word {0x313 | (lo << 15):#010x}  // x6 <- x{dest}
  sw t1,128(a0)
  endprg""" + tail.split("  endprg")[1]


def command(wd, name, cmd, env=ENV):
    (wd / f"{name}.json").write_text(json.dumps(list(map(str, cmd)), indent=2) + "\n")
    execute(cmd, wd, env, name)


def link(root, build, version, cache):
    directory = root / version / cache
    directory.mkdir(parents=True)
    cmd = json.loads((build / cache / "link.json").read_text())
    obj = Path(cmd[cmd.index(str(build / cache / "gvm.o"))+1]).parent
    (verilator,) = re.findall(r"^VERILATOR_ROOT\s*=\s*(.*)$", (obj / "Vdut.mk").read_text(), re.M)
    inc = Path(verilator) / "include"
    if version == "r12":
        cmd.remove(str(build / cache / "gvm.o"))
    cmd[-1] = directory / f"libVentusGVM-{cache}.so"
    cmd[7:7] = [f"-I{obj}", f"-I{inc}", f"-I{inc}/vltstd", HERE / "observe.cc",
                "-Wl,--wrap=c_GvmDutXRegWriteback"]
    command(directory, "link.log", cmd)
    link_map = (directory / "link.map").read_text()
    assert ("libVdut.a(gvm.o)" in link_map) == (version == "r12")
    inputs = [Path(name) for name in cmd if Path(name).is_absolute()]
    (directory / "inputs.json").write_text(json.dumps({str(p):sha(p) for p in inputs}, indent=2) + "\n")


def kernel(root, op, prefix, dest):
    wd = root / "kernels" / f"{op}-{prefix}-x{dest}"
    wd.mkdir(parents=True)
    (wd / "test.S").write_text(asm(op, prefix, dest))
    command(wd, "compile.log", [PREFIX / "bin/clang", "-target", "riscv32", "-mcpu=ventus-gpgpu",
            "-nostdlib", "test.S", "-Wl,-T," + str(PREFIX / "lib/ldscripts/ventus/elf32lriscv.ld"), "-o", "kernel.riscv"])
    command(wd, "test.dump", [PREFIX / "bin/llvm-objdump", "-d", "--mattr=+v,+zfinx", "kernel.riscv"])


def case(root, key, run):
    op, prefix, dest, version, cache, mode = key
    directory = root / version / cache
    test = f"{op}-{prefix}-x{dest}"
    elf = root / "kernels" / test / "kernel.riscv"
    wd = directory / f"{test}-{mode}"
    settings = dict(VENTUS_BACKEND=f"gvm-{MODES[cache]}", VENTUS_VERILATOR_SEED="10086", GVM_TEST_CHANGE=mode,
                    VENTUS_GVM_COVERAGE=str(wd / "metrics.jsonl"), VENTUS_GVM_STORE="1", VENTUS_GVM_DRAIN="1",
                    VENTUS_GVM_DISASM_CACHE="1", VENTUS_SPIKE_LOG="0", VENTUS_INSTALL_PREFIX=str(PREFIX),
                    LD_LIBRARY_PATH=os.pathsep.join(map(str, (directory, REF / "lib", PREFIX / "lib"))))
    if run:
        wd.mkdir()
        shutil.copyfile(elf, wd / "kernel.riscv")
        (wd / "input.bin").write_bytes(SOURCE)
        (wd / "settings.json").write_text(json.dumps(settings, indent=2))
        command(wd, "sim.log", [root / "loader", "80000010"], dict(ENV, **settings))
    loaded(wd, [*LIBS, directory / f"libVentusGVM-{cache}.so"])
    assert settings == json.loads((wd / "settings.json").read_text()), wd
    assert (wd / "kernel.riscv").read_bytes() == elf.read_bytes(), wd
    assert (wd / "input.bin").read_bytes() == SOURCE, wd
    word, value = OPS[op]
    result = (wd / "result.bin").read_bytes()
    assert result == SOURCE + struct.pack("<32I", value if dest else 0, *[GUARD]*31), wd
    log = (wd / "sim.log").read_text(errors="replace")
    ((insn, dispatch, rd, data, sent_rd, sent_data),) = EVENT.findall(log)
    assert int(insn, 16) == word | ((dest & 31) << 7) and int(rd) == dest and int(data, 16) == value, wd
    assert int(sent_rd) == dest ^ (32 if mode == "index" else 0), wd
    assert int(sent_data, 16) == value ^ (0x80000000 if mode == "data" else 0), wd
    row = json.loads((wd / "metrics.jsonl").read_text())
    assert row["backend"] == settings["VENTUS_BACKEND"] and row["event"] == "finish", wd
    assert row["drain_completed"] == row["store_compared"] == row["store_selected"] == 1, wd
    assert not any(row[n] for n in ("pc_mismatches", "store_protocol_errors", "store_failed", "drain_pending")), wd
    totals = row["totals"]
    assert not any(totals[n] for n in ("pending", "unknown", "unretired")), wd
    errors = [s for s in log.splitlines() if re.search(r"GVM (ERROR|INTERNAL error)", s)]
    flagged = bool(errors)
    assert len(errors) == int(flagged) == totals["failed"], wd
    if flagged:
        assert f"dispatch_id {dispatch}," in errors[0] and "GVM ERROR[XREG]" in errors[0] and "0x80000028" in errors[0], wd
    need_alarm = mode == "index" or (mode == "data" and dest != 0)
    skipped = (dest % 32 == 0) if version == "r12" else (dest == 0 and mode != "index")
    assert totals["skipped_x0"] == skipped and flagged == (need_alarm and not skipped), wd
    return dict(version=version, cache=cache, op=op, prefix=prefix, dest=dest, change=mode, insn=insn, original=data,
                sent_dest=sent_rd, sent_data=sent_data, readback=f"{struct.unpack_from('<I', result, 128)[0]:08x}",
                need_alarm=int(need_alarm), flagged=int(flagged), skipped_x0=int(skipped), compared=totals["compared"],
                log=str((wd / "sim.log").relative_to(root)), sha256=sha(wd/"sim.log"), elf_sha256=sha(elf),
                coverage_sha256=sha(wd/"metrics.jsonl"), result_sha256=sha(wd/"result.bin"))


def prepare(root, build, kernels, pool):
    root.mkdir()
    text = (STORE / "loader.cc").read_text()
    assert text.count("meta.sgprUsage = 32;") == 1
    (root / "loader.cc").write_text(text.replace("meta.sgprUsage = 32;", "meta.sgprUsage = 256;"))
    command(root, "loader.log", ["c++", "-std=c++17", "-O2", "-I", PREFIX / "include", "loader.cc",
            "-L", PREFIX / "lib", "-lventus_driver", "-ldl", "-o", "loader"])
    list(pool.map(lambda pair: link(root, build, *pair), product(VERSIONS, BACKENDS)))
    list(pool.map(lambda args: kernel(root, *args), kernels))
    inputs = [Path(__file__).resolve(), HERE / "observe.cc", STORE / "loader.cc", STORE / "kernel.S",
              HERE / "check.py", HERE / "build.py", STORE / "run.py", root / "loader", *LIBS]
    plan = dict(argv=sys.argv, kernels=kernels, versions=VERSIONS, modes=MODES, changes=CHANGES,
                hashes={str(p):sha(p) for p in inputs})
    (root / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    root = args.out.resolve()
    kernels = [("lw", "regext", 0), ("lw", "regexti", 32), ("addi", "regext", 255),
               ("lb", "regexti", 224)] if args.pilot else list(product(OPS, PREFIXES, DESTS))
    jobs = [(*kernel, *test) for kernel in kernels for test in product(VERSIONS, BACKENDS, CHANGES)]
    with ThreadPoolExecutor(args.jobs) as pool:
        if not args.verify:
            prepare(root, args.build.resolve(), kernels, pool)
        plan = json.loads((root / "plan.json").read_text())
        assert plan["kernels"] == [list(k) for k in kernels]
        manifests = [plan["hashes"]] + [json.loads((root / v / c / "inputs.json").read_text())
                                         for v, c in product(VERSIONS, BACKENDS)]
        for manifest in manifests:
            for path, digest in manifest.items():
                assert sha(Path(path)) == digest, path
        rows = []
        for row in pool.map(lambda x: case(root, x, not args.verify), jobs):
            rows.append(row)
            if len(rows) % 72 == 0:
                print(f"{len(rows)}/{len(jobs)}", flush=True)
    summaries = {}
    for version in VERSIONS:
        group = [r for r in rows if r["version"] == version]
        summaries[version] = dict(cases=len(group), positive=sum(r["need_alarm"] for r in group),
                                  detected=sum(r["flagged"] for r in group),
                                  false_positive=sum(r["flagged"] and not r["need_alarm"] for r in group),
                                  misses_by_mode=Counter(r["change"] for r in group if r["need_alarm"] and not r["flagged"]))
    output = json.dumps(summaries, indent=2) + "\n"
    print(output)
    if args.verify:
        assert output == (root / "summary.json").read_text()
        with (root / "records.csv").open() as fp:
            assert list(csv.DictReader(fp)) == [{k:str(v) for k,v in row.items()} for row in rows]
    else:
        (root / "summary.json").write_text(output)
        with (root / "records.csv").open("w") as fp:
            writer = csv.DictWriter(fp, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
