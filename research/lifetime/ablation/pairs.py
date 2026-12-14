#!/usr/bin/env python3
"""Paired nn_64k ablations. Complete data collection and zero errors are separate endpoints."""
from pathlib import Path
import argparse
import concurrent.futures
import json
import multiprocessing
import os
import resource
import sys

if not __debug__:
    raise RuntimeError("Run without -O")
a = Path(__file__).resolve().parent
exp = a.parents[4] / "experiments"
lab = exp.parent / "fork/ventus-env/research/scripts/loads"
sys.path.insert(0, str(lab))
import endprg

SEEDS = (10086, 711337)
MODES = ("regs", "lsu")
JOBS = [(key, seed, "nn_64k") for key in MODES for seed in SEEDS]
BASE = exp / "runs/core-r9-candidate-20261214"
config = argparse.Namespace(ref=exp / "build-logs/ref-R5-20261212-194737/install")
for mode in MODES:
    setattr(config, mode, exp / f"build-logs/core-R10-{mode}-20261214/overlay")


def collect(out):
    out.mkdir()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    endprg.out = out
    endprg.args = config
    _, endprg.cases, _ = endprg.load_runner(out)
    endprg.runner = sys.modules["ventus_regression_test.runner"]
    endprg.runner._active_pids = {}
    source = json.loads((BASE / "plan.json").read_text())
    files = [Path(__file__), Path(endprg.__file__), a / "plan.md", a.parent / "build.sh",
             config.ref / "lib/libgvmref.so", Path(os.environ["VENTUS_INSTALL_PREFIX"]) / "lib/libgvm_driver.so"]
    for f in files:
        if str(f) in source["hashes"]:
            assert endprg.digest(f) == source["hashes"][str(f)]
    terms = dict(regs="vectorReg.pending || scalarReg.pending", lsu="!io.fence_end")
    full = (lab / "endprg.patch").read_text()
    original = exp / "build-logs/core-R9-endprg-20261214-1045"
    rtl = "gpgpu/ventus/src/pipeline/scoreboard.scala"
    for mode in MODES:
        b = getattr(config, mode).parent
        status = "2" if (b / "recovery").is_dir() else (b / "exit-code").read_text().strip()
        if status == "2":
            assert (b / "recovery/exit-code").read_text().strip() == "0"
            assert (b / "recovery/libraries.sha256").read_text().split()[0] == endprg.digest(b / "overlay/lib/libVentusGVM-withcache.so")
        else:
            assert status == "0"
        assert (b / "source.rev").read_text() == (original / "source.rev").read_text()
        assert (b / "spike.rev").read_text() == (original / "spike.rev").read_text()
        assert (b / "modules.txt").read_text() == (original / "modules.txt").read_text()
        assert (b / "1.patch").read_text() == full.replace("vectorReg.pending || scalarReg.pending || !io.fence_end", terms[mode])
        assert (b / rtl).read_text() == (original / rtl).read_text().replace("vectorReg.pending || scalarReg.pending || !io.fence_end", terms[mode])
        files.extend([b / "overlay/lib/libVentusGVM-withcache.so", b / "1.patch", b / "source.rev", b / "spike.rev", b / "modules.txt", b / rtl])
    plan = dict(jobs=JOBS, command=sys.argv, inputs={str(f): endprg.digest(f) for f in files},
                cpus=sorted(os.sched_getaffinity(0)), load=os.getloadavg())
    (out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    with concurrent.futures.ProcessPoolExecutor(max_workers=4, mp_context=multiprocessing.get_context("fork")) as pool:
        list(pool.map(endprg.execute, JOBS))


def audit(out):
    p = json.loads((out / "plan.json").read_text())
    assert [tuple(job) for job in p["jobs"]] == JOBS
    for f, digest in p["inputs"].items():
        assert endprg.digest(Path(f)) == digest, f
    rows = []
    for folder, modes in ((BASE, ("original", "candidate")), (out, MODES)):
        endprg.out = folder
        for mode in modes:
            for seed in SEEDS:
                row = endprg.check((mode, seed, "nn_64k"))
                assert row["issued"] == 233472 and row["selected"] == row["compared"] == 196608
                row["clean"] = not row["alarms"] and not row["failed"] and not row["late"]
                rows.append(row)
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.run:
        collect(args.out.resolve())
    else:
        audit(args.out.resolve())
