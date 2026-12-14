#!/usr/bin/env python3
"""Replay timed-out jobs using the original installed libraries, CPUs and seed.

Use --scale 3 to test completion or --scale 0.02 to observe forced cleanup.
Report the log byte offset immediately before the runner terminates the process
group. A subsequent FATAL line may be a cleanup artifact, not proof of deadlock.
"""
import argparse
import json
import multiprocessing
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import time

import regression


def run(name):
    directory, file = name.split("/")
    path = out / "logs" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with (base / "logs" / name).open("rb") as stream:
        header = stream.read(4096).decode(errors="replace")
    backend = re.search(r"^VENTUS_BACKEND: (.+)$", header, re.M)[1]
    node = int(re.search(r"^NUMACTL_NODE: (\d+)$", header, re.M)[1])
    cpus = tuple(map(int, re.search(r"^NUMACTL_CPUS: ([\d,]+)$", header, re.M)[1].split(",")))
    numa = sys.modules["ventus_regression_test.numa"].NumaBinding(node, cpus)
    index = cases.TEST_CASE_INDEX_BY_NAME[Path(file).stem]
    config = runner.BackendRunConfig(backend, directory, {index}, 1)
    job = runner.TestJob(config, index, cases.TEST_CASES[index], 1, 1, args.scale, numa)
    env = dict(os.environ, VENTUS_BACKEND=backend, VENTUS_VERILATOR_SEED=str(seed))
    marker = {}
    process = sys.modules["ventus_regression_test.process"]
    original = process.terminate_process_group

    def mark(pid):
        marker.update(pid=pid, pre_term_size=path.stat().st_size, mono_ns=time.monotonic_ns())
        original(pid)

    process.terminate_process_group = mark
    try:
        rc, tag = runner._run_single_rep(job, env, dict(os.environ))
    finally:
        process.terminate_process_group = original
    row = dict(log=name, runner_rc=rc, status=tag, termination=marker, **regression.parse(path))
    with path.open("rb") as logfile:
        offset = 0
        for line in logfile:
            if b"GVM ERROR[FATAL]" in line:
                row.update(fatal_offset=offset, fatal_line=line.strip().decode(errors="replace"))
                break
            offset += len(line)
    path.with_suffix(".json").write_text(json.dumps(row, indent=2) + "\n")
    print(name, rc, tag, marker, row.get("fatal_offset"), flush=True)
    return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--scale", required=True, type=float)
    args = parser.parse_args()
    base, out = args.base.resolve(), args.out.resolve()
    source = json.loads((base / "plan.json").read_text())
    prefix = Path(os.environ["VENTUS_INSTALL_PREFIX"])
    if source.get("overlay") or source.get("coverage") or prefix != Path(source["prefix"]) or args.scale <= 0:
        parser.error("This replay expects the original no-overlay prefix and a positive timeout scale")
    subprocess.run(["sha256sum", "--quiet", "-c", base / "libraries.sha256"], cwd=prefix / "lib", check=True)
    for key in ("VENTUS_GVM_COVERAGE", "VENTUS_GVM_STORE", "VENTUS_GVM_DRAIN", "VENTUS_GVM_DISASM_CACHE"):
        os.environ.pop(key, None)
    records = json.loads((base / "records.json").read_text())
    logs = [row["log"] for row in records if row["result"] == "timeout"]
    seed = source["seed"]
    out.mkdir()
    plan = dict(start=regression.now(), source=str(base), scale=args.scale, seed=seed, logs=logs)
    (out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    _, cases, _ = regression.load_runner(out)
    runner = sys.modules["ventus_regression_test.runner"]
    runner._active_pids = {}
    with multiprocessing.get_context("fork").Pool(min(len(logs), 6)) as pool:
        rows = pool.map(run, logs)
    (out / "records.json").write_text(json.dumps(rows, indent=2) + "\n")
    (out / "finished").write_text(regression.now() + "\n")
