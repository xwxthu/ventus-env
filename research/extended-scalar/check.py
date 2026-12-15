#!/usr/bin/env python3
"""Run R13 directly against the archived LW ELF images or the full GVM regression."""
import argparse
import json
import os
from pathlib import Path
import resource
import shutil
import sys

from build import HERE, REPO, BUILD, REF, sha
sys.path.insert(0, str(REPO / "research/scripts"))
sys.path.insert(0, str(REPO / "research/core/store"))
import regression
from run import execute, loaded

PREFIX = REPO / "install"
BASE = BUILD.parent / "runs/xreg-20261215"
LIBS = [PREFIX / "lib/libventus_driver.so", PREFIX / "lib/libgvm_driver.so", REF / "lib/libgvmref.so"]
MODES = {"nocache": "no-cache", "withcache": "with-cache"}


def smoke(out, overlay):
    out.mkdir()
    evidence = []
    for cache, mode in MODES.items():
        for dest in (0, 31, 32, 33):
            case = f"x{dest}-0"
            src = BASE / f"gvm-{mode}" / case
            wd = out / f"{cache}-{case}"
            wd.mkdir()
            for f in ("kernel.riscv", "input.bin"):
                shutil.copyfile(src / f, wd / f)
            settings = json.loads((src / "settings.json").read_text())
            settings.update(VENTUS_GVM_COVERAGE=str(wd / "metrics.jsonl"),
                            LD_LIBRARY_PATH=os.pathsep.join(map(str, (overlay / "lib", REF / "lib", PREFIX / "lib"))))
            (wd / "settings.json").write_text(json.dumps(settings, indent=2))
            execute([BASE / "loader", "80000010"], wd, settings, "sim.log")
            lib = overlay / "lib" / f"libVentusGVM-{cache}.so"
            loaded(wd, [*LIBS, lib])
            assert (wd / "result.bin").read_bytes() == (src / "result.bin").read_bytes()
            row = json.loads((wd / "metrics.jsonl").read_text())
            assert row["event"] == "finish" and row["drain_completed"] == 1
            assert not any(row["totals"][k] for k in ("pending", "unknown", "unretired", "failed"))
            loads = row["by_opcode"]["3"]
            assert loads["compared"] == 1 + int(dest != 0) and loads["skipped_x0"] == int(dest == 0)
            evidence.append(dict(cache=cache, dest=dest, loads=loads, library=sha(lib), kernel=sha(wd/"kernel.riscv"),
                                 result=sha(wd / "result.bin")))
    (out / "summary.json").write_text(json.dumps(evidence, indent=2) + "\n")


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["smoke", *MODES])
    parser.add_argument("build", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--jobs", type=int, default=56)
    args = parser.parse_args()
    root = args.build.resolve()
    assert (root / "exit-code").read_text().strip() == "0"
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    overlay = root / "overlay"
    if args.case == "smoke":
        return smoke(args.out.resolve() / "smoke", overlay)
    out = args.out.resolve() / f"{args.case}-gvm"
    out.mkdir()
    key = MODES[args.case]
    regression.MATRIX = f"gvm-{key}:rtl-{key}"
    files = [Path(__file__).resolve(), Path(regression.__file__), root / "source.rev",
             root / args.case / "inputs.json", *LIBS, overlay / "lib" / f"libVentusGVM-{args.case}.so"]
    (out / "inputs.json").write_text(json.dumps(dict(command=sys.argv, hashes={str(p):sha(p) for p in files}), indent=2))
    os.environ.update(VENTUS_GVM_STORE="1", VENTUS_GVM_DRAIN="1", VENTUS_GVM_DISASM_CACHE="1")
    return regression.launch(out, argparse.Namespace(repeat=1, jobs=args.jobs, seed=10086, numa="auto",
                             coverage=True, dry_run=False, timeout_scale=4.0, overlay=overlay, reference=REF))


if __name__ == "__main__":
    sys.exit(main())
