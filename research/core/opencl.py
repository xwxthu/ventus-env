#!/usr/bin/env python3
"""Replay a selected OpenCL case on both cache modes, changing only the drain switch."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import resource
import sys

REPO = Path(__file__).resolve().parents[2]


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--ref", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=10086)
    parser.add_argument("cases", nargs="+")
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    out = args.out.resolve()
    out.mkdir(parents=True)
    spec = importlib.util.spec_from_file_location("driver", REPO/"research/scripts/regression.py")
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)
    _, cases, _ = driver.load_runner(out)
    runner = sys.modules["ventus_regression_test.runner"]
    runner._active_pids = {}  # Single-process run, no multiprocessing.Manager.
    prefix = Path(os.environ["VENTUS_INSTALL_PREFIX"])
    lib = args.overlay.resolve()/"lib"
    ref = args.ref.resolve()/"lib"
    env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join((str(lib), str(ref), os.environ["LD_LIBRARY_PATH"])),
               VENTUS_GVM_STORE="1", VENTUS_VERILATOR_SEED=str(args.seed))
    files = [lib/"libVentusGVM-nocache.so", lib/"libVentusGVM-withcache.so",
             ref/"libgvmref.so", prefix/"lib/libventus_driver.so", prefix/"lib/libgvm_driver.so", Path(__file__)]
    plan = dict(cases=args.cases, seed=args.seed, prefix=str(prefix), hashes={str(p):sha(p) for p in files})
    (out/"plan.json").write_text(json.dumps(plan, indent=2))
    rows = []
    for case in args.cases:
        index = cases.TEST_CASE_INDEX_BY_NAME[case]
        for backend in ("gvm-no-cache", "gvm-with-cache"):
            for drain in (0, 1):
                name = f"{backend}-{drain}"
                directory = out/"logs"/name
                directory.mkdir(exist_ok=True, parents=True)
                file = directory/f"{case}.jsonl"
                config = runner.BackendRunConfig(backend, name, {index}, 1)
                job = runner.TestJob(config, index, cases.TEST_CASES[index], 1, 1, 1.0)
                runtime = dict(env, VENTUS_BACKEND=backend, VENTUS_GVM_DRAIN=str(drain),
                               VENTUS_GVM_COVERAGE=str(file))
                rc, tag = runner._run_single_rep(job, runtime, dict(os.environ))
                row = dict(backend=backend, drain=drain, case=case, runner_rc=rc, tag=tag, **driver.parse(file.with_suffix(".log")))
                if file.is_file():
                    sample = json.loads(file.read_text())
                    if sample["backend"] != backend or sample["drain_enabled"] != bool(drain):
                        raise ValueError("wrong GVM model")
                    row.update(summary=sample["totals"], fields={k:v for k,v in sample.items()
                               if k.startswith(("vreg_", "drain_", "store_")) or k in ("event", "endprg")})
                rows.append(row)
                print(case, backend, drain, rc, tag, row.get("summary"), row.get("alarms"), flush=True)
                (out/"results.json").write_text(json.dumps(rows, indent=2))
    if any(r["rc"] != "0" or r["result"] != "ok" or r["gvm_error"] or "summary" not in r or
           r["fields"]["event"] != "finish" or r["fields"]["drain_pending"] or
           (r["drain"] and (r["summary"]["unretired"] or r["summary"]["pending"])) for r in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
