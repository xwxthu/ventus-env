"""Audit a frozen confirmation sample and verify every surviving implementation."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median

from active import candidates
from active_score import arm_scores, proof_status
from alu import hidden, sim
from campaign import read
from confirm import apply
from deepseek import save
from harness import sha
from judge import check_module


def metrics(record, reference, equivalent):
    sources = record["sources"]
    good = {i for i, key in enumerate(sources) if key in equivalent}
    initial = list(range(len(sources)))
    summary = {"visible": arm_scores(initial, good)}
    for size in ("10", "18"):
        group = record[size]
        summary[f"fixed{size}"] = arm_scores(group["fixed"], good)
        # An inverse edit supplies a correct implementation. All complete
        # procedures must end on its observable equivalence class.
        if good:
            assert group["split"]["live"] == group["solve"]["live"]
        for mode in ("solve", "split"):
            steps = group[mode]["steps"]
            assert len(steps) <= max(0, len(sources) - 1)
            assert all(good <= set(step["live"]) for step in steps)
            for b in (1, 2, 4, "end"):
                n = len(steps) if b == "end" else min(b, len(steps))
                keep = steps[n - 1]["live"] if n else initial
                summary[f"{mode}{size}-{b}"] = dict(**arm_scores(keep, good), used=n,
                                                      sat_inputs=sum(m["method"] == "solve" for m in steps[:n]))
    return dict(equivalent=sorted(good), inverse=reference in sources, results=summary)


def aggregate(details):
    totals = {}
    lengths = {}
    for key in next(iter(details.values()))["results"]:
        rows = [v["results"][key] for v in details.values()]
        totals[key] = dict(sum((Counter(r) for r in rows), Counter()))
        if "used" in rows[0]:
            lengths[key] = dict(median=median(r["used"] for r in rows),
                                maximum=max(r["used"] for r in rows))
    paired = {}
    for size in ("10", "18"):
        wins = {"both": [], "split": [], "solve": [], "neither": []}
        for case, v in details.items():
            left, right = [v["results"][f"{mode}{size}-4"]["unambiguous"] for mode in ("split", "solve")]
            wins[("neither", "solve", "split", "both")[2 * left + right]].append(case)
        paired[size] = wins
    return dict(totals=totals, lengths=lengths, paired=paired, items=details)


def score(source, root, active, out, jobs, verify):
    apply(root, active, jobs, True)
    original = (source / "clean/dut.sv").read_text()
    pool, records = {}, {}
    for row in read(root / "screened.json"):
        idx = row[0]
        record = read(active / idx / "decisions.json")
        edits = candidates(root, row)
        assert list(edits) == record["indices"]
        for digest, code in zip(record["sources"], edits.values(), strict=True):
            assert digest == sha(code.encode())
            pool[digest] = code
        records[idx] = record
    plan = dict(freeze=sha((active / "freeze.json").read_bytes()), gold=sha(original.encode()),
                candidates=sorted(pool), scorer=sha(Path(__file__).read_bytes()))
    if not verify:
        out.mkdir()
        save(out / "plan.json", plan)
        expected = sim(out / "ref", original, hidden())
        with ThreadPoolExecutor(jobs) as threads:
            list(threads.map(lambda k: check_module(out / k, pool[k], original, expected), pool))
    assert read(out / "plan.json") == plan
    assert (out / "ref/dut.sv").read_text() == original
    valid = {k for k, code in pool.items() if proof_status(original, out / k, code)}
    details = {case: metrics(record, plan["gold"], valid) for case, record in records.items()}
    summary = aggregate(details)
    summary["population"] = dict(tasks=len(records), unique=len(pool), equivalent=len(valid),
                                 inverse=sum(d["inverse"] for d in details.values()),
                                 correct_edits=sum(len(d["equivalent"]) for d in details.values()))
    if not verify:
        save(out / "summary.json", summary)
    assert read(out / "summary.json") == summary
    print(summary["population"])
    for k, v in summary["totals"].items():
        print(k, v)
    print("paired", {k: {m: len(t) for m, t in v.items()} for k, v in summary["paired"].items()})


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "sample", "active", "out"):
        p.add_argument(name, type=lambda x: Path(x).resolve())
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    score(a.source, a.sample, a.active, a.out, a.jobs, a.verify)
