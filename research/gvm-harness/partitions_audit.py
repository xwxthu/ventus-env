"""Score split-based selection and prove upper bounds on visible data discrimination."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from active import conflict, SOLVE, witness, write
from active_score import arm_scores
from alu import run
from campaign import read
from deepseek import save
from harness import sha
from partitions import SETS, batch


def audit(root, active, check, decisions, out, jobs, verify):
    batch(root, decisions, jobs, True)
    if not verify:
        out.mkdir()
    data = read(decisions / "refined.json")["runs"]
    info = read(check / "summary.json")["items"]
    lock = read(check / "plan.json")
    files = dict(read(active / "freeze.json")["files"])
    assert lock["selected"] == sha((active / "freeze.json").read_bytes())
    source = (check / "ref/dut.sv").read_text()
    assert sha(source.encode()) == lock["gold"]
    keys = set()
    lookup = {}
    for case, row in data.items():
        ids = row["indices"]
        path = active / (case + ".json")
        assert sha(path.read_bytes()) == files[case]
        lookup[case] = read(path)["candidates"]
        for k in row["10"]["all"]:
            keys.add(lookup[case][str(ids[k])])

    def proof(digest):
        code = (check / digest / "dut.sv").read_text()
        assert sha(code.encode()) == digest
        answers = {}
        for codes in SETS:
            d = out / digest / str(len(codes))
            if not verify:
                d.mkdir(parents=True)
            write(d, "query.sv", conflict([source, code], codes), verify)
            write(d, "solve.ys", SOLVE, verify)
            if not verify:
                run(d, ["yosys", "-s", "solve.ys"], "solve.log")
            point = witness((d / "solve.log").read_text(), codes)
            answers[str(len(codes))] = point
        return digest, answers

    with ThreadPoolExecutor(jobs) as workers:
        mismatches = dict(workers.map(proof, sorted(keys)))
    stats = {}
    for codes in SETS:
        size = str(len(codes))
        totals = {}
        for case, row in data.items():
            ids = row["indices"]
            good = set(info[case]["good"])
            domain = row[size]
            for method in ("fixed", "final", "all", "limit"):
                if method == "limit":
                    kept = [ids[i] for i in row["10"]["all"]
                            if mismatches[lookup[case][str(ids[i])]][size] is None]
                    assert set(kept) <= {ids[i] for i in domain["all"]}
                else:
                    kept = [ids[i] for i in domain[method]]
                score = arm_scores(kept, good)
                summary = totals.setdefault(method, dict(counts=Counter(), unresolved=[]))
                summary["counts"].update(score)
                if method == "final":
                    summary["counts"].update(used=len(domain["steps"]))
                if not score["unambiguous"]:
                    summary["unresolved"].append(case)
        stats[size] = totals
        print(size, {k:dict(v["counts"]) for k,v in totals.items()})
        print("unresolved after refinement", totals["final"]["unresolved"])
    result = dict(proofs=len(keys) * len(SETS), disagreements=mismatches, stats=stats,
                  inputs=sha((decisions / "refined.json").read_bytes()))
    if not verify:
        save(out / "summary.json", result)
    assert read(out / "summary.json") == result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "active", "check", "decisions", "out"):
        p.add_argument(name, type=lambda arg: Path(arg).resolve())
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    audit(a.sample, a.active, a.check, a.decisions, a.out, a.jobs, a.verify)
