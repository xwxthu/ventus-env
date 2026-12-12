#!/usr/bin/env python3
"""Execute clean, injected, or repaired microkernels while retaining every per-case artifact."""
import argparse
import concurrent.futures
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
CASES = ("F01", "F02", "F03")
BACKENDS = ("spike", "rtl-no-cache", "gvm-no-cache", "rtl-with-cache", "gvm-with-cache")


def job(out, case, backend, overlay, expectation, suite, prefix, seed):
    target = out/case/backend
    cmd = [sys.executable, str(ROOT/"research/faults/bench.py"), "run", case,
           "--prefix", str(prefix), "--backend", backend, "--expect", expectation,
           "--out", str(target), "--suite", suite, "--seed", str(seed)]
    if overlay:
        cmd.extend(["--overlay", str(overlay)])
    log = out/f"{case}-{backend}.log"
    t = time.monotonic()
    with log.open("w") as stream:
        result = subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT)
    row = dict(case=case, backend=backend, elapsed_s=round(time.monotonic()-t, 6), cmd=cmd,
               returncode=result.returncode, log=log.name)
    if (target/"result.json").exists():
        report = json.loads((target/"result.json").read_text())
        rows = [r for r in report.values() if isinstance(r, dict) and "ok" in r]
        row.update(inputs=len(rows), passed=sum(r["ok"] for r in rows),
                   detected=sum(r.get("gvm", {}).get("signature_match", False) for r in rows),
                   outputs=[r.get("result_sha256") for r in rows])
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--prefix", type=Path, default=ROOT/"install")
    p.add_argument("--case", nargs="+", choices=CASES, default=CASES)
    p.add_argument("--backend", nargs="+", choices=BACKENDS, default=BACKENDS)
    p.add_argument("--overlay", help="Optional overlay path, use {case} for per-case directories")
    p.add_argument("--expect", choices=["injected", "clean"], default="clean")
    p.add_argument("--suite", choices=["pair", "holdout"], default="pair")
    p.add_argument("--seed", type=int, default=10086)
    p.add_argument("--jobs", type=int, default=2)
    a = p.parse_args()
    if a.expect == "injected" and not a.overlay:
        p.error("Supply overlays for all injected variants")
    if len(set(a.case)) < len(a.case) or len(set(a.backend)) < len(a.backend):
        p.error("Duplicate job")
    out = a.out.resolve()
    out.mkdir(parents=True)
    plan = []
    for case in a.case:
        for backend in a.backend:
            overlay = Path(a.overlay.format(case=case)).resolve() if a.overlay and backend != "spike" else None
            expected = "clean" if backend == "spike" else a.expect
            plan.append((out, case, backend, overlay, expected, a.suite, a.prefix.resolve(), a.seed))
    meta = dict(start=datetime.now(timezone.utc).isoformat(), args=sys.argv[1:],
                head=subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip())
    (out/"plan.json").write_text(json.dumps(meta, indent=2)+"\n")
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as pool:
        results = [f.result() for f in [pool.submit(job, *args) for args in plan]]
    (out/"records.json").write_text(json.dumps(results, indent=2)+"\n")
    complete = all(r["returncode"] == 0 and r.get("inputs", 0) > 0 and r["passed"] == r["inputs"]
                   for r in results)
    for case in a.case:
        comparison = [r.get("outputs") for r in results if r["case"] == case and
                      (r["backend"] != "spike" or a.expect == "clean")]
        if comparison and any(row != comparison[0] for row in comparison):
            complete = False
    code = 0 if complete else 1
    (out/"exit-code").write_text(f"{code}\n")
    print(out, sum(r.get("passed", 0) for r in results), "matched inputs across", len(results), "runs")
    return code


if __name__ == "__main__":
    sys.exit(main())
