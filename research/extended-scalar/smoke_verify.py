#!/usr/bin/env python3
"""Read back the eight production-library runs and their unmodified R12 ELF inputs."""
import argparse
from itertools import product
import json
from pathlib import Path
import struct

from check import BASE, MODES, LIBS, loaded, sha
from run import GUARD


def verify(build, out):
    smoke = out / "smoke"
    rows = json.loads((smoke / "summary.json").read_text())
    assert [(r["cache"], r["dest"]) for r in rows] == list(product(MODES, (0, 31, 32, 33)))
    for row in rows:
        cache, dest = row["cache"], row["dest"]
        wd = smoke / f"{cache}-x{dest}-0"
        source = BASE / f"gvm-{MODES[cache]}" / f"x{dest}-0"
        lib = build / "overlay/lib" / f"libVentusGVM-{cache}.so"
        loaded(wd, [*LIBS, lib])
        assert sha(lib) == row["library"]
        assert sha(source / "kernel.riscv") == sha(wd / "kernel.riscv") == row["kernel"]
        assert sha(source / "result.bin") == sha(wd / "result.bin") == row["result"]
        assert (source / "input.bin").read_bytes() == (wd / "input.bin").read_bytes()
        expected = (wd / "input.bin").read_bytes() + struct.pack("<32I", 0x12345678 if dest else 0, *[GUARD]*31)
        assert (wd / "result.bin").read_bytes() == expected
        metrics = json.loads((wd / "metrics.jsonl").read_text())
        assert metrics["event"] == "finish" and metrics["drain_completed"] == 1
        assert not any(metrics["totals"][k] for k in ("pending", "failed", "unretired", "unknown"))
        loads = metrics["by_opcode"]["3"]
        assert loads == row["loads"] and loads["compared"] == 1 + (dest != 0) and loads["skipped_x0"] == (dest == 0)
    print(f"{len(rows)} production-library smoke tests checked")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("build", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    verify(args.build.resolve(), args.out.resolve())
