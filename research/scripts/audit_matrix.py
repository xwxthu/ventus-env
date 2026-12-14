#!/usr/bin/env python3
"""Reconcile the four-backend single-repetition archives with the hardware counters.

Reporting mode also accepts incomplete *runs* in a completed archive. It never
changes the archive or treats process_exit as explicit simulator finish. Require
--strict to reject all diagnostics, skipped terminal checks or pending results
in a final release matrix. The JSON report records the two kinds of shutdown.
"""
import argparse
import collections
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re

ISSUED = re.compile(rb"\[TESTCASE TOTAL\] \[INST\+CYCLE\] total issued\s*:\s*(\d+)")
ALARM = re.compile(rb"GVM (ERROR\[[^\]]+\]|INTERNAL error|WARN\[[^\]]+\])")
MODES = ("rtlsim-no-cache", "rtlsim-no-cache-gvm", "rtlsim-with-cache", "rtlsim-with-cache-gvm")
SUMS = ("dispatch_events", "endprg", "tracked", "retired", "compared", "rgis", "pics", "passed", "failed",
        "skipped", "skipped_x0", "skipped_other", "pending", "discarded_pending", "unretired",
        "unknown", "store_compared", "coordinate_csrs", "vreg_compared_lanes", "vreg_repaired_lanes",
        "overlap_reuses", "late_vreg_expected", "late_vreg_received", "loads", "loads_compared",
        "mstatus_checks", "mstatus_raw_differences", "barrier_retries", "pc_checks")


def require(check, where):
    if not check:
        raise ValueError(str(where))


def scan(path):
    digest = hashlib.sha256()
    alarms, words = collections.Counter(), collections.Counter()
    issued, retired, overlaps, waits, footer = 0, 0, 0, 0, False
    status, code = None, None
    with path.open("rb", buffering=1 << 20) as stream:
        for line in stream:
            digest.update(line)
            if b"TESTCASE TOTAL" in line and (match := ISSUED.search(line)):
                issued = int(match[1])
            if b"GVM " in line:
                retired += b"GVM retire:" in line
                overlaps += b"GVM late VReg:" in line
                waits += b"REF barrier is still waiting for the workgroup" in line
                if (b"ERROR" in line or b"WARN" in line or b"INTERNAL" in line) and (match := ALARM.search(line)):
                    alarms[match[1].decode()] += 1
                    if match[1] == b"ERROR[XREG_WB_TYPE]":
                        words[line.split(b", pc=")[-1].strip().decode()] += 1
            if line.strip() == b"=== Regression Run Summary ===":
                footer = True
            if footer:
                if line.startswith(b"result: "):
                    status = line.split()[-1].decode()
                if line.startswith(b"return_code: "):
                    code = line.split()[-1].decode()
    return dict(sha256=digest.hexdigest(), issued=issued, retire_log_lines=retired, barrier_waits=waits, alarms=dict(alarms),
                overlap_logs=overlaps, load_wb_alarms=dict(words), result=status, rc=code)


def check_row(args):
    root, record, coverage = args
    path = root / "logs" / record["log"]
    mode = path.parent.name
    logged = scan(path)
    for key in ("sha256", "result", "rc", "alarms"):
        require(logged[key] == record[key], (path, key))
    require(logged["retire_log_lines"] == record["retire_log_lines"], (path, "retire lines"))
    host = logged["result"] == "ok" and logged["rc"] == "0"
    row = dict(log=record["log"], mode=mode, case=path.stem, **logged, host_ok=host, execute_s=record["execute_s"])
    if not mode.endswith("-gvm") or not coverage:
        return row
    raw = path.with_suffix(".jsonl").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == record["coverage_sha256"], (path, "coverage digest"))
    s = json.loads(raw)
    require(s["backend"] == "gvm-" + mode[len("rtlsim-"):-4], (path, "backend"))
    t = s["totals"]
    for key, value in t.items():
        require(value == sum(x[key] for x in s["by_opcode"].values()), (path, key))
    for op, counts in [("totals", t), *s["by_opcode"].items()]:
        require(counts["tracked"] == counts["retired"] + counts["unretired"]
                == counts["pics"] + counts["skipped"], (path, op, "tracked"))
        require(counts["pics"] == counts["compared"] + counts["pending"] + counts["unknown"], (path, op, "selected"))
        require(counts["compared"] == counts["failed"] + counts["passed"], (path, op, "compared"))
        require(counts["skipped"] == counts["skipped_x0"] + counts["skipped_other"] +
                counts["skipped_mstatus"], (path, op, "skipped"))
    require(s["dispatch_events"] == t["tracked"] + s["endprg"] + s["no_warp"] + s["duplicate_dispatch"],
            (path, "dispatch"))
    require(s["store_selected"] == s["store_compared"] + s["store_pending"], (path, "stores"))
    misses = []
    checks = dict(
        host=host,
        alarms=not logged["alarms"],
        export=s["event"] in ("finish", "process_exit"),
        issued=logged["issued"] == s["dispatch_events"] == t["tracked"] + s["endprg"] > 0,
        tracked=t["retired"] == t["tracked"] > 0,
        # A second-phase barrier that stalls again is re-entered on a
        # later cycle. It has one provisional log line per first phase.
        pc=s["pc_checks"] == logged["retire_log_lines"] + s["barrier_retries"]
           and logged["retire_log_lines"] == t["retired"] + logged["barrier_waits"] and not s["pc_mismatches"],
        selected=t["compared"] == t["pics"] == t["passed"] > 0,
        stores=s["store_enabled"] and not any(s[k] for k in ("store_failed", "store_pending", "store_protocol_errors")),
        drain=s.get("drain_enabled") and s["drain_started"] == s["drain_completed"] == s["endprg"] > 0,
        lanes=s.get("vreg_active_lanes") == s.get("vreg_compared_lanes") and not s.get("vreg_failed_lanes"),
        overlap=s.get("late_vreg_expected", 0) == s.get("late_vreg_received", 0)
                == logged["overlap_logs"] >= s.get("overlap_reuses", 0),
    )
    misses.extend(k for k, v in checks.items() if not v)
    loads = s["by_opcode"].get("3", {})
    row.update(event=s["event"], missing=misses, loads=loads.get("tracked", 0), loads_compared=loads.get("compared", 0))
    for key in SUMS:
        if key in t or key in s:
            row[key] = t.get(key, s.get(key))
    return row


def audit(root, jobs):
    plan = json.loads((root / "plan.json").read_text())
    records = json.loads((root / "records.json").read_text())
    require(plan["logs"] == [r["log"] for r in records], "log plan")
    require(len(set(plan["logs"])) == len(records), "duplicate jobs")
    by_mode = {mode: sorted(Path(name).stem for name in plan["logs"] if Path(name).parent.name == mode)
               for mode in MODES}
    require(len(set(map(tuple, by_mode.values()))) == 1 and len(records) == len(by_mode[MODES[0]])*4 > 0, "matrix")
    with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as executor:
        rows = list(executor.map(check_row, [(root, r, plan.get("coverage")) for r in records]))
    counters = collections.Counter()
    for row in rows:
        counters.update(row["alarms"])
    checked = [r for r in rows if "event" in r]
    issues = {r["log"]: r["missing"] for r in checked if r["missing"]}
    host = sum(r["host_ok"] for r in rows)
    exports = collections.Counter(r["event"] for r in checked)
    totals = {key: sum(r[key] for r in checked) for key in SUMS if checked and all(key in r for r in checked)}
    return dict(archive=str(root), host_ok=host, count=len(rows), alarms=dict(counters),
                exports=dict(exports), issues=issues, totals=totals, rows=rows,
                checks_passed=host == len(rows) == 2*len(checked) and not issues and not counters)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--strict", action="store_true")
    args = p.parse_args()
    report = audit(args.archive.resolve(), args.jobs)
    print(json.dumps(report, indent=2))
    raise SystemExit(int(args.strict and not report["checks_passed"]))
