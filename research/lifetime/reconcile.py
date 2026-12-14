#!/usr/bin/env python3
"""Reconcile archived interventions, full generated designs and per-job counts.

Run audit.py for each revision before calling this script. Reconciliation
rechecks coverage file identities and operation counts, ignores wall time,
and reports any denominator changes independently of instruction errors.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import statistics
import subprocess

from compare_hdl import compare

if not __debug__:
    raise RuntimeError("Run without -O")

REV = ("r10", "r11", "r12")
TOOLS = Path(__file__).resolve().parent
GPGPU = TOOLS.parents[1] / "gpgpu"
COMMIT = {"r10": "0490a8e03d9546f9990d0580a72cff2555220b55",
          "r12": "967d79596fc9b3168b39b7ca0bf1efd6ff514be3"}
HEAD = "030c0bab3a68b2be353cd0318f1667f0315a9ce8"
GROUP = {"rtlsim-no-cache": "nocache-rtl", "rtlsim-no-cache-gvm": "nocache-gvm",
         "rtlsim-with-cache": "withcache-rtl", "rtlsim-with-cache-gvm": "withcache-gvm"}


def read(p):
    return json.loads(p.read_bytes())


def source_check(roots):
    def git(*args):
        return subprocess.check_output(["git", "-C", GPGPU, *args])

    paths = ("ventus/src/", "sim-verilator/src/", "sim-verilator-nocache/src/")
    delta = git("diff", "--name-only", COMMIT["r10"], HEAD, "--", *paths).decode().splitlines()
    assert delta == ["ventus/src/L2cache/Scheduler.scala"]
    assert not git("diff", "--name-only", COMMIT["r12"], HEAD, "--", *paths)
    files = {name: {} for name in REV}
    for rev, root in roots.items():
        for group in GROUP.values():
            build = Path(read(root / group / "inputs.json")["build"])
            for path in ("ventus/src/pipeline/scoreboard.scala", *delta):
                data = (build / "gpgpu" / path).read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                assert files[rev].setdefault(path, digest) == digest
                if rev in COMMIT:
                    assert git("show", f"{COMMIT[rev]}:{path}") == data
                if rev == "r12":
                    assert git("show", f"{HEAD}:{path}") == data
    return dict(commits=COMMIT, fixtures=HEAD, hashes=files, changed=delta)


def compare_job(roots, rows):
    assert len(set(row["log"] for row in rows)) == 1
    key = rows[0]["log"]
    mode = GROUP[rows[0]["mode"]]
    record = dict(mode=mode, case=rows[0]["case"], reference_cycles=rows[0]["original_cycles"])
    differing = {}
    for rev, row in zip(REV, rows):
        assert row["original_cycles"] == record["reference_cycles"] > 0
        record[rev + "_cycles"] = row["gated_cycles"]
        record[rev + "_host"] = row["host_ok"]
        if mode.endswith("-gvm"):
            group = roots[rev] / mode
            file = (group / "logs" / key).with_suffix(".jsonl")
            metadata, = [x for x in read(group / "records.json") if x["log"] == key]
            assert hashlib.sha256(file.read_bytes()).hexdigest() == metadata["coverage_sha256"]
            coverage = read(file)
            t = coverage["totals"]
            assert coverage["store_enabled"] and coverage["drain_enabled"] and coverage["disasm_cache"]
            assert coverage["store_selected"] == coverage["store_compared"]
            assert coverage["dispatch_events"] == row["issued"]
            assert t["compared"] == row["compared"] and t["tracked"] == row["tracked"]
            for k in ("issued", "tracked", "pics", "compared", "skipped", "failed", "store_compared",
                      "vreg_active_lanes", "vreg_compared_lanes", "vreg_failed_lanes", "late_vreg_received"):
                record[f"{rev}_{k}"] = row[k] if k in row else coverage[k]
            for op, counts in coverage["by_opcode"].items():
                for field in ("tracked", "pics", "compared", "skipped"):
                    differing.setdefault(f"{op}.{field}", [0, 0, 0])[REV.index(rev)] = counts[field]
    for old, new in (("r10", "r11"), ("r10", "r12"), ("r11", "r12")):
        record[f"pct_{new}_vs_{old}"] = 100 * (record[f"{new}_cycles"] / record[f"{old}_cycles"] - 1)
    return record, {k: v for k, v in differing.items() if len(set(v)) > 1}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("--csv", type=Path)
    a = p.parse_args()
    r = a.archive.resolve()
    roots = {"r10": r, "r11": r / "r11", "r12": r / "r12"}
    versions = source_check(roots)
    hdl = read(r / "hdl.json")
    for group in GROUP.values():
        assert hdl[group] == compare(group, roots), group
        expected = {"withcache-rtl": {"dut.v", "dut.v::Scheduler"},
                    "withcache-gvm": {"verilog-out/Scheduler.sv"}}.get(group, set())
        assert set(hdl[group]["changed"]) == expected
    summaries = [read(root / "summary.json") for root in roots.values()]
    rows, ops = [], {}
    for batch in zip(*(s["rows"] for s in summaries), strict=True):
        entry, changed = compare_job(roots, batch)
        if changed:
            ops[batch[0]["log"]] = changed
        rows.append(entry)
    assert len(rows) == 84 == len({(r["mode"], r["case"]) for r in rows})
    assert all(sum(x["mode"] == g for x in rows) == 21 for g in GROUP.values())
    if a.csv:
        with a.csv.open("x", newline="") as fp:
            writer = csv.DictWriter(fp, list(dict.fromkeys(k for row in rows for k in row)))
            writer.writeheader()
            writer.writerows(rows)
    cycles = {}
    for mode in GROUP.values():
        group = [row for row in rows if row["mode"] == mode]
        stats = {}
        for name in [key for key in group[0] if key.startswith("pct_")]:
            x = [row[name] for row in group]
            stats[name] = dict(minimum=min(x), median=statistics.median(x), maximum=max(x),
                               changed=sum(t != 0 for t in x), minimum_case=group[x.index(min(x))]["case"],
                               maximum_case=group[x.index(max(x))]["case"])
        cycles[mode] = stats
    status = {key: {k: s[k] for k in ("n", "host_ok", "strict", "alarms", "totals", "changed_work")}
              for key, s in zip(REV, summaries)}
    print(json.dumps(dict(versions=versions, status=status, opcode_variations=ops,
                          cycle_percent=cycles), indent=2))


if __name__ == "__main__":
    main()
