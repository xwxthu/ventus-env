#!/usr/bin/env python3
"""Run uninstrumented Ventus high-half multiplies, comparing independent host readbacks."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
import os
from pathlib import Path
import resource
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
EXP = REPO.parents[1] / "experiments"
PREFIX = REPO / "install"
STORE = REPO / "research/core/store"
REF = EXP / "build-logs/ref-R5-20261212-194737/install"
BASE = EXP / "build-logs/scalar-r13-20261215/overlay/lib"
LIBS = [PREFIX / "lib/libventus_driver.so", PREFIX / "lib/libgvm_driver.so", REF / "lib/libgvmref.so"]
sys.path.insert(0, str(STORE))
from run import loaded, execute, GUARD
from relink import digest

MASK = 0xffffffff
BACKENDS = {"nocache":"gvm-no-cache", "withcache":"gvm-with-cache"}
OPS = ("mulhsu", "mulh", "mulhu", "mul")
FORMS = ("vv", "vx", "scalar")
PAIRS = ((-2, 3), (3, -2), (-2, -3), (0, -1), (1, 1), (-1, -1), (-2147483648, 1),
         (-2147483648, -1), (-2147483648, -2147483648), (2147483647, -1),
         (2147483647, 2147483647), (0x12345678, 0x9abcdef0))
ENV = dict(PATH=f"{PREFIX / 'bin'}:/usr/bin:/bin", HOME=str(Path.home()), LD_LIBRARY_PATH=str(PREFIX / "lib"))


def signed(x):
    return (x & MASK) - (1 << 32) if x & (1 << 31) else x & MASK


def expected(op, a, b):
    left = signed(a) if op in ("mulh", "mulhsu") else a & MASK
    right = signed(b) if op == "mulh" else b & MASK
    return ((left * right) >> (0 if op == "mul" else 32)) & MASK


def asm(op, form):
    head, tail = (STORE / "kernel.S").read_text().split("probe:\n")
    start = head + """probe:
  lw t1,0(a0)
  lw t2,4(a0)
"""
    if form == "scalar":
        code = f"""  {op} t3,t1,t2
  sw t3,128(a0)
"""
    else:
        rhs = "v2" if form == "vv" else "t2"
        code = f"""  vmv.v.x v1,t1
  vmv.v.x v2,t2
  v{op}.{form} v3,v1,{rhs}
  vid.v v4
  vsll.vi v4,v4,2
  vadd.vx v4,v4,a0
  vsw12.v v3,128(v4)
"""
    return start + code + "  endprg" + tail.split("  endprg")[1]


def command(wd, name, cmd, env=ENV):
    (wd / (name + ".json")).write_text(json.dumps(list(map(str, cmd)), indent=2))
    execute(cmd, wd, env, name)


def prepare(root, libs, jobs, pairs):
    root.mkdir()
    command(root, "loader.log", ["c++", "-std=c++17", "-O2", "-I", PREFIX / "include", STORE / "loader.cc",
             "-L", PREFIX / "lib", "-lventus_driver", "-ldl", "-o", "loader"])
    for op, form in product(OPS, FORMS):
        wd = root / f"{op}-{form}"
        wd.mkdir()
        (wd / "test.S").write_text(asm(op, form))
        command(wd, "compile.log", [PREFIX / "bin/clang", "-target", "riscv32", "-mcpu=ventus-gpgpu",
                "-nostdlib", "test.S", "-Wl,-T," + str(PREFIX / "lib/ldscripts/ventus/elf32lriscv.ld"), "-o", "kernel.riscv"])
        command(wd, "test.dump", [PREFIX / "bin/llvm-objdump", "-d", "--mattr=+v,+zfinx", "kernel.riscv"])
    files = [*LIBS, STORE / "loader.cc", STORE / "kernel.S", STORE / "run.py", root / "loader", Path(__file__).resolve(),
             *(libs[cache] / f"libVentusGVM-{cache}.so" for cache in BACKENDS)]
    (root / "plan.json").write_text(json.dumps(dict(pairs=pairs, jobs=jobs, argv=sys.argv, libraries={k:str(v) for k,v in libs.items()},
                  hashes={str(p):digest(p) for p in files}), indent=2))


def run_case(root, libs, key):
    index, op, form, cache = key
    a, b = PAIRS[index]
    wd = root / f"{op}-{form}" / f"{cache}-{index:02}"
    wd.mkdir()
    (wd / "kernel.riscv").write_bytes((wd.parent / "kernel.riscv").read_bytes())
    (wd / "input.bin").write_bytes(struct.pack("<32I", a & MASK, b & MASK, *range(2, 32)))
    settings = dict(VENTUS_BACKEND=BACKENDS[cache], VENTUS_VERILATOR_SEED="10086", VENTUS_GVM_STORE="1",
                    VENTUS_GVM_COVERAGE=str(wd / "metrics.jsonl"), VENTUS_GVM_DRAIN="1", VENTUS_GVM_DISASM_CACHE="1",
                    VENTUS_SPIKE_LOG="0", VENTUS_INSTALL_PREFIX=str(PREFIX),
                    LD_LIBRARY_PATH=os.pathsep.join(map(str, (libs[cache], REF / "lib", PREFIX / "lib"))))
    (wd / "settings.json").write_text(json.dumps(settings, indent=2))
    try:
        command(wd, "sim.log", [root / "loader", "80000010"], dict(ENV, **settings))
        loaded(wd, [*LIBS, libs[cache] / f"libVentusGVM-{cache}.so"])
        words = struct.unpack("<64I", (wd / "result.bin").read_bytes())
        print(index, op, form, cache, f"{words[32]:08x}", f"{expected(op,a,b):08x}", flush=True)
    except (subprocess.SubprocessError, RuntimeError) as e:
        print(index, op, form, cache, repr(e), flush=True)
        return False
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--nocache", type=Path, default=BASE)
    parser.add_argument("--withcache", type=Path, default=BASE)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--limit", type=int, default=len(PAIRS))
    args = parser.parse_args()
    root = args.root.resolve()
    libs = {cache:getattr(args,cache).resolve() for cache in BACKENDS}
    jobs = list(product(range(args.limit), OPS, FORMS, BACKENDS))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    prepare(root, libs, jobs, PAIRS[:args.limit])
    with ThreadPoolExecutor(args.jobs) as pool:
        ok = list(pool.map(lambda key:run_case(root, libs, key), jobs))
    sys.exit(int(not all(ok)))
