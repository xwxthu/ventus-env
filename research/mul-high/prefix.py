#!/usr/bin/env python3
"""Cross the production RV32M classification with source-only and destination REGEXT."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import io
from itertools import product
import json
from pathlib import Path
import re
import resource
import sys
import struct

import measure
import divide

sys.path.insert(0, str(measure.HERE.parent / "extended-scalar"))
import directed
from build import sha, BUILD, BACKENDS
from directed import LIBS, STORE, PREFIX, REF, command

A, B = 0x9abcfedc, 0x3456789b
OPS = ("mul", "mulh", "mulhsu", "mulhu", "div", "divu", "rem", "remu")
DESTS = (0, 31, 32, 255)
# Use the R13 fixture to wrap the copy seen by the checker. The hardware and
# Spike paths are unchanged. A single input pair yields nonzero values for
# all eight operations, even when the architectural destination is x0.
directed.SOURCE = struct.pack("<32I", A, B, *range(2, 32))
directed.OPS = {op:(0x02638033 | (fn << 12), (measure.expected if fn < 4 else divide.expected)(op,A,B))
                for fn,op in enumerate(OPS)}
assert all(value for word,value in directed.OPS.values())


def asm(op, prefix, dest):
    assert prefix == "regext"
    head,tail = (STORE / "kernel.S").read_text().split("probe:\n")
    hi,lo = divmod(dest,32)
    return head + f"""probe:
  lw t2,0(a0)
  lw t1,4(a0)
  .word 0x0010200b
  addi t2,t2,0  // x39 <- x7
  addi t2,x0,1  // keep the unextended source distinct
  .word {0x0080200b | (hi << 20):#010x}
  .word {directed.OPS[op][0] | (lo << 7):#010x}  // {op} x{dest}, x39, x6
  .word {0x200b | (hi << 23):#010x}
  .word {0x393 | (lo << 15):#010x}  // x7 <- x{dest}
  sw t2,128(a0)
  endprg""" + tail.split("  endprg")[1]


def relink(root, cache):
    tag = "nocache-" if cache == "nocache" else ""
    build = BUILD / f"core-R15-{tag}gvm-20261215"
    assert (build/"source.rev").read_text().strip() == "4ad3237f87636f332ec21710b4e636cd6689b842"
    folder = root / "r15" / cache
    folder.mkdir(parents=True)
    (obj,) = (build / "gpgpu" / BACKENDS[cache][1] / "build/libVentusGVM").glob("*release*")
    (verilator,) = re.findall(r"^VERILATOR_ROOT\s*=\s*(.*)$", (obj / "Vdut.mk").read_text(), re.M)
    inc = Path(verilator) / "include"
    objects = [obj/name for name in ("ventus_rtlsim.o", "libVdut.a", "libverilated.a")]
    lib = folder / f"libVentusGVM-{cache}.so"
    command(folder, "link.log", ["c++", "-O2", "-std=c++20", "-shared", "-fPIC", "-fvisibility=hidden",
            f"-I{obj}", f"-I{inc}", f"-I{inc}/vltstd", directed.HERE/"observe.cc",
            "-Wl,--wrap=c_GvmDutXRegWriteback", "-Wl,-z,defs", "-Wl,-Map,link.map", *objects,
            "-lspdlog", "-lfmt", "-pthread", "-lpthread", "-lz", "-latomic", "-llz4",
            "-L" + str(REF / "lib"), "-lgvmref", "-o", lib])
    link_map = (folder / "link.map").read_text()
    assert all(f"libVdut.a({name}.o)" in link_map for name in ("gvm","gvm_care_insns"))
    files = [*objects, lib, obj/"Vdut__Dpi.h", folder/"link.map", build/"source.rev"]
    (folder/"inputs.json").write_text(json.dumps({str(p):sha(p) for p in files},indent=2))


def run(root, job, execute):
    row = directed.case(root,job,execute)
    folder = (root / row["log"]).parent
    counter = json.loads((folder / "metrics.jsonl").read_text())["by_opcode"]["51"]
    assert counter["tracked"] == 1 and not counter["skipped_other"]
    assert counter["compared"] == 1 - row["skipped_x0"]
    assert counter["failed"] == row["flagged"]
    return row


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--verify", action="store_true")
    p.add_argument("--jobs", type=int, default=3)
    args = p.parse_args()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    root = args.out.resolve()
    kernels = list(product(OPS, ["regext"], DESTS))
    jobs = [(*key, "r15", cache, change) for key in kernels for cache,change in product(BACKENDS,directed.CHANGES)]
    directed.asm = asm
    with ThreadPoolExecutor(args.jobs) as pool:
        if not args.verify:
            root.mkdir()
            loader = (STORE/"loader.cc").read_text()
            assert loader.count("meta.sgprUsage = 32;") == 1
            (root/"loader.cc").write_text(loader.replace("meta.sgprUsage = 32;", "meta.sgprUsage = 256;"))
            command(root, "loader.log", ["c++", "-std=c++17", "-O2", "-I", PREFIX / "include", "loader.cc",
                    "-L", PREFIX / "lib", "-lventus_driver", "-ldl", "-o", "loader"])
            list(pool.map(lambda cache:relink(root,cache), BACKENDS))
            list(pool.map(lambda key:directed.kernel(root,*key), kernels))
        for cache in BACKENDS:
            for path,digest in json.loads((root/"r15"/cache/"inputs.json").read_text()).items():
                assert sha(Path(path)) == digest, path
        files = [Path(__file__).resolve(), Path(measure.__file__), Path(divide.__file__), Path(directed.__file__),
                 directed.HERE/"observe.cc", STORE/"loader.cc", STORE/"kernel.S", root/"loader.cc", root/"loader", *LIBS]
        plan = dict(lhs=A,rhs=B,kernels=kernels,jobs=jobs,hashes={str(p):sha(p) for p in files})
        rows = list(pool.map(lambda key:run(root, key, not args.verify), jobs))
    for op,prefix,dest in kernels:
        assert (root/"kernels"/f"{op}-{prefix}-x{dest}"/"test.S").read_text() == asm(op,prefix,dest)
    groups = {}
    for mode in directed.CHANGES:
        subset = [r for r in rows if r["change"] == mode]
        groups[mode] = dict(runs=len(subset), alarms=sum(r["flagged"] for r in subset),
                            skipped_x0=sum(r["skipped_x0"] for r in subset))
    report = dict(runs=len(rows), groups=groups, missed=sum(r["need_alarm"] > r["flagged"] for r in rows),
                  spurious=sum(r["need_alarm"] < r["flagged"] for r in rows))
    buf = io.StringIO()
    writer = csv.DictWriter(buf,fieldnames=rows[0],lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    for name,value in (("plan.json",json.dumps(plan,indent=2)+"\n"), ("records.csv",buf.getvalue()),
                       ("summary.json",json.dumps(report,indent=2)+"\n")):
        if args.verify:
            assert value == (root/name).read_text()
        else:
            with (root/name).open("x") as fp:
                fp.write(value)
    print(report)


if __name__ == "__main__":
    main()
