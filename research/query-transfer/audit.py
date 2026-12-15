"""Read-only consistency checks and deterministic replay without any HDL tools."""
from pathlib import Path
import re

from contracts import MAPS, answer, guards, random_vectors
from design import apply, check, schedule, seed
from followup import new_cases
from hardware import digest, edits, fingerprint, patch, read
from judge import groups
from query import evaluate, grid_for
from review import centers, choose


def sat_record(x, output):
    if x is None:
        assert "SAT solving finished - no model found." in output
    else:
        assert "SAT solving finished - model found:" in output
        found = re.search(r"^\s*\\x\s+\S+\s+\S+\s+([01]+)\s*$", output, re.M)
        assert int(found[1], 2) == x


def proofs(out):
    return {r["hash"]: r for f in sorted((out/"proofs").glob("*-*.json.gz")) for r in read(f)["rows"]}


def verify_proofs(out):
    designs, queries = groups(out)
    for k in MAPS:
        base = read(out/"proofs"/(k+".json.gz"))
        vector = random_vectors(k, seed(k)+500, 1024)
        assert base["test"] == vector and base["points"] == sorted(queries[k].union(vector))
        assert base["values"] == [[answer(k, x)] for x in base["points"]]
        expected = [answer(k, x) for x in vector]
        seen = set()
        for f in sorted((out/"proofs").glob(k+"-*.json.gz")):
            rec = read(f)
            assert len(rec["sim"]) == 1024
            for j, row in enumerate(rec["rows"]):
                assert rec["ids"][j] == row["hash"] and row["hash"] not in seen
                seen.add(row["hash"])
                diff = sum(v[j] != gold for v, gold in zip(rec["sim"], expected))
                assert row["misses"] == diff
                sat_record(row["witness"], row["proof"])
                assert (row["witness"] is None) == row["full"]
                z3 = ["unsat" if row[key] else "sat" for key in ("full", "main")]
                if row["full"]:
                    assert not diff and row["main"] and row["replay"] is None
                else:
                    z3.append("sat")
                    a, b = row["replay"]
                    assert a == answer(k, row["witness"]) and a != b
                assert z3 == row["response"].splitlines()
        assert seen == set(designs[k])


def verify_queries(out):
    verdicts = proofs(out)
    total = 0
    for k, gold, atlas, case in schedule(out, "screen"):
        name = case["task"]+".json.gz"
        initial = read(out/"screen"/name)
        assert all(initial[field] == v for field, v in case.items())
        source = apply(gold, atlas, case["faults"])
        assert fingerprint(source) == initial["dut"] and initial["observed"] != case["y"]
        assert list(edits(k, source)) == initial["edits"]
        assert [fingerprint(patch(source, edit)) for edit in initial["edits"]] == initial["digests"]
        assert case["y"] == answer(k, case["x"])
        assert initial["keep"] == [i for i, y in enumerate(initial["answers"]) if y == case["y"]]
        trace = read(out/"query"/name)
        assert trace["task"] == case["task"] and trace["grid"] == grid_for(k)
        predictions = dict(zip(trace["points"],trace["responses"], strict=True))
        assert all(len(row) == len(initial["keep"]) for row in predictions.values())
        refs = {}
        for ref, sat in enumerate(trace["sat"]):
            sat_record(sat["x"], sat["transcript"])
            refs[(tuple(sat["ids"]),sat["ports"])] = (sat["x"], ref)
        trial, random = evaluate(k, len(initial["keep"]), case["x"], trace["grid"], predictions,
                                 lambda ids, ports: refs[(tuple(ids),ports)])
        assert trial == trace["methods"] and random == trace["uniform"]
        good = {i for i,j in enumerate(initial["keep"]) if verdicts[initial["digests"][j]]["full"]}
        if len(case["faults"]) == 1:
            assert good
        for label in ("sat","split","adaptive"):
            if good:
                assert good == set(trial[label]["keep"])
        assert good.issubset(trial["split"]["guarded"])
        total += 1
    return total


def verify_review(root):
    out = root/"extra"
    checked = 0
    extra = {k:set() for k in MAPS}
    for task, k, center, known in centers(root):
        rec = read(out/"review"/(task+".json.gz"))
        assert rec["task"] == task
        if center is None:
            assert rec["center"] is None
            continue
        assert rec["center"] == fingerprint(center) and list(known) == rec["history"]
        assert rec["edits"] == list(edits(k, center))
        assert list(known.values()) == [z[0] for z in rec["initial"]]
        assert rec["keep"] == [j for j in range(len(rec["edits"]))
                              if all(v[j+1] == v[0] for v in rec["initial"])]
        edits_kept = [rec["edits"][i] for i in rec["keep"]]
        rows = dict(zip(rec["points"], rec["responses"], strict=True))
        refs = {}
        for ref, r in enumerate(rec["sat"]):
            sat_record(r["x"], r["transcript"])
            refs[tuple(r["ids"])] = (r["x"], ref)
            if r["x"] is not None:
                extra[k].add(r["x"])
        pool = grid_for(k)["pool"]
        for mode in ("count","site"):
            result = choose(mode, list(known), edits_kept, pool, guards(k), rows, len(edits_kept),
                            lambda ids: refs[tuple(ids)], lambda x: answer(k, x))
            assert result == rec["trials"][mode]
            if task[1] == "1":
                assert result["accepted"]
        checked += 1
    return checked, extra


def audit(root):
    out = root/"extra"
    for folder in (root, out):
        for step in ("design", "selection", "judgment"):
            check(folder, step)
        verify_proofs(folder)
        print(folder.name, "queries", verify_queries(folder), "unique", len(proofs(folder)), flush=True)
    assert read(out/"parent.json")["judgment"] == digest(root/"judgment.json")
    check(out, "challenge")
    for k in MAPS:
        f = Path("calibration")/(k+".json.gz")
        data = read(root/f)
        data["tasks"] = new_cases(k, data)
        assert data == read(out/f)
    checked, extra = verify_review(root)
    print("nonempty consensuses reviewed", checked, "SAT witness points", {k:len(v) for k,v in extra.items()})


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    arg = cli.parse_args()
    audit(arg.root)
