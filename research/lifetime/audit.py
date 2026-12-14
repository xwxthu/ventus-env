#!/usr/bin/env python3
"""Verify one complete four-backend intervention against the recorded R9 workload.

Rehash all logs, the input libraries, checked-in RTL and the exact intervention.
The strict flag tests semantic outcomes independently of host exit codes.
"""
import argparse
import collections
import concurrent.futures
import csv
import hashlib
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile

if not __debug__:
    raise RuntimeError("Run with Python assertions enabled.")
tools = Path(__file__).resolve().parent
root = tools.parents[1]
exp = root.parents[1] / "experiments"
scripts = root / "research/scripts"
sys.path.insert(0, str(scripts))
import audit_matrix
from loads.endprg import CYCLES
DEFAULT_BASELINE = exp / "analysis/core-r9-20261214/R9.json"
SOURCES = {
    "r10": ("65b876e32dc7267c37a4e325203390ea76fcc37d", scripts / "loads/endprg.patch"),
    "r11": ("0490a8e03d9546f9990d0580a72cff2555220b55", tools / "srad/r11.patch"),
    "r12": ("0490a8e03d9546f9990d0580a72cff2555220b55", tools / "srad/r12.patch"),
}
groups = ("nocache-rtl", "nocache-gvm", "withcache-rtl", "withcache-gvm")
RTL = ("ventus/src/pipeline/scoreboard.scala", "ventus/src/L2cache/Scheduler.scala")


def check_source(build):
    rev, patch = SOURCES[revision]
    assert (build / "source.rev").read_text().strip() == rev
    assert (build / "spike.rev").read_text().startswith("d264ace")
    assert (build / "1.patch").read_bytes() == patch.read_bytes()
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        for src in RTL:
            original = subprocess.check_output(["git", "-C", root / "gpgpu", "show", f"{rev}:{src}"])
            file = tmp / src
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(original)
        subprocess.run(["git", "apply", "--no-index", patch], cwd=tmp, check=True)
        for src in RTL:
            assert (tmp / src).read_bytes() == (build / "gpgpu" / src).read_bytes(), (build, src)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_group(group, mode):
    base = here / group
    source = json.loads((base / "inputs.json").read_text())
    plan = json.loads((base / "plan.json").read_text())
    records = json.loads((base / "records.json").read_text())
    assert plan["logs"] == [x["log"] for x in records] == [x["log"] for x in old["rows"] if x["mode"] == mode]
    assert len(records) == len(set(plan["logs"])) == 21
    assert source["variant"] == group and plan["seed"] == 10086 and plan["coverage"]
    assert plan["settings"] == {f"VENTUS_GVM_{key}": "1" for key in ("STORE", "DRAIN", "DISASM_CACHE")}
    assert (base / "finished").is_file()
    for path, expected in source["hashes"].items():
        assert digest(Path(path)) == expected, path
    build = Path(source["build"])
    check_source(build)
    rec = build / "recovery" if (build / "recovery").is_dir() else build
    assert (rec / "exit-code").read_text().strip() == "0"
    subprocess.run(["sha256sum", "--quiet", "-c", rec / "libraries.sha256"], cwd=build, check=True)
    for key, name in (("reference", "reference"), ("prefix", "libraries")):
        subprocess.run(["sha256sum", "--quiet", "-c", base / (name + ".sha256")],
                       cwd=Path(plan[key]) / "lib", check=True)
    assert (base / "exit-code").read_text() == (here / (group + ".exit")).read_text()
    return [(base, row, plan["coverage"]) for row in records]


def cycles(path):
    with path.open("rb") as log:
        log.seek(max(0, path.stat().st_size - (4 << 20)))
        values = CYCLES.findall(log.read())
    if not values:
        with path.open("rb") as log:
            values = [m[1] for line in log if (m := CYCLES.search(line))]
    return int(values[-1]) if values else None


def check_pair(job):
    (base, record, covered), previous = job
    assert record["log"] == previous["log"]
    current = audit_matrix.check_row((base, record, covered))
    path = base / "logs" / current["log"]
    with path.open("rb") as fp:
        header = fp.read(65536)
    assert b"[INFO] Verilator seed: 10086" in header, path
    new_cycles = cycles(path)
    old_cycles = cycles(Path(old["archive"]) / "logs" / previous["log"])
    fields = ("issued", "tracked", "pics", "compared", "skipped", "vreg_compared_lanes", "store_compared",
              "mstatus_checks", "loads_compared", "coordinate_csrs")
    current["changed_work"] = {k: [previous.get(k), current.get(k)] for k in fields
                               if previous.get(k) != current.get(k)}
    current.update(original_cycles=old_cycles, gated_cycles=new_cycles)
    if old_cycles and new_cycles:
        current["delta_percent"] = 100 * (new_cycles / old_cycles - 1)
    return current


def report(jobs):
    pairs = [x for group, mode in zip(groups, audit_matrix.MODES) for x in check_group(group, mode)]
    assert len(pairs) == len(old["rows"]) == 84
    with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as pool:
        rows = list(pool.map(check_pair, zip(pairs, old["rows"])))
    gvm = [r for r in rows if "event" in r]
    counts = collections.Counter(r["event"] for r in gvm)
    alarms = collections.Counter()
    for r in rows:
        alarms.update(r["alarms"])
    totals = {k: sum(r[k] for r in gvm) for k in audit_matrix.SUMS if all(k in r for r in gvm)}
    issues = {r["log"]: r["missing"] for r in gvm if r["missing"]}
    changed = {r["log"]: r["changed_work"] for r in rows if r["changed_work"]}
    host = sum(r["host_ok"] for r in rows)
    stats = {}
    for mode in audit_matrix.MODES:
        x = [r["delta_percent"] for r in rows if r["mode"] == mode and "delta_percent" in r]
        stats[mode] = dict(n=len(x), minimum=min(x), median=statistics.median(x), maximum=max(x)) if x else None
    return dict(revision=revision, host_ok=host, n=len(rows), gvm=len(gvm), exports=counts, alarms=alarms, totals=totals, issues=issues,
                changed_work=changed, coverage_stable=not changed, cycles_percent=stats, rows=rows,
                strict=host == len(rows) == 2 * len(gvm) and not issues and not alarms and
                not any(totals[k] for k in ("overlap_reuses", "late_vreg_received", "late_vreg_expected")))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("revision", choices=tuple(SOURCES))
    p.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    p.add_argument("--jobs", type=int, default=6)
    p.add_argument("--strict", action="store_true")
    p.add_argument("--csv", type=Path)
    args = p.parse_args()
    here = args.archive.resolve()
    revision = args.revision
    old = json.loads(args.baseline.read_text())
    summary = report(args.jobs)
    if args.csv:
        with args.csv.open("x", newline="") as f:
            fields = ["log", "host_ok", "issued", "tracked", "pics", "compared", "failed", "pending", "vreg_compared_lanes",
                      "overlap_reuses", "late_vreg_received", "original_cycles", "gated_cycles", "delta_percent", "sha256"]
            w = csv.DictWriter(f, fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(summary["rows"])
    print(json.dumps(summary, indent=2))
    sys.exit(int(args.strict and not summary["strict"]))
