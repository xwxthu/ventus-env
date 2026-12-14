#!/usr/bin/env python3
"""Independently check an opencl.py archive, preserving the original strict status.

Explicit simulator finish and the process-exit fallback remain separate. The latter
can support instruction-count diagnostics when cumulative issue, host output,
return code, closing warp counts and per-opcode conservation can be corroborated.
"""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import re

ISSUED = re.compile(rb"\[TESTCASE TOTAL\] \[INST\+CYCLE\] total issued\s*:\s*(\d+)")


def verify(condition, key):
    if not condition:
        raise ValueError(key)


def read(file):
    return json.loads(file.read_text())


def check_row(root, r):
    path = root/"logs"/f"{r['backend']}-{r['drain']}"/(r["case"]+".log")
    summary = read(path.with_suffix(".jsonl"))
    t = summary["totals"]
    digest = hashlib.sha256()
    issued, errors, warns = 0, 0, 0
    host, rc = False, False
    with path.open("rb") as log:
        for line in log:
            digest.update(line)
            if b"TESTCASE TOTAL" in line and (match := ISSUED.search(line)):
                issued = int(match[1])
            if b"GVM " in line:
                errors += int(b"GVM ERROR" in line or b"GVM INTERNAL error" in line)
                warns += int(b"GVM WARN[" in line)
            if line == b"result: ok\n":
                host = True
            if line == b"return_code: 0\n":
                rc = True
    verify(digest.hexdigest() == r["sha256"] and t == r["summary"], path)
    verify(issued == summary["dispatch_events"] > 0, path)
    verify(issued == t["tracked"] + summary["endprg"], path)
    verify(host and rc and r["runner_rc"] == 0 and r["result"] == "ok", path)
    verify(summary["backend"] == r["backend"] and summary["drain_enabled"] == bool(r["drain"]), path)
    verify(summary["event"] in ("finish","process_exit"), path)
    verify(summary["store_enabled"] and not any(summary[k] for k in
           ("store_failed","store_pending","store_protocol_errors","pc_mismatches","drain_pending")), path)
    verify(summary["store_selected"] == summary["store_compared"], path)
    for key, value in t.items():
        verify(value == sum(x[key] for x in summary["by_opcode"].values()), (path,key))
    verify(t["tracked"] == t["retired"] + t["unretired"] == t["pics"] + t["skipped"], path)
    verify(t["pics"] == t["compared"] + t["pending"] + t["unknown"], path)
    verify(t["compared"] == t["failed"] + t["passed"], path)
    if r["drain"]:
        verify(summary["drain_started"] == summary["drain_completed"] == summary["endprg"] > 0, path)
        verify(not t["pending"] and not t["unretired"], path)
    return dict(case=r["case"], backend=r["backend"], drain=r["drain"], export=summary["event"],
                issued=issued, end=summary["endprg"], closed=summary["drain_completed"],
                tracked=t["tracked"], selected=t["pics"], compared=t["compared"], failed=t["failed"],
                pending=t["pending"], unknown=t["unknown"], warnings=warns, errors=errors,
                coordinate_csrs=summary.get("coordinate_csrs"), padding=summary.get("coordinate_padding"),
                eligible_for_count_diagnosis=not errors and not t["failed"],
                explicit_finish=summary["event"] == "finish")


def audit(root):
    source = read(root/"plan.json")
    data = read(root/"results.json")
    pairs = [(case,backend,d) for case in source["cases"]
             for backend in ("gvm-no-cache","gvm-with-cache") for d in (0,1)]
    verify(pairs == [(r["case"],r["backend"],r["drain"]) for r in data], "incomplete matrix")
    rows = [check_row(root, r) for r in data]
    for a,b in zip(rows[::2],rows[1::2]):
        for key in ("case","backend","tracked","issued","selected","end","export"):
            verify(a[key] == b[key], (a["case"],key))
    return dict(source=str(root), exports=dict(collections.Counter(r["export"] for r in rows)),
                strict_runner_status=int(root.with_suffix(".exit").read_text()),
                eligible=sum(r["eligible_for_count_diagnosis"] for r in rows), rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    report = audit(args.directory.resolve())
    print(json.dumps(report, indent=2))
    raise SystemExit(int(report["eligible"] != len(report["rows"])))
