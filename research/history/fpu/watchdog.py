#!/usr/bin/env python3
"""Test the interval boundary at which the cached clean model is cut off after endprg."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

from compare import check
from run import ROOT, analyze, digest
from cases import CASES

# Derived from the cached direct33 calibration: the last PMU change is at 2595,
# the host accepts completion at 7855, and the simulator advances in steps of five.
INTERVALS = (5000, 5255, 5256, 50000)


def classify(root):
    report = json.loads((root / "report.json").read_text())
    row, = report["results"]
    case = root / "direct33"
    log = (case / "sim.log").read_text()
    parsed = analyze(log.splitlines(), CASES["direct33"], row["pc"])
    counts = json.loads((case / "metrics.jsonl").read_text())
    check(report["expect"] == "clean" and report["backend"] == "gvm" and
          report["comparator"] == "fixed" and row["case"] == "direct33", "wrong PMU control")
    check(not row["missing_libs"] and not row["timeout"], "infrastructure failure")
    check(parsed["mask_ok"] and parsed["data_ok"] and parsed["retired"] == parsed["writes"] == 1 and
          parsed["dut_vd"] == 33 and not parsed["errors"], "wrong result or GVM diagnostic")
    check(counts["endprg"] == 1 and counts["pc_mismatches"] == 0 and
          counts["totals"]["compared"] == counts["totals"]["passed"] > 0 and
          all(counts["totals"][k] == 0 for k in ("failed", "pending", "unretired",
                                                 "discarded_pending", "discarded_unretired")),
          "scoreboard or incomplete comparison cannot establish a control")
    check("0x800000a4 0x0815607b lsu.w finish" in log, "store did not finish")
    stop, = re.findall(r"@(\d+) GVM info: endprg dispatched", log)
    done = re.findall(r"@(\d+) kernel0\s+probe finished", log)
    result = dict(interval=report["watchdog"], endprg=int(stop), exit_code=row["exit_code"],
                  false_alarm=False, pmu_alarm=None, kernel_done=None, last_progress=None)
    hang = parsed["hang"]
    if hang:
        check(not report["ok"] and row["exit_code"] == 1 and counts["event"] == "sim_error" and
              not done and not (case / "result.bin").exists(), "unexpected PMU stop")
        check(hang["time"] > int(stop) and hang["interval"] == report["watchdog"] and
              "PMU watchdog reported hang during kernel execution" in log, "not a post-endprg timeout")
        result.update(false_alarm=True, pmu_alarm=hang["time"], last_progress=hang["time"] - hang["interval"])
    else:
        check(report["ok"] and row["exit_code"] == 0 and counts["event"] == "finish" and len(done) == 1,
              "control failed without PMU alarm")
        check(digest(case / "result.bin") == row["output_sha256"], "changed result")
        result.update(kernel_done=int(done[0]))
    return result


def audit(root):
    rows = [classify(root / str(i)) for i in INTERVALS]
    reports = [json.loads((root / str(i) / "report.json").read_text()) for i in INTERVALS]
    for field in ("library_sha256", "source_sha256", "seed", "backend"):
        check(all(r[field] == reports[0][field] for r in reports), f"different {field}")
    for field in ("input_sha256", "kernel_sha256"):
        check(len({r["results"][0][field] for r in reports}) == 1, f"different {field}")
    check([r["false_alarm"] for r in rows] == [True, True, False, False], "unexpected interval boundary")
    check(len({r["endprg"] for r in rows}) == 1, "different endprg")
    check(rows[0]["last_progress"] == rows[1]["last_progress"], "different last progress")
    check(rows[2]["kernel_done"] == rows[3]["kernel_done"] == rows[1]["pmu_alarm"] + 5,
          "two neighboring thresholds did not straddle final non-idle sample")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--prefix", type=Path)
    parser.add_argument("--r4-build", type=Path)
    parser.add_argument("--seed", type=int, default=10086)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--classify", action="store_true", help="verify an individual post-endprg alarm")
    args = parser.parse_args()
    root = args.out.resolve()
    if args.classify:
        result = classify(root)
        check(result["false_alarm"], "expected an observed post-endprg alarm")
        print(json.dumps(result, indent=2))
        return
    if not args.audit:
        if not args.prefix or not args.r4_build:
            parser.error("--prefix and --r4-build are needed to execute")
        root.mkdir()
        (root / "exit-code").write_text("1\n")
        for interval in INTERVALS:
            cmd = [sys.executable, "-B", ROOT / "run.py", "--case", "direct33", "--watchdog",
                   str(interval), "--seed", str(args.seed), "--backend", "gvm", "--comparator", "fixed",
                   "--timeout", "120", "--prefix", args.prefix.resolve(), "--overlay",
                   args.r4_build.resolve() / "overlay", "--out", root / str(interval)]
            with (root / f"{interval}.log").open("w") as log:
                print(json.dumps(list(map(str, cmd))), file=log, flush=True)
                process = subprocess.run(cmd, stdout=log, stderr=log)
            (root / f"{interval}.exit").write_text(f"{process.returncode}\n")
            check(process.returncode == int(classify(root / str(interval))["false_alarm"]),
                  "runner status and evidence disagree")
    evidence = audit(root)
    text = json.dumps(evidence, indent=2) + "\n"
    if args.audit:
        check((root / "summary.json").read_text() == text, "watchdog summary changed")
    else:
        (root / "summary.json").write_text(text)
        (root / "exit-code").write_text("0\n")
    print(text, end="")


if __name__ == "__main__":
    main()
