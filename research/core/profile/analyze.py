"""Recompute within-block ratios and distribution-free median intervals."""
import argparse
import json
import math
from pathlib import Path
from statistics import median


METRICS = ("cpu_s","wall_s","peak_kib","launch_cpu_s","launch_wall_s")
PAIRS = (("base","rtl"), ("off","base"), ("on","off"), ("on","rtl"))


def estimate(sample):
    ordered = sorted(sample)
    n = len(ordered)
    level, bounds = None, None
    for i in range(n//2):
        confidence = 1 - 2 * sum(math.comb(n,k) for k in range(i+1)) / 2**n
        if confidence < 0.95:
            break
        level, bounds = confidence, [ordered[i], ordered[n-i-1]]
    return dict(median=median(sample), confidence=level, interval=bounds, values=sample)


def summarize(out):
    plan = json.loads((out/"plan.json").read_text())
    rows = [json.loads(line) for line in (out/"records.jsonl").read_text().splitlines()]
    expected = [(i,j,arm) for i,order in enumerate(plan["order"]) for j,arm in enumerate(order)]
    observed = [(x["block"],x["position"],x["arm"]) for x in rows]
    issues = [x["folder"] for x in rows if not x["ok"]]
    if observed != expected or not (out/"finished.json").exists():
        issues.append("incomplete or reordered block")
    if any(x["warmup"] != (x["block"] < plan["warmup_blocks"]) for x in rows):
        issues.append("warmup flag")
    if len({x["active_cycles"] for x in rows if x["ok"]}) != 1:
        issues.append("inconsistent hardware cycles")
    if len({x["retire_sha256"] for x in rows if x["ok"] and x["arm"] != "rtl"}) != 1:
        issues.append("inconsistent GVM retirements")
    if issues:
        return dict(valid=False, issues=issues)
    blocks = []
    for i in range(plan["warmup_blocks"], len(plan["order"])):
        blocks.append({x["arm"]: x for x in rows if x["block"] == i})
    measurements = {arm: {metric: estimate([b[arm][metric] for b in blocks]) for metric in METRICS}
                    for arm in sorted(blocks[0])}
    ratios = {f"{a}/{b}": {metric: estimate([block[a][metric]/block[b][metric] for block in blocks])
                           for metric in METRICS} for a,b in PAIRS}
    return dict(valid=True, warmups=plan["warmup_blocks"]*4, pairs=len(blocks),
                issued=rows[0]["issued"], active_cycles=rows[0]["active_cycles"],
                coverage=blocks[0]["on"]["metrics"], measurements=measurements, ratios=ratios)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    print(json.dumps(summarize(parser.parse_args().out), indent=2))
