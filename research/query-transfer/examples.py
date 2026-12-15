"""Recover the paper's worked examples from saved candidate rows and solver witnesses."""
from collections import Counter
from pathlib import Path
import json

from audit import proofs
from contracts import MAPS
from hardware import read


def example(root, task):
    folder = root if task[1] == "1" else root/"extra"
    k = task[0]
    m = MAPS[k]
    name = task+".json.gz"
    data = read(folder/"calibration"/(k+".json.gz"))
    rec = read(folder/"screen"/name)
    trace = read(folder/"query"/name)
    values = dict(zip(trace["points"], trace["responses"]))
    retained = rec["keep"]

    def operands(point):
        return [f"{x:0{(width+3)//4}x}" for x, (_,width) in zip(m.unpack(point), m.inputs)]

    result = dict(task=task, edits=[data["edits"][j] for j in rec["faults"]], start=operands(rec["x"]),
                  dut=rec["observed"], correct=rec["y"], after_first=len(retained))
    if len(retained) <= 8:
        result["edits_passing"] = [rec["edits"][j] for j in retained]
    for label in ("sat","split","adaptive"):
        ids = list(range(len(retained)))
        details = []
        for event in trace["methods"][label]["steps"]:
            x = event["x"]
            votes = Counter(values[x][i] & m.mask(event["ports"]) for i in ids)
            ids = event["keep"]
            details.append(dict(x=operands(x), votes=votes, ports=event["ports"], answer=event["result"],
                                remaining=len(ids)))
        result[label] = details
    method = trace["methods"]["split"]
    result["fixed"] = [dict(x=operands(s["x"]), expected=s["result"], remaining=len(s["keep"]))
                       for s in method["checks"]]
    if method["keep"]:
        idx = retained[method["keep"][0]]
        key = rec["digests"][idx]
        verdict = proofs(folder)[key]
        point = verdict["witness"]
        result["center"] = dict(change=rec["edits"][idx], sha256=key, equivalent=verdict["full"],
                                witness=None if point is None else operands(point), outputs=verdict["replay"])
        if folder == root and task[1] == "2":
            return result
        reviewed = read(root/"extra"/"review"/name)
        result["neighbors"] = len(reviewed["keep"])
        for label, r in reviewed["trials"].items():
            result[label] = [dict(x=operands(c["x"]), exposed=len(c["covered"]),
                                  center=c["center"], expected=c["actual"]) for c in r["checks"]]
    return result


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("task", nargs="*", default=["A1-001","F1-022","F2-100","F2-102","F2-106","F2-114","R2-105"])
    arg = cli.parse_args()
    print(json.dumps({task:example(arg.root,task) for task in arg.task}, indent=2))
