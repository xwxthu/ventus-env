"""Produce a per-task table and aggregate counts from the archived decisions and formal verdicts."""
from pathlib import Path
from statistics import mean
import csv
import json

from audit import proofs
from contracts import MAPS
from hardware import fingerprint, read
from query import METHODS


def survivors(steps, budget, initial):
    n = min(budget, len(steps))
    return steps[n-1]["keep"] if n else initial


def task_rows(root, out):
    table = proofs(out)
    for path in sorted((out/"query").glob("*.json.gz")):
        rec = read(out/"screen"/path.name)
        tr = read(path)
        task = rec["task"]
        point = list(range(len(rec["keep"])))
        hashes = [rec["digests"][i] for i in rec["keep"]]
        good = {j for j, h in enumerate(hashes) if table[h]["full"]}

        def correct(ids):
            return int(bool(ids) and good.issuperset(ids))

        group = "extra" if root != out else "single" if task[1] == "1" else "double"
        row = dict(task=task, module=task[0], group=group, kinds="+".join(rec["kinds"]),
                   generated=len(rec["edits"]), at_start=len(point), correct=len(good),
                   pool_outputs=len(point)*len(tr["grid"]["pool"]), set_hash=fingerprint("".join(sorted(hashes))),
                   no_solution=int(not good), solved0=correct(point), legal_pool=len(tr["grid"]["pool"]))
        for method in METHODS:
            m = tr["methods"][method]
            steps = m["steps"]
            for limit in (1, 2, 4):
                row[f"{method}_solved{limit}"] = correct(survivors(steps,limit,point))
            row[method+"_solved"] = correct(m["keep"])
            row[method+"_calls"] = len(steps)
            row[method+"_bits"] = sum(s["cost"] for s in steps)
            row[method+"_sat"] = len(m["sat"])
            row[method+"_sat_witness"] = sum(s["method"] == "sat" for s in steps)
            row[method+"_nonempty"] = int(bool(m["keep"]))
        m = tr["methods"]["split"]
        row["split4_win"] = int(row["split_solved4"] > row["sat_solved4"])
        row["split4_loss"] = int(row["split_solved4"] < row["sat_solved4"])
        for limit in (1, 2, 4):
            results = [correct(survivors(rep,limit,point)) for rep in tr["uniform"]]
            row[f"uniform{limit}"] = "".join(str(v) for v in results)
        checks = m["checks"]
        row["fixed_calls"] = len(checks)
        for n in (1, 2, 4, 8):
            row[f"fixed_left{n}"] = int(bool(survivors(checks,n,m["keep"])))
        if group != "double":
            r = read(root/"extra"/"review"/path.name)
            row["neighbors"] = len(r.get("edits", []))
            row["compatible"] = len(r.get("keep", []))
            for mode in ("count","site"):
                results = r.get("trials", {}).get(mode, dict(accepted=False, checks=[], sat=[]))
                checks = results["checks"]
                row[mode+"_calls"] = len(checks)
                row[mode+"_sat"] = len(results["sat"])
                for n in (1,2,4,8):
                    row[f"{mode}_left{n}"] = int(bool(m["keep"]) and
                                                (results["accepted"] or len(checks) > n))
        yield row


def totals(rows):
    out = {"n":len(rows), "distinct_sets":len(set(r["set_hash"] for r in rows))}
    for field, value in rows[0].items():
        if isinstance(value, int):
            out[field] = sum(row[field] for row in rows)
        if field.startswith("uniform"):
            samples = [sum(map(int,z)) for z in zip(*(row[field] for row in rows))]
            out[field] = dict(mean=mean(samples), low=min(samples), high=max(samples), draws=samples)
    for method in METHODS:
        out[method+"_max"] = max(row[method+"_calls"] for row in rows)
    return out


def export(root, analysis):
    rows = list(task_rows(root, root)) + list(task_rows(root, root/"extra"))
    analysis.mkdir(exist_ok=True, parents=True)
    with (analysis/"tasks.tsv").open("w", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=rows[0], delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    summary = {}
    for group in ("single","double","extra"):
        sub = [r for r in rows if r["group"] == group]
        summary[group] = {"all":totals(sub), "modules":{}}
        for k in MAPS:
            summary[group]["modules"][k] = totals([r for r in sub if r["module"] == k])
        if group == "single":
            summary[group]["kinds"] = {kind:totals([r for r in sub if r["kinds"] == kind])
                                        for kind in ("op", "const", "index", "id")}
    for name, out in (("first",root), ("followup",root/"extra")):
        table = list(proofs(out).values())
        records = [read(out/(k+".json")) for k in ("design","selection","judgment")]
        if out != root:
            records.append(read(out/"challenge.json"))
        summary[name] = dict(unique=len(table), full=sum(r["full"] for r in table),
                             main=sum(r["main"] for r in table), clean1024=sum(not r["misses"] for r in table),
                             elapsed={r["stage"]:r["elapsed"] for r in records})
    summary["calibration"] = {}
    for k in MAPS:
        data = read(root/"calibration"/(k+".json.gz"))
        summary["calibration"][k] = dict(vectors=len(data["stimuli"]), total=len(data["edits"]),
                                         activated=sum(n>0 for n in data["failures"]))
    (analysis/"summary.json").write_text(json.dumps(summary, indent=2)+"\n")


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("analysis", type=Path)
    arg = cli.parse_args()
    export(arg.root, arg.analysis)
