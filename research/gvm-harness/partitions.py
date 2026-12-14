"""Exploratory minimax refinement using only candidate outputs for ranking tests."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from active import CODES, candidates, oracle, simulate
from campaign import read
from deepseek import save
from edits import extra
from harness import sha


SETS = [CODES, sorted(CODES + [9]), sorted(CODES + [2, 3, 8, 9, 16, 17, 18, 19])]


def specification(f, x, y):
    if f in SETS[1]:
        return oracle(f, x, y)
    # Only functions whose data output has a direct arithmetic interpretation.
    if f == 2:
        return int(x == y)
    if f == 3:
        return int(x != y)
    if f == 8:
        return y
    if 16 <= f <= 19:
        key = (lambda v: v ^ (1 << 31)) if f < 18 else (lambda v: v)
        return (max if f % 2 == 0 else min)(x, y, key=key)
    raise ValueError(f)


def grid(codes):
    return [(f, x, y) for x, y in dict.fromkeys((x, y) for _, x, y in extra()) for f in codes]


def largest_group(row, live):
    counts = Counter(row[k] for k in live)
    return max(counts.values()), sum(c * c for c in counts.values())


def reduce_set(points, outputs, width):
    live = list(range(width))
    rows = []
    for _ in range(4):
        if len(live) <= 1:
            break
        score, idx = min((largest_group(row, live), i) for i, row in enumerate(outputs))
        if score[0] == len(live):
            break
        target = specification(*points[idx])
        live = [k for k in live if outputs[idx][k] == target]
        assert len(live) <= score[0]
        rows.append(dict(input=points[idx], max_group=score[0], remaining=live))
    return dict(steps=rows, final=live)


def batch(root, out, jobs, verify):
    if not verify:
        out.mkdir()
    # The published ten functions appear in their original operation order.
    order = [f for f, _, _ in extra()[:10]]
    assert grid(order) == extra()
    extended = order + [9, 2, 3, 8, 16, 17, 18, 19]
    points = grid(extended)

    def task(row):
        case = row[0]
        pool = candidates(root, row)
        d = out / case
        if not verify:
            d.mkdir()
        assert pool
        data = simulate(d, list(pool.values()), points, verify)
        result = {"indices": list(pool)}
        for codes in SETS:
            selected = [(v, r) for v, r in zip(points, data) if v[0] in codes]
            vectors, outputs = zip(*selected)
            result[str(len(codes))] = reduce_set(vectors, outputs, len(pool))
            for n, name in ((4, "fixed"), (len(selected), "all")):
                expected = [specification(*v) for v in vectors[:n]]
                result[str(len(codes))][name] = [k for k in range(len(pool)) if
                                                  all(r[k] == val for r, val in zip(outputs, expected))]
        baseline = read(root / case / "screen.json")["probe"]
        assert [result["indices"][i] for i in result["10"]["all"]] == [
            int(k) for k, bad in baseline.items() if bad == -1]
        return case, result
    with ThreadPoolExecutor(jobs) as workers:
        runs = dict(workers.map(task, read(root / "screened.json")))
    plan = dict(algorithm=sha(Path(__file__).read_bytes()), runs=runs)
    if not verify:
        save(out / "refined.json", plan)
    # Tuples are represented as lists in JSON.
    import json
    assert read(out / "refined.json") == json.loads(json.dumps(plan))
    print("Checked", len(runs), "trajectories per domain")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "out"):
        p.add_argument(name, type=lambda arg: Path(arg).resolve())
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    batch(a.sample, a.out, a.jobs, a.verify)
