#!/usr/bin/env python3
"""Collect actual GVM DPI and Spike observations in an isolated run directory."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import struct
import subprocess
import time

HERE = Path(__file__).resolve().parent
BACKENDS = {"gvm-no-cache": ("-nocache", "nocache"), "gvm-with-cache": ("", "withcache")}
SEEDS = (10086, 711337)
GUARD = 0xD15EA5ED


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def launch(wd, args, env, name, timeout=90):
    cmd = list(map(str, args))
    record = dict(
        cmd=cmd,
        cwd=str(wd),
        env={k: v for k, v in env.items() if k.startswith(("VENTUS_", "SEM_", "LD_", "TMPDIR"))},
    )
    start = time.monotonic()
    with (wd / (name + ".log")).open("wb") as log:
        ret = subprocess.run(cmd, cwd=wd, env=env, timeout=timeout, stdout=log, stderr=log)
    record.update(rc=ret.returncode, seconds=time.monotonic() - start)
    save(wd / (name + ".json"), record)
    ret.check_returncode()


def link(base, overlay, ref, backend, env):
    suffix, variant = BACKENDS[backend]
    model = overlay.parent / "gpgpu" / ("sim-verilator" + suffix) / "build/libVentusGVM"
    (obj,) = [p.parent for p in model.glob("*release*/Vdut.mk")]
    inc = (
        Path(re.search(r"^VERILATOR_ROOT\s*=\s*(.*)$", (obj / "Vdut.mk").read_text(), re.M)[1]) / "include"
    )
    paths = [obj / name for name in ("ventus_rtlsim.o", "libVdut.a", "libverilated.a")]
    lib = base / f"libVentusGVM-{variant}.so"
    symbols = ["InsnDispatch", "VRegWriteback", "XRegWriteback", "Cta2Warp", "BarrierDone"]
    cmd = [
        "c++",
        "-O2",
        "-std=c++20",
        "-shared",
        "-fPIC",
        "-fvisibility=hidden",
        "-Wl,-z,defs",
        f"-I{obj}",
        f"-I{inc}",
        f"-I{inc}/vltstd",
        f"-I{HERE.parents[1]/'spike/gvmref'}",
        HERE / "events.cc",
        *("-Wl,--wrap=c_GvmDut" + sym for sym in symbols),
        "-Wl,--wrap=gvmref_step",
        *paths,
        "-lspdlog",
        "-lfmt",
        "-pthread",
        "-lpthread",
        "-lz",
        "-latomic",
        "-llz4",
        f"-L{ref/'lib'}",
        "-lgvmref",
        "-Wl,--enable-new-dtags",
        "-Wl,-rpath,$ORIGIN",
        "-o",
        lib,
    ]
    launch(base, cmd, env, "link")
    return [*paths, obj / "Vdut__Dpi.h", lib, overlay / "lib" / lib.name]


def build(out, prefix, env):
    launch(
        out,
        [
            "c++",
            "-std=c++17",
            "-O2",
            "-I",
            prefix / "include",
            HERE / "loader.cc",
            "-L",
            prefix / "lib",
            "-lventus_driver",
            "-ldl",
            "-o",
            "loader",
        ],
        env,
        "loader-build",
    )
    for case in ("split", "barrier", "atomic"):
        elf = case + ".riscv"
        launch(
            out,
            [
                prefix / "bin/clang",
                "-target",
                "riscv32",
                "-mcpu=ventus-gpgpu",
                "-nostdlib",
                "-D" + case.upper(),
                HERE / "kernel.S",
                "-Wl,-T," + str(prefix / "lib/ldscripts/ventus/elf32lriscv.ld"),
                "-o",
                elf,
            ],
            env,
            case + "-build",
        )
        launch(out, [prefix / "bin/llvm-objdump", "-d", "--mattr=+v,+zfinx", elf], env, case + "-dump")
        if "80000010 <probe>:" not in (out / (case + "-dump.log")).read_text():
            raise ValueError("Bad layout")


def cases():
    for seed in SEEDS:
        for k in range(33):
            for mode in ("clean", "drop", "bare"):
                yield seed, "split", k, mode
            if k:
                yield seed, "split", k, "suppress"
            if 0 < k < 32:
                yield seed, "split", k, "leak"
        for w in (1, 2, 4, 8):
            for mode in ("clean", "bare"):
                yield seed, "barrier", w, mode
        yield seed, "atomic", 7, "clean"


def key(seed, case, value, mode):
    return f"{seed}-{case}-{value:02d}-{mode}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ("prefix", "ref", "overlay", "out"):
        parser.add_argument("--" + opt, required=True, type=Path)
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    prefix, ref, overlay, out = (p.resolve() for p in (args.prefix, args.ref, args.overlay, args.out))
    out.mkdir(parents=True)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VENTUS_", "GVM_", "LD_", "SEM_"))}
    env.update(
        VENTUS_INSTALL_PREFIX=str(prefix),
        VENTUS_SPIKE_LOG="0",
        VENTUS_GVM_DRAIN="1",
        VENTUS_GVM_STORE="1",
        TMPDIR=str(out),
        LD_LIBRARY_PATH=str(prefix / "lib"),
    )
    files = [HERE / f for f in ("kernel.S", "events.cc", "loader.cc", "run.py")]
    files += [
        prefix / "lib/libventus_driver.so",
        prefix / "lib/libgvm_driver.so",
        ref / "lib/libgvmref.so",
        HERE.parents[1] / "spike/gvmref/gvmref_interface.h",
        prefix / "bin/clang",
        prefix / "bin/llvm-objdump",
    ]
    plan = list(cases())
    if args.pilot:
        plan = [job for job in plan if job[0] == SEEDS[0] and job[2] in (0, 1, 2, 4, 7, 8, 16, 21, 32)]
    save(out / "config.json", dict(prefix=str(prefix), ref=str(ref), overlay=str(overlay), plan=plan))
    build(out, prefix, env)
    for backend in BACKENDS:
        base = out / backend
        base.mkdir()
        files += link(base, overlay, ref, backend, env)
        save(out / "sources.json", {str(p): digest(p) for p in files})

        def simulate(job):
            seed, case, value, mode = job
            wd = base / key(seed, case, value, mode)
            wd.mkdir()
            shutil.copyfile(out / (case + ".riscv"), wd / "kernel.riscv")
            (wd / "input.bin").write_bytes(struct.pack("<64I", value, *([GUARD] * 63)))
            library = overlay / "lib" if mode == "bare" else base
            runtime = dict(
                env,
                TMPDIR=str(wd),
                VENTUS_BACKEND=backend,
                VENTUS_VERILATOR_SEED=str(seed),
                VENTUS_GVM_COVERAGE=str(wd / "metrics.jsonl"),
                LD_LIBRARY_PATH=os.pathsep.join(map(str, (library, ref / "lib", prefix / "lib"))),
            )
            if mode not in ("clean", "bare"):
                runtime["SEM_" + mode.upper()] = "1"
            try:
                launch(wd, [out / "loader", value if case == "barrier" else 1], runtime, "sim", timeout=20)
                print("finished", backend, wd.name, flush=True)
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
                # Undefined instruction is the expected *negative* control.
                if (
                    case == "atomic"
                    and isinstance(error, subprocess.CalledProcessError)
                    and "UNDEFINED INSTRUCTION" in (wd / "sim.log").read_text()
                ):
                    print("undefined", backend, wd.name, flush=True)
                    return True
                print("error", backend, wd.name, str(error), flush=True)
                (wd / "failure.txt").write_text(str(error) + "\n")
                return False
            return case != "atomic"

        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(simulate, plan))
        if not all(outcomes):
            raise RuntimeError("Unexpected execution result")


if __name__ == "__main__":
    main()
