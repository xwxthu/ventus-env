"""Challenge a unanimous candidate against its unobserved one-edit alternatives."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from math import lcm
from pathlib import Path
from time import perf_counter

from contracts import answer, guards
from design import check, checkpoint, schedule, seed
from hardware import digest, edits, fingerprint, patch, read, simulate, solve, store
from query import grid_for


def choose(mode, initial, sites, pool, fixed, rows, count, solver, oracle):
    """The center is column 0. Each other column represents a history-compatible neighbor."""
    per_site = Counter(tuple(change[:2]) for change in sites)
    unit = lcm(*per_site.values())
    weights = [0] + [(unit // per_site[tuple(edit[:2])]) if mode == "site" else 1 for edit in sites]
    ids = list(range(1, count+1))
    history = set(initial)
    checked = []
    sat = []
    exhausted = False
    while len(checked) < 8:
        kind = "cover"
        best = 0
        point = None
        if ids and not exhausted:
            for x in pool:
                row = rows[x]
                score = sum(weights[i] for i in ids if row[i] != row[0])
                if score > best:
                    best, point = score, x
            if point is None:
                kind = "sat"
                point, ref = solver(ids)
                sat.append(ref)
                exhausted = point is None
        if point is None:
            kind = "guard"
            point = next((x for x in fixed if x not in history), None)
            if point is None:
                break
        assert point not in history
        history.add(point)
        row = rows[point]
        v = oracle(point)
        removed = [i for i in ids if row[i] != row[0]]
        assert removed or kind == "guard"
        ids = [i for i in ids if row[i] == row[0]]
        checked.append(dict(x=point, kind=kind, covered=removed, center=row[0], actual=v))
        if row[0] != v:
            return dict(accepted=False, checks=checked, sat=sat)
    return dict(accepted=True, checks=checked, sat=sat)


def inspect(task, k, center, known):
    start = perf_counter()
    changes = list(edits(k, center))
    alternatives = [patch(center, edit) for edit in changes]
    history = list(known)
    outputs = simulate(k, [center]+alternatives, history)
    assert [row[0] for row in outputs] == list(known.values())
    keep = [i for i in range(len(changes)) if all(row[0] == row[i+1] for row in outputs)]
    sources = [center]+[alternatives[i] for i in keep]
    candidates = [changes[i] for i in keep]
    grid = grid_for(k)
    points = list(dict.fromkeys(grid["pool"] + guards(k)))
    rows = dict(zip(points, simulate(k, sources, points)))
    prep = perf_counter()-start
    records, memo = [], {}

    def conflict(ids):
        key = tuple(ids)
        if key not in memo:
            before = perf_counter()
            x, raw = solve(k, [center]+[sources[i] for i in ids], "all")
            if x is not None and x not in rows:
                rows[x] = simulate(k, sources, [x])[0]
            records.append(dict(ids=ids, x=x, transcript=raw, seconds=perf_counter()-before))
            memo[key] = (x, len(records)-1)
        return memo[key]

    trials = {mode: choose(mode, history, candidates, grid["pool"], guards(k), rows, len(keep),
                           conflict, lambda x: answer(k, x)) for mode in ("count","site")}
    return dict(task=task, center=fingerprint(center), history=history, initial=outputs, edits=changes,
                keep=keep, points=list(rows), responses=list(rows.values()), sat=records, trials=trials,
                preparation=prep, elapsed=perf_counter()-start)


def centers(root):
    for out in (root, root/"extra"):
        for task, k, sources, x, y in schedule(out, "review"):
            if out == root and task[1] == "2":
                continue
            trial = read(out/"query"/(task+".json.gz"))["methods"]["split"]
            if not trial["keep"]:
                yield task, k, None, {}
                continue
            center = sources[trial["keep"][0]]
            known = {x:y}
            known.update({event["x"]:event["result"] for event in trial["steps"]})
            yield task, k, center, known


def run(root, jobs):
    start = perf_counter()
    out = root/"extra"
    for d in (root, out):
        for name in ("design","selection"):
            check(d, name)
    assert read(out/"parent.json")["judgment"] == digest(root/"judgment.json")
    (out/"review").mkdir()

    def worker(args):
        task = args[0]
        trace = inspect(*args) if args[2] is not None else dict(task=task, center=None)
        store(out/"review"/(task+".json.gz"), trace)
        print(task, len(trace.get("keep", [])), len(trace.get("sat", [])), flush=True)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(worker, centers(root)))
    checkpoint(out, "challenge", ["review"], perf_counter()-start, jobs, "selection")


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--jobs", type=int, default=8)
    arg = cli.parse_args()
    run(arg.out, arg.jobs)
