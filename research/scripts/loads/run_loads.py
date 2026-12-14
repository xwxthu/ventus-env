#!/usr/bin/env python3
"""Compare R7b and R8 on exactly the same RV32 byte and halfword loads.

The ELF writes every result back to the host buffer, checked in Python. A
test-only wrapper flips bit 31 in one observed writeback, never in the datapath.
The two releases must use matching generated Verilator objects and Spike ABI.
"""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import resource
import shutil
import struct
import sys

HERE = Path(__file__).resolve().parent
STORE = HERE.parents[1] / "core/store"
sys.path.insert(0, str(STORE))
from run import GUARD, execute, loaded
from relink import digest, one

BACKENDS = {"gvm-no-cache": ("-nocache", "nocache"), "gvm-with-cache": ("", "withcache")}
# The first instruction is 0x00451283, observed in streamcluster_256.
SITES = [(op, off) for op in ("lh", "lhu", "lb", "lbu")
         for off in range(4, 8, 2 if "h" in op else 1)]
CASES = {10086: 0x7f0080ff, 711337: 0x80ff7f00}


def program():
    template = (STORE / "kernel.S").read_text().split("probe:\n")
    body = [f"  {op} t0,{off}(a0)\n  sw t0,{128 + 4*i}(a0)" for i, (op, off) in enumerate(SITES)]
    return template[0] + "probe:\n" + "\n".join(body) + "\n  endprg" + template[1].split("  endprg")[1]


def link(base, overlay, ref, backend, env):
    suffix, variant = BACKENDS[backend]
    obj = one((overlay.parent / "gpgpu" / ("sim-verilator" + suffix) / "build/libVentusGVM").glob("*release*"))
    inc = Path(one(re.findall(r"^VERILATOR_ROOT\s*=\s*(.*)$", (obj / "Vdut.mk").read_text(), re.M))) / "include"
    objects = [obj / n for n in ("ventus_rtlsim.o", "libVdut.a", "libverilated.a")]
    lib = base / f"libVentusGVM-{variant}.so"
    command = ["c++", "-O2", "-std=c++20", "-shared", "-fPIC", "-fvisibility=hidden", "-Wl,-z,defs",
               f"-I{obj}", f"-I{inc}", f"-I{inc}/vltstd", HERE / "flip.cc",
               "-Wl,--wrap=c_GvmDutXRegWriteback", *objects, "-lspdlog", "-lfmt", "-pthread", "-lpthread",
               "-lz", "-latomic", "-llz4", f"-L{ref/'lib'}", "-lgvmref", "-o", lib]
    (base / "link.json").write_text(json.dumps(list(map(str, command)), indent=2))
    execute(command, base, env, "link.log")
    (base / "objects.json").write_text(json.dumps({str(p): digest(p) for p in [*objects, lib]}, indent=2))
    return lib


def source_bytes(seed):
    return struct.pack("<32I", 0, CASES[seed], *range(2, 32))


def inspect(wd, version, backend, seed, target):
    src = source_bytes(seed)
    assert (wd / "input.bin").read_bytes() == src
    output = bytearray(src + struct.pack("<32I", *[GUARD]*32))
    log = (wd / "sim.log").read_text(errors="replace")
    events = re.findall(r"LOAD_OBSERVATION pc=(\w+) word=(\w+) id=(\d+) before=(\w+) after=(\w+)", log)
    assert len(events) == len(SITES)
    for i, (op, off) in enumerate(SITES):
        width = 2 if "h" in op else 1
        value = int.from_bytes(src[off:off+width], "little", signed=not op.endswith("u")) & 0xffffffff
        struct.pack_into("<I", output, 128+4*i, value)
        funct3 = {"lb": 0, "lh": 1, "lbu": 4, "lhu": 5}[op]
        word = off << 20 | 10 << 15 | funct3 << 12 | 5 << 7 | 3
        event = (f"{0x80000010 + i*8:08x}", f"{word:08x}", str(5+i*2), f"{value:08x}",
                 f"{value ^ ((i == target) << 31):08x}")
        assert event in events, (event, events)
    assert (wd / "result.bin").read_bytes() == output
    errors = [line for line in log.splitlines() if re.search(r"GVM (ERROR|INTERNAL error|WARN)", line)]
    metric = json.loads((wd / "metrics.jsonl").read_text())
    t = metric["by_opcode"]["3"]
    assert metric["event"] == "finish" and metric["backend"] == backend and metric["drain_completed"] == 1
    assert metric["store_selected"] == metric["store_compared"] == len(SITES)
    assert not any(metric[k] for k in ("store_failed", "pc_mismatches", "drain_pending", "store_protocol_errors"))
    assert not any(metric["totals"][k] for k in ("pending", "unknown", "unretired"))
    assert t["tracked"] == len(SITES) + 1
    assert t["rgis"] == t["compared"] == (1 if version == "r7b" else len(SITES) + 1)
    bad = int(version == "r8" and target != -1)
    assert metric["totals"]["failed"] == t["failed"] == bad
    if version == "r7b":
        assert len(errors) == len(SITES)
        for i in range(len(SITES)):
            assert sum("GVM ERROR[XREG_WB_TYPE]" in e and f"dispatch_id={5+i*2}," in e for e in errors) == 1
    else:
        assert len(errors) == bad
        if bad:
            e = errors[0]
            assert "GVM ERROR[XREG]" in e and f"dispatch_id {5+target*2}," in e
            _, _, _, before, after = one(x for x in events if int(x[2]) == 5+target*2)
            assert f"DUT rd: 0x{after}, REF rd: 0x{before}" in e
    return dict(version=version, backend=backend, seed=seed, target=target,
                op=SITES[target][0] if target >= 0 else "clean", compared=t["compared"],
                wb_type=len(errors)-bad, failed=bad, output=digest(wd / "result.bin"), log=digest(wd / "sim.log"))


def main():
    if not __debug__:
        raise RuntimeError("Run without -O so that assertions are active")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    for key in ("prefix", "ref", "r7b", "r8"):
        parser.add_argument("--"+key, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if not args.verify:
        prefix, ref = args.prefix.resolve(), args.ref.resolve()
        out.mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("VENTUS_", "GVM_", "LD_"))}
        env.update(VENTUS_INSTALL_PREFIX=str(prefix), VENTUS_SPIKE_LOG="0", VENTUS_GVM_STORE="1",
                   VENTUS_GVM_DRAIN="1", TMPDIR=str(out), LD_LIBRARY_PATH=str(prefix / "lib"))
        required = [prefix / "lib/libventus_driver.so", prefix / "lib/libgvm_driver.so", ref / "lib/libgvmref.so"]
        sources = [Path(__file__), HERE / "flip.cc", *(STORE / n for n in ("loader.cc", "kernel.S", "run.py", "relink.py"))]
        (out / "plan.json").write_text(json.dumps(dict(args=list(sys.argv), seeds=CASES, sites=SITES,
            hashes={str(p.resolve()): digest(p) for p in [*sources, *required]}), indent=2))
        (out / "loads.S").write_text(program())
        execute(["c++", "-std=c++17", "-O2", "-I", prefix / "include", STORE / "loader.cc",
                 "-L", prefix / "lib", "-lventus_driver", "-ldl", "-o", "loader"], out, env, "loader.log")
        execute([prefix / "bin/clang", "-target", "riscv32", "-mcpu=ventus-gpgpu", "-nostdlib", "loads.S",
                 "-Wl,-T,"+str(prefix / "lib/ldscripts/ventus/elf32lriscv.ld"), "-o", "loads.riscv"], out, env, "compile.log")
        execute([prefix / "bin/llvm-objdump", "-d", "--mattr=+v,+zfinx", "loads.riscv"], out, env, "loads.dump")
    rows = []
    for version in ("r7b", "r8"):
        for backend in BACKENDS:
            base = out / version / backend
            if not args.verify:
                base.mkdir(parents=True)
                library = link(base, getattr(args, version).resolve(), ref, backend, env)
            for seed in CASES:
                for target in range(-1, len(SITES)):
                    wd = base / str(seed) / str(target)
                    if not args.verify:
                        wd.mkdir(parents=True)
                        shutil.copyfile(out / "loads.riscv", wd / "kernel.riscv")
                        (wd / "input.bin").write_bytes(source_bytes(seed))
                        runtime = dict(env, VENTUS_BACKEND=backend, VENTUS_VERILATOR_SEED=str(seed),
                            VENTUS_GVM_COVERAGE=str(wd / "metrics.jsonl"),
                            LOAD_TARGET_PC=hex(0 if target < 0 else 0x80000010+8*target),
                            LD_LIBRARY_PATH=os.pathsep.join(map(str, (base, ref / "lib", prefix / "lib"))))
                        execute([out / "loader", "80000010"], wd, runtime, "sim.log")
                        loaded(wd, [*required, library])
                    assert (wd / "kernel.riscv").read_bytes() == (out / "loads.riscv").read_bytes()
                    rows.append(inspect(wd, version, backend, seed, target))
    path = out / "results.csv"
    if not args.verify:
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    with path.open(newline="") as stream:
        assert list(csv.DictReader(stream)) == [{k: str(v) for k, v in row.items()} for row in rows]
    print(f"Verified {len(rows)} RTL simulations with observation-only controls.")


if __name__ == "__main__":
    main()
