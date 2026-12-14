#!/usr/bin/env python3
"""Disable only the index predicate in the R4 reporting path. Reuse identical Verilated objects."""
import argparse
import difflib
import hashlib
import importlib.util
import json
from pathlib import Path
import shlex
import shutil
import subprocess

from run import digest

OLD = "if (!same_vreg_target(dut, ref)) {"
NEW = "if (dut.mask != ref.mask) {"


def change(source):
    if source.count(OLD) != 1:
        raise ValueError("R4 check not found exactly once")
    return source.replace(OLD, NEW)


def regenerate_identity(sim, out, variant):
    """In cached models the fingerprint includes gvm.cpp. Change this single component."""
    spec = importlib.util.spec_from_file_location("identity", sim / "gen_model_identity.py")
    identity = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(identity)
    src = sim / "build/generated/gvm/model-identities" / variant / "model_identity.json"
    model = json.loads(src.read_text())
    old = model.pop("fingerprint")
    if old != hashlib.sha256(identity.canonical_bytes(model)).hexdigest():
        raise ValueError("unexpected identity fingerprint")
    if model["inputs_sha256"]["gvm.cpp"] != digest(sim / "gvm.cpp"):
        raise ValueError("cached manifest and input disagree")
    model["inputs_sha256"]["gvm.cpp"] = digest(out / "gvm.cpp")
    new = hashlib.sha256(identity.canonical_bytes(model)).hexdigest()
    identity.write_outputs(dict(model, fingerprint=new), out / "model_identity.cpp", out / "model_identity.json")


def ablate(base, out, prefix, mode):
    cache = mode == "withcache"
    sim = base / "gpgpu" / ("sim-verilator" if cache else "sim-verilator-nocache")
    variant = "gvm-release-nonsavable-trace-t8" if cache else "release"
    obj = sim / "build/libVentusGVM" / variant
    so = f"libVentusGVM-{mode}.so"
    if (base / "exit-code").read_text().strip() != "0":
        raise ValueError("incomplete parent build")
    parent = base / "overlay/lib" / so
    if digest(parent) != digest(obj / "libVentusGVM.so"):
        raise ValueError("parent simulator not identical to its installed copy")
    source = (sim / "gvm.cpp").read_text()
    changed = change(source)
    (out / "gvm.cpp").write_text(changed)
    patch = difflib.unified_diff(source.splitlines(True), changed.splitlines(True), "a/gvm.cpp", "b/gvm.cpp")
    (out / "change.patch").write_text("".join(patch))
    lib = out / "overlay/lib"
    lib.mkdir(parents=True)

    def run(*cmd):
        with (out / "build.log").open("a") as log:
            print(shlex.join(map(str, cmd)), file=log, flush=True)
            subprocess.run(cmd, cwd=out, check=True, stdout=log, stderr=log)

    flags = ["-fcf-protection=none", "-faligned-new", "-fvisibility=hidden", "-fPIC", "-std=c++20", "-DSPDLOG_ACTIVE_LEVEL=SPDLOG_LEVEL_TRACE",
             "-DENABLE_GVM=1", "-Os", "-I", sim]
    if cache:
        flags.extend(["-DVENTUS_RTL_MODEL_THREADS=8", "-I", sim / "build/generated/gvm",
                      "-I", base / "spike/gvmref"])
    # Validate compilation with the untouched source before changing the object.
    run("g++", *flags, "-c", sim / "gvm.cpp", "-o", "original.o")
    if digest(out / "original.o") != digest(obj / "gvm.o"):
        raise ValueError("control recompilation differs from the installed object's build")
    run("g++", *flags, "-c", "gvm.cpp", "-o", "gvm.o")
    objects = ["gvm.o"]
    if cache:
        regenerate_identity(sim, out, variant)
        run("g++", *flags, "-c", "model_identity.cpp", "-o", "model_identity.o")
        objects.append("model_identity.o")
    shutil.copyfile(obj / "libVdut.a", out / "libVdut.a")
    run("ar", "r", "libVdut.a", *objects)
    run("g++", "-shared", "-o", lib / so, obj / "ventus_rtlsim.o", "libVdut.a", obj / "libverilated.a",
        "-lspdlog", "-lfmt", "-pthread", "-lpthread", "-lz", "-latomic", "-llz4", "-lgvmref",
        "-L", prefix / "lib", "-Wl,--enable-new-dtags", "-Wl,-rpath,$ORIGIN")
    inputs = [parent, sim / "gvm.cpp", obj / "gvm.o", obj / "ventus_rtlsim.o",
              obj / "libVdut.a", obj / "libverilated.a", prefix / "lib/libgvmref.so"]
    (out / "inputs.sha256").write_text("".join(f"{digest(p)}  {p}\n" for p in inputs))
    (out / "libraries.sha256").write_text(f"{digest(lib / so)}  overlay/lib/{so}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("prefix", type=Path)
    parser.add_argument("mode", choices=["nocache", "withcache"])
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir()
    (out / "exit-code").write_text("1\n")
    ablate(args.build.resolve(), out, args.prefix.resolve(), args.mode)
    (out / "exit-code").write_text("0\n")


if __name__ == "__main__":
    main()
