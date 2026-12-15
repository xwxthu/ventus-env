#!/usr/bin/env python3
"""Hold the R13 circuit and checker fixed while replacing the scalar selection table."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys

from measure import BASE, EXP, REPO, BACKENDS, digest


def execute(wd, label, cmd):
    (wd / (label + ".json")).write_text(json.dumps(list(map(str, cmd)), indent=2))
    with (wd / (label + ".log")).open("wb") as stream:
        subprocess.run(cmd, cwd=wd, check=True, stdout=stream, stderr=subprocess.STDOUT)


def build(out, cache):
    old = BASE.parents[1] / cache
    wd = out / cache
    wd.mkdir()
    cc = json.loads((old / "compile.json").read_text())
    cc[-2] = "gvm_care_insns.o"
    src = Path(cc[-1]).with_name("gvm_care_insns.cpp")
    expected = subprocess.check_output(["git", "show", f"339f921:{src.relative_to(REPO/'gpgpu')}"], cwd=REPO/"gpgpu")
    assert src.read_bytes() == expected
    cc[-1] = src
    execute(wd, "compile", cc)
    link = json.loads((old / "link.json").read_text())
    link.insert(link.index(str(old / "gvm.o")), wd / "gvm_care_insns.o")
    lib = out / "lib" / f"libVentusGVM-{cache}.so"
    link[-1] = lib
    execute(wd, "link", link)
    mapping = (wd / "link.map").read_text()
    for name in ("gvm.o", "gvm_care_insns.o"):
        assert f"libVdut.a({name})" not in mapping
    assert f"LOAD {wd / 'gvm_care_insns.o'}" in mapping and f"LOAD {old / 'gvm.o'}" in mapping
    files = [src, Path(__file__).resolve(), old / "compile.json", old / "link.json",
             *(Path(x) for x in link if Path(x).is_absolute())]
    (wd / "inputs.json").write_text(json.dumps({str(x):digest(x) for x in files}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    out = parser.parse_args().out.resolve()
    (out / "lib").mkdir(parents=True)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda key: build(out,key), BACKENDS))
    (out / "exit-code").write_text("0\n")
