#!/usr/bin/env python3
"""Reparse an archived study without running the simulator. Report raw measures separately."""
import argparse
import json
import re
from pathlib import Path

from analyze import estimate, METRICS, summarize
from run import ARMS, facts, make_data, schedule, sha


def require(test, why):
    if not test:
        raise ValueError(why)


def verify(out):
    cfg = json.loads((out/"plan.json").read_text())
    data = list(map(json.loads, (out/"records.jsonl").read_text().splitlines()))
    require(schedule(cfg["seed"], len(cfg["order"])-1) == cfg["order"], "order")
    require(len(data) == 4 * len(cfg["order"]), "incomplete logs")
    inputs, expected = make_data(cfg["rounds"], cfg["seed"])
    require((out/"input.bin").read_bytes() == inputs, "input")
    require((out/"expected.bin").read_bytes() == expected, "oracle")
    for name, digest in cfg["digests"].items():
        require(sha(out/name) == digest, name)
    for row in data:
        wd = out/row["folder"]
        require(json.loads((wd/"record.json").read_text()) == row, wd)
        require(row["rc"] == 0, wd)
        fresh = facts(wd, row["arm"], cfg)
        require(all(v == row[k] for k,v in fresh.items()), wd)
        usage = list(map(int, (wd/"resources.txt").read_text().split()))
        require(usage == [row[k] for k in ("peak_kib","preemptions","voluntary","faults_major","faults_minor")], wd)
        launch = list(map(int, (wd/"launch.txt").read_text().split()))
        require([v/1e6 for v in launch] == [row["launch_wall_s"], row["launch_cpu_s"]], wd)
        require(row["cpu_s"] == row["user_s"] + row["system_s"], wd)
    summary = summarize(out)
    require(json.loads((out/"summary.json").read_text()) == summary, "summary")
    # These are marginal descriptive summaries, even if strict pairing was rejected.
    per_arm = {}
    for key in ARMS:
        rows = [row for row in data if row["arm"] == key and not row["warmup"]]
        per_arm[key] = dict(retired=sorted({row["retired"] for row in rows}),
                            bad=sum(not row["ok"] for row in rows),
                            measurements={k:estimate([r[k] for r in rows]) for k in METRICS})
    return dict(program_sha256=cfg["digests"]["kernel.riscv"], runs=len(data),
                plan_sha256=sha(out/"plan.json"), records_sha256=sha(out/"records.jsonl"),
                issued=sorted({row["issued"] for row in data}),
                active_cycles=sorted({row["active_cycles"] for row in data}),
                workload_rounds=cfg["rounds"], counts_and_marginals=per_arm, paired=summary)


def verify_variants(out, variants, workload):
    cfg = json.loads((workload/"plan.json").read_text())
    comparison = json.loads((out/"comparison.json").read_text())
    require([x["mode"] for x in comparison] == ["stock", "bounds", "init", "both"], out)
    baseline = next(key for key in cfg["library_sha256"] if key.endswith("/libVentusGVM-nocache.so")
                    and key in cfg["libraries"]["base"])
    require(comparison[0]["impl_sha256"] == cfg["library_sha256"][baseline], "stock library mismatch")
    records = [json.loads(line) for line in (workload/"records.jsonl").read_text().splitlines()]
    ref = next(row for row in records if row["arm"] == "on" and row["ok"])
    pattern = r"GVM retire: .*?dispatch_id: (\d+), pc: (0x[0-9a-f]+), insn: (0x[0-9a-f]+)"
    def trace(wd):
        return [list(row) for row in re.findall(pattern, (wd/"sim.log").read_text())]
    full = trace(workload/ref["folder"])
    for x in comparison:
        wd, lib = out/x["mode"], variants/x["mode"]/"lib/libVentusGVM-nocache.so"
        require(sha(lib) == x["impl_sha256"], lib)
        require(json.loads((wd/"record.json").read_text()) == x, wd)
        require(x["prefix_ok"] and x["rc"] == 0 and str(lib.resolve()) in x["libraries"], wd)
        seen = trace(wd)
        require(full == seen + x["missing"], wd)
        require(x["active_cycles"] == ref["active_cycles"], wd)
        cfg["libraries"]["off"] = x["libraries"]
        require(all(x[k] == v for k,v in facts(wd,"off",cfg).items()), wd)
    return {x["mode"]: dict(retired=x["retired"], missing=x["missing"]) for x in comparison}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("workload", type=Path)
    p.add_argument("--variants", type=Path)
    p.add_argument("--diagnosis", type=Path)
    a = p.parse_args()
    report = verify(a.workload)
    if bool(a.variants) != bool(a.diagnosis):
        p.error("Pass --variants and --diagnosis together")
    if a.variants:
        report["variants"] = verify_variants(a.diagnosis, a.variants, a.workload)
    print(json.dumps(report, indent=2))
