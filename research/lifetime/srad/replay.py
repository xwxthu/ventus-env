#!/usr/bin/env python3
"""Repeat the SRAD discrepancy under identical host and GVM checks."""
import argparse
import concurrent.futures
import json
import multiprocessing
import os
from pathlib import Path
import resource
import sys
here = Path(__file__).resolve().parent
repo = here.parents[2]
sys.path.insert(0, str(repo / "research/scripts/loads"))
if not __debug__:
    raise RuntimeError("Run without -O")
import endprg
from regression import parse

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("out", type=Path)
p.add_argument("--build", type=Path, required=True)
p.add_argument("--reference", type=Path, required=True)
p.add_argument("--mode", choices=("r9", "r10", "r11", "r12", "regs", "lsu"), required=True)
p.add_argument("--seeds", nargs="+", type=int, default=[10086, 711337])
a = p.parse_args()
if "GVM_WAVEFORM_FILENAME" in os.environ and len(a.seeds) != 1:
    p.error("Use one seed per waveform")
cfg = argparse.Namespace(ref=a.reference.resolve())
out = a.out.resolve()
out.mkdir(parents=True)
prefix = a.build.resolve() / "overlay"
setattr(cfg, a.mode, prefix)
lib = prefix / "lib/libVentusGVM-withcache.so"
if endprg.digest(lib) != endprg.digest(prefix / "lib/libVentusGVM.so"):
    raise ValueError("Incorrect library alias")
plan = {str(lib): endprg.digest(lib)}
for path in (Path(__file__), Path(endprg.__file__), cfg.ref / "lib/libgvmref.so",
             repo / "install/lib/libgvm_driver.so"):
    plan[str(path)] = endprg.digest(path)
jobs = [(a.mode, seed, "srad_1_1_64") for seed in a.seeds]
(out / "plan.json").write_text(json.dumps(dict(hashes=plan, jobs=jobs, command=sys.argv, cpus=sorted(os.sched_getaffinity(0))), indent=2))
endprg.out = out
endprg.args = cfg
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
_, endprg.cases, _ = endprg.load_runner(out)
endprg.runner = sys.modules["ventus_regression_test.runner"]
endprg.runner._active_pids = {}
with concurrent.futures.ProcessPoolExecutor(max_workers=4, mp_context=multiprocessing.get_context("fork")) as pool:
    results = list(pool.map(endprg.execute, jobs))
for row in results:
    path = out / f"logs/{row['variant']}-{row['seed']}/srad_1_1_64.log"
    parsed = parse(path)
    assert row["log"] == parsed["sha256"]
    s = json.loads(path.with_suffix(".jsonl").read_text())
    row.update(alarms=parsed["alarms"], first=parsed["first"], totals=s["totals"], late=s["late_vreg_received"],
               lanes=s["vreg_failed_lanes"], active=s["vreg_active_lanes"], compared=s["vreg_compared_lanes"])
(out / "results.json").write_text(json.dumps(results, indent=2))
