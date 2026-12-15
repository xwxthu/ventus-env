#!/usr/bin/env python3
"""Mix division latencies and signs in one warp. Validate every destination lane."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import io
from itertools import product
import json
import os
from pathlib import Path
import random
import re
import resource
import struct
import sys

import measure
import divide
from measure import MASK, BACKENDS, EXP, BASE, REF, PREFIX, ENV, STORE, LIBS, loaded, command, digest

FORMS = {"vv":None, "vx-zero":0, "vx-one":1, "vx-negative":-1, "vx-three":3}
SAMPLES = ("edges", "random")
OPERATIONS = (*measure.OPS, *divide.OPS)


def inputs(sample, form):
    rng = random.Random(10086)
    pairs = [(rng.getrandbits(32),rng.getrandbits(32)) for _ in range(32)]
    if sample == "edges":
        difficult = [(-2147483648,1), (-2147483648,-1), (-1,1), (-2,3), (3,-2), (-1,0), (0,0), (0,1),
                     (-2147483647,1), (1,-1), (2147483647,1), (-17,3), (17,-3), (-2147483648,0), (1,0), (1,1)]
        pairs[:len(difficult)] = difficult
    lhs = [a & MASK for a,b in pairs]
    rhs = [(b if form == "vv" else FORMS[form]) & MASK for a,b in pairs]
    return lhs,rhs


def asm(op, form):
    head,tail = (STORE / "kernel.S").read_text().split("probe:\n")
    body = head + """probe:
  vid.v v4
  vsll.vi v4,v4,2
  vadd.vx v5,v4,a0
  vlw12.v v1,0(v5)
"""
    if form == "vv":
        body += f"""  la t1,operands
  vadd.vx v6,v4,t1
  vlw12.v v2,0(v6)
  v{op}.vv v3,v1,v2
"""
    else:
        body += f"""  li t1,{FORMS[form]}
  v{op}.vx v3,v1,t1
"""
    return body + "  vsw12.v v3,128(v5)\n  endprg" + tail.split("  endprg")[1] + """
.section .rodata
.balign 128
operands:
  .incbin "rhs.bin"
"""


def prepare(out, jobs):
    out.mkdir()
    command(out, "loader.log", ["c++", "-std=c++17", "-O2", "-I", PREFIX / "include", STORE / "loader.cc",
            "-L", PREFIX / "lib", "-lventus_driver", "-ldl", "-o", "loader"])
    for sample, op, form in jobs:
        wd = out / f"{sample}-{op}-{form}"
        wd.mkdir()
        lhs,rhs = inputs(sample,form)
        (wd / "rhs.bin").write_bytes(struct.pack("<32I", *rhs))
        (wd / "test.S").write_text(asm(op, form))
        command(wd, "compile.log", [PREFIX / "bin/clang", "-target", "riscv32", "-mcpu=ventus-gpgpu",
                "-nostdlib", "test.S", "-Wl,-T," + str(PREFIX / "lib/ldscripts/ventus/elf32lriscv.ld"), "-o", "kernel.riscv"])
        command(wd, "test.dump", [PREFIX / "bin/llvm-objdump", "-d", "--mattr=+v,+zfinx", "kernel.riscv"])


def run(out, job, libs, execute):
    sample,op,form,cache = job
    src = out / f"{sample}-{op}-{form}"
    wd = src / cache
    lhs,rhs = inputs(sample,form)
    elf = (src / "kernel.riscv").read_bytes()
    assert (src / "rhs.bin").read_bytes() == struct.pack("<32I", *rhs)
    assert (src / "test.S").read_text() == asm(op, form)
    original = struct.pack("<32I",*lhs)
    settings = dict(VENTUS_BACKEND=BACKENDS[cache], VENTUS_VERILATOR_SEED="10086", VENTUS_GVM_STORE="1",
                    VENTUS_GVM_COVERAGE=str(wd / "metrics.jsonl"), VENTUS_GVM_DRAIN="1", VENTUS_GVM_DISASM_CACHE="1",
                    VENTUS_SPIKE_LOG="0", VENTUS_INSTALL_PREFIX=str(PREFIX),
                    LD_LIBRARY_PATH=os.pathsep.join(map(str, (libs[cache], REF / "lib", PREFIX / "lib"))))
    if execute:
        wd.mkdir()
        (wd / "kernel.riscv").write_bytes(elf)
        (wd / "input.bin").write_bytes(original)
        (wd / "settings.json").write_text(json.dumps(settings, indent=2))
        command(wd, "sim.log", [out / "loader", "80000010"], dict(ENV, **settings))
    assert settings == json.loads((wd / "settings.json").read_text())
    assert (wd / "kernel.riscv").read_bytes() == elf
    loaded(wd, [*LIBS, libs[cache] / f"libVentusGVM-{cache}.so"])
    readback = (wd / "result.bin").read_bytes()
    assert readback[:128] == (wd / "input.bin").read_bytes() == original
    actual = struct.unpack("<32I",readback[128:])
    oracle = measure.expected if op in measure.OPS else divide.expected
    expected = [oracle(op,a,b) for a,b in zip(lhs,rhs)]
    bad = {i:(v,expected[i]) for i,v in enumerate(actual) if v != expected[i]}
    log = (wd / "sim.log").read_text(errors="replace")
    errors = re.findall(r"GVM (ERROR\[\w+\]|WARN\[\w+\]|INTERNAL error)", log)
    details = re.findall(r"vreg_idx 3, vec_element_idx (\d+), DUT value: 0x(\w+), REF value: 0x(\w+)",log)
    assert errors == ["ERROR[VREG]"] * len(bad), (wd,errors[:3],len(bad))
    assert {int(i):(int(a,16),int(b,16)) for i,a,b in details} == bad, wd
    record = json.loads((wd / "metrics.jsonl").read_text())
    assert record["backend"] == BACKENDS[cache] and record["event"] == "finish"
    assert record["drain_completed"] == record["endprg"] == 1
    assert record["vreg_failed_lanes"] == len(bad) and record["totals"]["failed"] == bool(bad)
    assert not any(record["totals"][k] for k in ("pending","unknown","unretired"))
    return dict(sample=sample, op=op, form=form, cache=cache, wrong=len(bad),
                bad_mask=f"{sum(1<<i for i in bad):08x}", directory=str(wd.relative_to(out)),
                log=digest(wd/"sim.log"), result=digest(wd/"result.bin"), coverage=digest(wd/"metrics.jsonl"),
                elf=digest(wd/"kernel.riscv"))


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("version", choices=["r13", "r15"])
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_CORE, (0,0))
    out = args.archive.resolve() / f"{args.version}-mixed"
    libs = {k:BASE if args.version=="r13" else EXP / "build-logs" / f"core-R15-{t}gvm-20261215/overlay/lib"
            for k,t in (("withcache",""), ("nocache","nocache-"))}
    files = [*LIBS, Path(__file__).resolve(), STORE/"kernel.S", STORE/"loader.cc", Path(measure.__file__),
             Path(divide.__file__), *(libs[k]/f"libVentusGVM-{k}.so" for k in BACKENDS)]
    if not args.verify:
        prepare(out, product(SAMPLES,OPERATIONS,FORMS))
        (out / "inputs.json").write_text(json.dumps({str(p):digest(p) for p in files},indent=2))
    assert json.loads((out / "inputs.json").read_text()) == {str(p):digest(p) for p in files}
    jobs = list(product(SAMPLES,OPERATIONS,FORMS,BACKENDS))
    with ThreadPoolExecutor(args.jobs) as pool:
        rows = list(pool.map(lambda job: run(out, job, libs, not args.verify), jobs))
    totals = dict(runs=len(rows), lanes=32*len(rows), incorrect_runs=sum(bool(r["wrong"]) for r in rows),
                  incorrect_lanes=sum(r["wrong"] for r in rows), op=Counter(r["op"] for r in rows if r["wrong"]))
    if args.version == "r15":
        with (out.parent / "r13-mixed/records.csv").open() as stream:
            previous = list(csv.DictReader(stream))
        assert [(r["directory"],r["elf"]) for r in previous] == [(r["directory"],r["elf"]) for r in rows]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=rows[0],lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    for name, content in (("records.csv",buf.getvalue()),("summary.json",json.dumps(totals,indent=2)+"\n")):
        if args.verify:
            assert (out / name).read_text() == content
        else:
            with (out / name).open("x") as stream:
                stream.write(content)
    print(totals)
    if args.version == "r15":
        assert not totals["incorrect_runs"]


if __name__ == "__main__":
    main()
