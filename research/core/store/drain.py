#!/usr/bin/env python3
"""Test terminal boundaries with real writebacks, perturbing only a chosen DPI observation."""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import resource
import shutil
import struct
from run import HERE, WORDS, build, execute, expected, loaded
from relink import digest, one

BACKENDS = {"gvm-no-cache": ("-nocache", "nocache"), "gvm-with-cache": ("", "withcache")}


def wrap(out, overlay, ref, backend, env):
    suffix, variant = BACKENDS[backend]
    model = overlay.parent / "gpgpu" / ("sim-verilator" + suffix) / "build/libVentusGVM"
    obj = one(p.parent for p in model.glob("*release*/Vdut.mk"))
    inc = Path(one(re.findall(r"^VERILATOR_ROOT\s*=\s*(.*)$", (obj/"Vdut.mk").read_text(), re.M))) / "include"
    paths = [obj/name for name in ("ventus_rtlsim.o", "libVdut.a", "libverilated.a")]
    lib = out/f"libVentusGVM-{variant}.so"
    symbols = ["InsnDispatch", "VRegWriteback", "XRegWriteback"]
    cmd = ["c++", "-O2", "-std=c++20", "-shared", "-fPIC", "-fvisibility=hidden", "-Wl,-z,defs",
           f"-I{obj}", f"-I{inc}", f"-I{inc}/vltstd", HERE/"tail.cc",
           *("-Wl,--wrap=c_GvmDut"+sym for sym in symbols), *paths,
           "-lspdlog", "-lfmt", "-pthread", "-lpthread", "-lz", "-latomic", "-llz4",
           f"-L{ref/'lib'}", "-lgvmref", "-Wl,--enable-new-dtags", "-Wl,-rpath,$ORIGIN", "-o", lib]
    (out/"link.json").write_text(json.dumps(list(map(str, cmd)), indent=2))
    execute(cmd, out, env, "link.log")
    files = paths + [lib, ref/"lib/libgvmref.so", *[HERE/name for name in
             ("tail.cc", "tail.S", "drain.py", "kernel.S", "loader.cc", "run.py", "relink.py")]]
    (out/"hashes.json").write_text(json.dumps({str(p): digest(p) for p in files}, indent=2))
    return lib


def observation(wd, backend, case, drain, perturb):
    log = (wd/"sim.log").read_text(errors="replace")
    c = json.loads((wd/"metrics.jsonl").read_text())
    t = c["totals"]
    count, word, want = {"vector": (6, 12, "VREG"), "scalar": (7, 0x70000000, "XREG")}[case]
    match = one(re.findall(r"TAIL_TARGET kind=(\w+) after_end_callback=(\d) before=(0x\w+) after=(0x\w+)", log))
    if match[:2] != (case, "1") or int(match[2], 0) != word or int(match[3], 0) != (word ^ perturb):
        raise ValueError(f"Unexpected target {match}")
    if (wd/"result.bin").read_bytes() != expected("no-sw", None):
        raise ValueError("Changed host buffer")
    errors = [line for line in log.splitlines() if re.search("GVM (ERROR|WARN|INTERNAL error)", line)]
    failure = int(drain and perturb)
    if len(errors) != failure or (failure and
            (f"GVM ERROR[{want}]" not in errors[0] or f"dispatch_id {count}," not in errors[0])):
        raise ValueError(str(errors))
    if failure:
        details = (["vreg_idx 2, vec_element_idx 11", "DUT value: 0x0000000d, REF value: 0x0000000c"]
                   if case == "vector" else ["DUT reg_idx: 28, REF reg_idx: 28",
                                            "DUT rd: 0x70000001, REF rd: 0x70000000"])
        if not all(d in errors[0] for d in details):
            raise ValueError(errors[0])
    lanes = 64 if drain and case == "vector" else 0
    if (c["vreg_active_lanes"] != lanes or c["vreg_compared_lanes"] != lanes
        or c["vreg_failed_lanes"] != int(lanes > 0 and failure)):
        raise ValueError("Unexpected lane accounting")
    if (c["event"] != "finish" or c["backend"] != backend or c["drain_enabled"] != drain
        or c["endprg"] != 1 or c["dispatch_events"] != count + 1 or c["pc_mismatches"]
        or c["drain_pending"] or c["drain_started"] != drain or c["drain_completed"] != drain
        or t["tracked"] != count or t["failed"] != failure or t["unknown"]
        or (drain and (t["pending"] or t["unretired"] or t["compared"] != count))
        or (not drain and not t["discarded_pending"])):
        raise ValueError(str(c))
    return dict(backend=backend, case=case, drain=int(drain), perturb=int(perturb), after_end=int(match[1]),
                **{k:t[k] for k in ("tracked","retired","compared","passed","failed","skipped","pending")},
                **{k:c[k] for k in ("drain_retired","vreg_active_lanes","vreg_compared_lanes","vreg_failed_lanes")},
                kernel_sha256=digest(wd/"kernel.riscv"), result_sha256=digest(wd/"result.bin"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("prefix", "overlay", "ref", "out"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--seed", type=int, default=10086)
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    prefix, overlay, ref, out = (p.resolve() for p in (args.prefix, args.overlay, args.ref, args.out))
    out.mkdir(parents=True)
    env = {k:v for k,v in os.environ.items() if not k.startswith(("VENTUS_", "GVM_", "TAIL_", "LD_"))}
    env.update(VENTUS_INSTALL_PREFIX=str(prefix), VENTUS_VERILATOR_SEED=str(args.seed), VENTUS_SPIKE_LOG="0",
               VENTUS_GVM_STORE="1", TMPDIR=str(out), LD_LIBRARY_PATH=str(prefix/"lib"))
    (out/"config.json").write_text(json.dumps(dict(prefix=str(prefix), overlay=str(overlay),
        ref=str(ref), seed=args.seed), indent=2))
    build(prefix, out, env)
    execute([prefix/"bin/clang", "-target", "riscv32", "-mcpu=ventus-gpgpu", "-nostdlib", HERE/"tail.S",
             "-Wl,-T,"+str(prefix/"lib/ldscripts/ventus/elf32lriscv.ld"), "-o", "tail.riscv"], out, env, "tail.log")
    execute([prefix/"bin/llvm-objdump", "-d", "--mattr=+v,+zfinx", "tail.riscv"], out, env, "tail.dump")
    with (out/"results.csv").open("w", newline="") as stream:
        writer = None
        for backend in BACKENDS:
            base = out/backend
            base.mkdir()
            lib = wrap(base, overlay, ref, backend, env)
            for case, elf in (("scalar", "no-sw"), ("vector", "tail")):
                for drain in (False, True):
                    for perturb in (False, True):
                        wd = base/f"{case}-{int(drain)}-{int(perturb)}"
                        wd.mkdir()
                        shutil.copyfile(out/f"{elf}.riscv", wd/"kernel.riscv")
                        (wd/"input.bin").write_bytes(struct.pack("<32I", *WORDS))
                        runtime = dict(env, VENTUS_BACKEND=backend, VENTUS_GVM_DRAIN=str(int(drain)),
                            VENTUS_GVM_COVERAGE=str(wd/"metrics.jsonl"),
                            LD_LIBRARY_PATH=os.pathsep.join(map(str,(base,ref/"lib",prefix/"lib"))))
                        if perturb:
                            runtime["TAIL_PERTURB"] = "1"
                        execute([out/"loader", "80000010"], wd, runtime, "sim.log")
                        loaded(wd, [prefix/"lib/libventus_driver.so", prefix/"lib/libgvm_driver.so",
                                    ref/"lib/libgvmref.so", lib])
                        row = observation(wd, backend, case, drain, perturb)
                        if not writer:
                            writer = csv.DictWriter(stream, fieldnames=["seed", *row])
                            writer.writeheader()
                        writer.writerow(dict(seed=args.seed, **row))
                        stream.flush()


if __name__ == "__main__":
    main()
