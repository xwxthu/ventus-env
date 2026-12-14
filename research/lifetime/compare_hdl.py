#!/usr/bin/env python3
"""Compare generated HDL modules across independent R10, R11 and R12 builds."""
import argparse
import hashlib
import json
import re
from pathlib import Path


def checksum(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def fingerprints(build, mode):
    sub = "sim-verilator-nocache" if mode.startswith("nocache") else "sim-verilator"
    kind = mode.split("-")[-1]
    base = build / "gpgpu" / sub / "build/generated" / kind
    files = {p.relative_to(base).as_posix(): checksum(p)
             for p in base.rglob("*") if p.suffix in (".sv", ".v") and p.is_file()}
    if mode == "withcache-rtl":
        raw = (base / "dut.v").read_bytes()
        module, = re.finditer(rb"^module Scheduler\(.*?^endmodule\b", raw, re.M | re.S)
        files["dut.v::Scheduler"] = hashlib.sha256(module.group()).hexdigest()
        files["dut.v::rest"] = hashlib.sha256(raw[:module.start()] + raw[module.end():]).hexdigest()
    if not files:
        raise ValueError(f"No HDL under {base}")
    return files


def compare(mode, roots):
    sets = {}
    for name, folder in roots.items():
        data = json.loads((folder / mode / "inputs.json").read_text())
        build = Path(data["build"])
        sets[name] = fingerprints(build, mode)
    files = sorted(set.union(*(set(items) for items in sets.values())))
    changed = {p: {k: sets[k].get(p) for k in roots}
               for p in files if len({sets[k].get(p) for k in roots}) > 1}
    return dict(items=len(files), changed=changed, identical=len(files)-len(changed),
                hashes=sets["r10"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("r10", "r11", "r12"):
        p.add_argument(name, type=Path)
    roots = vars(p.parse_args())
    summary = {f"{cache}-{observer}": compare(f"{cache}-{observer}", roots)
               for cache in ("nocache", "withcache") for observer in ("rtl", "gvm")}
    print(json.dumps(summary, indent=2))
