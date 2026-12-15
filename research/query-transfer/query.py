"""Query by candidate disagreement. No reference design or correctness labels enter a trial."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter

from contracts import MAPS, answer, guards, random_vectors, stimuli
from design import check, checkpoint, schedule, seed
from hardware import simulate, solve, store


def partitions(row, ids, mask):
    sizes = Counter(row[j] & mask for j in ids)
    return max(sizes.values()), sum(v*v for v in sizes.values())


def split(pool, predictions, ids, mask):
    best = (len(ids), len(ids)**2)
    choice = None
    for x in pool:
        score = partitions(predictions[x], ids, mask)
        if score < best:
            best, choice = score, x
    return choice


def play(k, count, label, initial_x, oracle, grid, values, conflict):
    """A strategy can ask for a value only via oracle(x, ports).

    values contains the candidate responses. conflict returns a witness plus a
    reference to the archived SAT solver transcript for a set of row indices.
    """
    spec = MAPS[k]
    pool = grid["pool"]
    ids = list(range(count))
    ports = "main" if label in ("main", "adaptive") else "all"
    steps = []
    repeats = {initial_x: "all"}
    decisions = []

    def ask(point, method):
        nonlocal ids
        assert repeats.get(point) not in ("all", ports)
        repeats[point] = ports
        mask = spec.mask(ports)
        row = values[point]
        # Selection has finished. Access the allowed bits only now.
        y = oracle(point, ports)
        prev = ids
        ids = [i for i in prev if row[i] & mask == y]
        if method in ("split", "sat"):
            assert len(ids) < len(prev)
        steps.append(dict(x=point, method=method, ports=ports, result=y,
                          cost=mask.bit_length(), groups=sorted(Counter(row[j] & mask for j in prev).values()),
                          keep=ids))

    while len(ids) >= 2:
        point = None
        if label != "sat":
            point = split(pool, values, ids, spec.mask(ports))
        if point is not None:
            ask(point, "split")
            continue
        point, number = conflict(ids, ports)
        decisions.append(dict(depth=len(steps), ports=ports, sat=number))
        if point is not None:
            ask(point, "sat")
        elif label == "adaptive" and ports == "main":
            ports = "all"
        else:
            break
    trial = dict(label=label, keep=ids, steps=steps.copy(), sat=decisions)
    if label == "split":
        for point in grid["guards"]:
            if not ids:
                break
            if repeats.get(point) != "all":
                ask(point, "guard")
        trial.update(guarded=ids, checks=steps[len(trial["steps"]):])
    return trial


def random_control(k, count, sequence, initial_x, oracle, values):
    ids = list(range(count))
    seen = {initial_x}
    steps = []
    for x in sequence:
        if x in seen or len(ids) < 2:
            continue
        seen.add(x)
        y = oracle(x, "all")
        ids = [i for i in ids if values[x][i] == y]
        steps.append(dict(x=x, result=y, keep=ids))
    return steps


def grid_for(k):
    return dict(pool=stimuli(k, seed(k)+100),
                random=[random_vectors(k, seed(k)+200+i, 4) for i in range(32)], guards=guards(k))


def sample_points(grid):
    return list(dict.fromkeys(grid["pool"] + sum(grid["random"], []) + grid["guards"]))


METHODS = ("sat", "split", "main", "adaptive")


def evaluate(k, size, initial_x, grid, predictions, conflict):
    def oracle(x, ports):
        return answer(k, x) & MAPS[k].mask(ports)

    trials = {label: play(k, size, label, initial_x, oracle, grid, predictions, conflict)
              for label in METHODS}
    controls = [random_control(k, size, v, initial_x, oracle, predictions) for v in grid["random"]]
    return trials, controls


def run(task, k, sources, initial_x, initial_y):
    t0 = perf_counter()
    grid = grid_for(k)
    points = sample_points(grid)
    values = dict(zip(points, simulate(k, sources, points) if sources else [[] for _ in points]))
    sim_seconds = perf_counter()-t0
    records = []
    memo = {}

    def conflict(ids, ports):
        tag = (tuple(ids), ports)
        if tag not in memo:
            t = perf_counter()
            x, raw = solve(k, [sources[i] for i in ids], ports)
            seconds = perf_counter()-t
            t = perf_counter()
            if x is not None and x not in values:
                values[x] = simulate(k, sources, [x])[0]
            memo[tag] = (x, len(records))
            records.append(dict(ids=ids, ports=ports, x=x, transcript=raw,
                                elapsed=seconds, extra_simulation=perf_counter()-t))
        return memo[tag]

    results, baseline = evaluate(k, len(sources), initial_x, grid, values, conflict)
    assert answer(k, initial_x) == initial_y
    return dict(task=task, grid=grid, points=list(values), responses=list(values.values()),
                methods=results, uniform=baseline, sat=records, elapsed=perf_counter()-t0,
                initial_simulation=sim_seconds)


def main(out, jobs):
    start = perf_counter()
    check(out, "design")
    (out/"query").mkdir()

    def worker(args):
        r = run(*args)
        store(out/"query"/(r["task"]+".json.gz"), r)
        print(r["task"], len(r["sat"]), len(r["methods"]["split"]["steps"]), flush=True)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(worker, schedule(out, "query")))
    checkpoint(out, "selection", ["query"], perf_counter()-start, jobs, "design")


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--jobs", type=int, default=8)
    arg = cli.parse_args()
    main(arg.out, arg.jobs)
