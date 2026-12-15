#!/usr/bin/env python3
"""Relink two production R13 libraries, replacing only gvm.o from each R12 archive."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BUILD = REPO.parents[1] / "experiments/build-logs"
REF = BUILD / "ref-R5-20261212-194737/install"
BACKENDS = {"nocache": ("core-R12-nocache-gvm-20261214", "sim-verilator-nocache"),
            "withcache": ("core-R12-gvm-20261214", "sim-verilator")}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def command(directory, name, cmd):
    (directory / f"{name}.json").write_text(json.dumps(list(map(str, cmd)), indent=2) + "\n")
    with (directory / f"{name}.log").open("wb") as stream:
        subprocess.run(cmd, cwd=directory, stdout=stream, stderr=subprocess.STDOUT, check=True)


def build_one(root, key):
    base, sim = BACKENDS[key]
    cwd = root / key
    cwd.mkdir()
    old = BUILD / base
    src = REPO / "gpgpu" / sim
    (obj,) = (old / "gpgpu" / sim / "build/libVentusGVM").glob("*release*")
    (compile_line,) = (x for x in (old / "build.log").read_text().splitlines() if " -o gvm.o " in x)
    compile_cmd = shlex.split(compile_line)
    if not compile_cmd[-1].endswith("/gvm.cpp") or (old / "exit-code").read_text().strip() != "0":
        raise ValueError("Unexpected R12 build")
    compile_cmd[-1] = src / "gvm.cpp"
    compile_cmd.insert(2, "-I" + str(obj))
    command(cwd, "compile", compile_cmd)
    lib = root / "overlay/lib" / f"libVentusGVM-{key}.so"
    files = [obj / n for n in ("ventus_rtlsim.o", "libVdut.a", "libverilated.a")]
    cmd = ["c++", "-O2", "-std=c++20", "-shared", "-fPIC", "-fvisibility=hidden",
           "-Wl,-z,defs", "-Wl,-Map,link.map", cwd / "gvm.o", *files, "-lspdlog", "-lfmt",
           "-pthread", "-lpthread", "-lz", "-latomic", "-llz4", "-L" + str(REF / "lib"),
           "-lgvmref", "-o", lib]
    command(cwd, "link", cmd)
    link_map = (cwd / "link.map").read_text()
    if "libVdut.a(gvm.o)" in link_map or f"LOAD {cwd / 'gvm.o'}" not in link_map:
        raise ValueError("linker selected archived checker")
    dependencies = (cwd / "gvm.d").read_text().replace(chr(92), " ").split()[1:]
    manifest = [*files, *(Path(name).resolve() for name in dependencies), cwd / "gvm.o", lib,
                Path(__file__).resolve(), REF / "lib/libgvmref.so", old / "source.rev", old / "build.log"]
    (cwd / "inputs.json").write_text(json.dumps({str(f): sha(f) for f in manifest}, indent=2) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    root = p.parse_args().output.resolve()
    lib = root / "overlay/lib"
    lib.mkdir(parents=True)
    (root / "source.rev").write_bytes(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO / "gpgpu"))
    (root / "source.diff").write_bytes(subprocess.check_output(["git", "diff", "HEAD"], cwd=REPO / "gpgpu"))
    (root / "command.json").write_text(json.dumps(sys.argv) + "\n")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda key: build_one(root, key), BACKENDS))
    (lib / "libVentusGVM.so").symlink_to("libVentusGVM-withcache.so")
    (root / "exit-code").write_text("0\n")


if __name__ == "__main__":
    main()
