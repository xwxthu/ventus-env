#!/usr/bin/env python3
"""Compare the unmodified and producer-draining cached RTL with identical R9 GVM.

The original diagnostics and process statuses are always retained. A successful
paired experiment requires complete counter exports, equal instruction coverage,
reproduction on the original seed and no alarm on the modified design.
"""
import argparse
import concurrent.futures
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import re
import resource
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from regression import load_runner, parse
from audit_matrix import ISSUED

CYCLES = re.compile(rb"\[TESTCASE TOTAL\] \[INST\+CYCLE\] active cycles\s*:\s*(\d+)")
CASES = ("nn_64k", "matadd", "gaussian_16", "nn_1024", "vecadd_4096", "lud_64", "mnist_conv_small",
         "nw_80", "hotspot3D_64x8_i1", "backprop_1024")
SEEDS = (10086, 711337)
BACKEND = "gvm-with-cache"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def jobs():
    for seed in SEEDS:
        for case in CASES if seed == SEEDS[0] else CASES[:1]:
            for variant in ("original", "candidate"):
                yield (variant, seed, case)


def execute(job):
    variant, seed, case = job
    label = f"{variant}-{seed}"
    path = out / "logs" / label / (case + ".jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    i = cases.TEST_CASE_INDEX_BY_NAME[case]
    backend = runner.BackendRunConfig(BACKEND, label, {i}, 1)
    spec = runner.TestJob(backend, i, cases.TEST_CASES[i], 1, 1, 2.0)
    overlay = getattr(args, variant).resolve()
    runtime = dict(os.environ, VENTUS_BACKEND=BACKEND, VENTUS_GVM_STORE="1", VENTUS_GVM_DRAIN="1",
                   VENTUS_GVM_DISASM_CACHE="1", VENTUS_GVM_COVERAGE=str(path), VENTUS_VERILATOR_SEED=str(seed),
                   LD_LIBRARY_PATH=os.pathsep.join((str(overlay / "lib"), str(args.ref.resolve() / "lib"),
                                                   os.environ["LD_LIBRARY_PATH"])))
    rc, tag = runner._run_single_rep(spec, runtime, dict(os.environ))
    row = dict(variant=variant, seed=seed, case=case, rc=rc, tag=tag, log=digest(path.with_suffix(".log")),
               coverage=digest(path) if path.is_file() else None)
    path.with_suffix(".json").write_text(json.dumps(row, indent=2))
    print(job, rc, tag, flush=True)
    return row


def check(job):
    variant, seed, case = job
    path = out / "logs" / f"{variant}-{seed}" / (case + ".log")
    row = json.loads(path.with_suffix(".json").read_text())
    log = parse(path)
    assert log["sha256"] == row["log"] and digest(path.with_suffix(".jsonl")) == row["coverage"]
    assert row["rc"] == 0 and row["tag"] == log["result"] == "ok" and log["rc"] == "0", job
    issued = cycles = waits = 0
    with path.open("rb") as stream:
        for line in stream:
            waits += b"REF barrier is still waiting for the workgroup" in line
            if b"TESTCASE TOTAL" in line:
                if m := CYCLES.search(line):
                    cycles = int(m[1])
                if m := ISSUED.search(line):
                    issued = int(m[1])
    s = json.loads(path.with_suffix(".jsonl").read_text())
    t = s["totals"]
    assert s["backend"] == BACKEND and s["event"] in ("finish", "process_exit") and cycles > 0
    assert s["drain_started"] == s["drain_completed"] == s["endprg"] > 0
    assert s["late_vreg_expected"] == s["late_vreg_received"]
    assert s["store_enabled"] and s["drain_enabled"] and s["disasm_cache"]
    assert s["store_selected"] == s["store_compared"] and not s["store_failed"] and not s["store_protocol_errors"]
    assert issued == s["dispatch_events"] == t["tracked"] + s["endprg"]
    assert s["pc_checks"] == log["retire_log_lines"] + s["barrier_retries"] and not s["pc_mismatches"]
    assert log["retire_log_lines"] == t["retired"] + waits
    assert t["tracked"] == t["retired"] == t["pics"] + t["skipped"]
    assert t["pics"] == t["compared"] == t["failed"] + t["passed"]
    for key, value in t.items():
        assert value == sum(op[key] for op in s["by_opcode"].values()), (job, key)
    return dict(variant=variant, seed=seed, case=case, issued=issued, selected=t["pics"], compared=t["compared"],
                failed=t["failed"], lane_failures=s["vreg_failed_lanes"], overlap=s["overlap_reuses"],
                late=s["late_vreg_received"], active_cycles=cycles, export=s["event"], alarms=log["alarms"])


def audit():
    rows = [check(job) for job in jobs()]
    issues = []
    for a, b in zip(rows[::2], rows[1::2]):
        for k in ("case", "seed", "issued", "selected", "compared"):
            if a[k] != b[k]:
                issues.append((a["case"], a["seed"], k, a[k], b[k]))
        if b["failed"] or b["alarms"] or b["late"]:
            issues.append((b["case"], b["seed"], "candidate error or overlap"))
        if a["case"] == "nn_64k":
            if a["seed"] == 10086 and (a["failed"], a["lane_failures"], a["late"]) != (8, 256, 25):
                issues.append((a["case"], a["seed"], "original failure pattern changed"))
        elif a["failed"] or a["alarms"]:
            issues.append((a["case"], a["seed"], "original control alarm"))
    return dict(rows=rows, issues=issues)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O for verification")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    for arg in ("ref", "original", "candidate"):
        parser.add_argument("--"+arg, type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    report = out / "results.json"
    if not args.verify:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        out.mkdir()
        _, cases, _ = load_runner(out)
        runner = sys.modules["ventus_regression_test.runner"]
        runner._active_pids = {}
        files = [Path(__file__), HERE / "endprg.patch", args.ref / "lib/libgvmref.so",
                 Path(os.environ["VENTUS_INSTALL_PREFIX"]) / "lib/libgvm_driver.so"]
        for overlay in (args.original, args.candidate):
            lib = overlay / "lib/libVentusGVM-withcache.so"
            assert digest(lib) == digest(overlay / "lib/libVentusGVM.so")
            files.append(lib)
        (out / "plan.json").write_text(json.dumps(dict(jobs=list(jobs()), command=sys.argv,
            hashes={str(p.resolve()): digest(p) for p in files}), indent=2))
        with concurrent.futures.ProcessPoolExecutor(max_workers=args.jobs, mp_context=multiprocessing.get_context("fork")) as pool:
            list(pool.map(execute, jobs()))
        results = audit()
        report.write_text(json.dumps(results, indent=2)+"\n")
    else:
        results = audit()
        assert results == json.loads(report.read_text())
    print(json.dumps(results["issues"]))
    raise SystemExit(int(bool(results["issues"])))
