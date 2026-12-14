"""Discriminate candidates until no further distinction is possible in a chosen domain."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from active import SOLVE, candidates, conflict, simulate, witness, write
from alu import run
from campaign import read
from deepseek import save
from edits import extra
from harness import sha
from partitions import grid, largest_group, specification


TEN = [f for f, _, _ in extra()[:10]]
DOMAINS = (TEN, TEN + [9, 2, 3, 8, 16, 17, 18, 19])


def query(d, codes, live, pool, verify):
    designs = [pool[k] for k in live]
    if not verify:
        d.mkdir(parents=True)
    write(d, "query.sv", conflict(designs, sorted(codes)), verify)
    write(d, "solve.ys", SOLVE, verify)
    if not verify:
        run(d, ["yosys", "-s", "solve.ys"], "solve.log")
    point = witness((d / "solve.log").read_text(), codes)
    if point is None:
        return None, None
    row, = simulate(d, designs, [point], verify)
    return point, row


def trajectory(d, pool, codes, grid_rows, verify):
    live = list(range(len(pool)))
    steps = []
    while len(live) > 1:
        best = min(((largest_group(row, live), i) for i, (point, row) in enumerate(grid_rows)),
                   default=None)
        if best and best[0][0] < len(live):
            method = "split"
            point, row = grid_rows[best[1]]
            actual = [row[k] for k in live]
        else:
            method = "solve"
            point, actual = query(d / str(len(steps)), codes, live, pool, verify)
            if point is None:
                break
        assert len(set(actual)) > 1 and point[0] in codes
        expected = specification(*point)
        new_live = [k for k, value in zip(live, actual, strict=True) if value == expected]
        assert len(new_live) < len(live)
        steps.append(dict(method=method, point=list(point), output=expected, live=new_live))
        live = new_live
    return dict(steps=steps, live=live,
                stop="indistinguishable" if len(live) > 1 else "singleton" if live else "empty")


def apply(root, out, jobs, verify):
    assert grid(TEN) == extra()
    if not verify:
        out.mkdir()
    points = grid(DOMAINS[-1])

    def process(row):
        case = row[0]
        edits = candidates(root, row)
        d = out / case
        if not verify:
            d.mkdir()
        pool = list(edits.values())
        result = dict(indices=list(edits), sources=[sha(code.encode()) for code in pool])
        if pool:
            data = simulate(d, pool, points, verify)
        else:
            data = [[] for _ in points]
        for domain in DOMAINS:
            name = str(len(domain))
            vectors = [(v, r) for v, r in zip(points, data, strict=True) if v[0] in domain]
            split = trajectory(d / name / "split", pool, domain, vectors, verify)
            solve = trajectory(d / name / "solve", pool, domain, [], verify)
            fixed = [k for k in range(len(pool)) if all(row[k] == specification(*v) for v, row in vectors)]
            if name == "10":
                previous = read(root / case / "screen.json")["probe"]
                assert [result["indices"][i] for i in fixed] == [int(k) for k, v in previous.items() if v < 0]
            result[name] = dict(split=split, solve=solve, fixed=fixed)
        if not verify:
            save(d / "decisions.json", result)
        assert read(d / "decisions.json") == result
        print(case, "frozen", flush=True)
        return [case, sha((d / "decisions.json").read_bytes())]

    with ThreadPoolExecutor(jobs) as workers:
        files = list(workers.map(process, read(root / "screened.json")))
    plan = dict(screened=sha((root / "screened.json").read_bytes()),
                programs={n: sha(Path(__file__).with_name(n).read_bytes())
                          for n in ("active.py", "confirm.py", "partitions.py", "alu.py", "trial.py", "edits.py")},
                files=files)
    if not verify:
        save(out / "freeze.json", plan)
    assert read(out / "freeze.json") == plan


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "out"):
        p.add_argument(name, type=lambda arg: Path(arg).resolve())
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    apply(a.sample, a.out, a.jobs, a.verify)
