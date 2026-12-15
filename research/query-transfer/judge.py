"""Independent post-selection assessment of each distinct candidate."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
import tempfile

from contracts import MAPS, answer, random_vectors
from design import check, checkpoint, schedule, seed
from hardware import cmd, digest, fingerprint, instances, read, simulate, solve, store


def compare(k, gold, other, witness):
    m = MAPS[k]
    decls, wiring = instances(k, [gold, other])
    p = m.primary_width
    text = f"""{decls}
module Compare(input [{m.width-1}:0] x, output all_diff, output main_diff);
{wiring}
assign all_diff = {m.legal} && (z0 != z1);
assign main_diff = {m.legal} && (z0[{p-1}:0] != z1[{p-1}:0]);
endmodule
"""
    goals = ["(|Compare_n all_diff| s)", "(|Compare_n main_diff| s)"]
    if witness is not None:
        goals.append(f"(and (= (|Compare_n x| s) (_ bv{witness} {m.width})) {goals[0]})")
    script = "(declare-const s |Compare_s|)\n(assert (|Compare_h| s))\n"
    for clause in goals:
        script += f"(push)\n(assert {clause})\n(check-sat)\n(pop)\n"
    with tempfile.TemporaryDirectory() as folder:
        d = Path(folder)
        (d/"pair.sv").write_text(text)
        cmd(d, ["yosys", "-q", "-p", "read_verilog -sv pair.sv; prep -flatten -top Compare; "
                "check -assert; write_smt2 pair.smt2"])
        with (d/"pair.smt2").open("a") as fp:
            fp.write(script)
        raw = cmd(d, ["z3", "-smt2", "pair.smt2"])
        results = raw.splitlines()
        assert len(results) == len(goals) and set(results) <= {"sat", "unsat"}, raw
        assert (results[0] == "sat") == (witness is not None)
        if witness is not None:
            assert results[2] == "sat"
        else:
            assert results[1] == "unsat"
        return dict(smt2=digest(d/"pair.smt2"), response=raw, main=results[1] == "unsat")


def assess(k, reference, other):
    start = perf_counter()
    x, raw = solve(k, [reference, other], "all")
    t = perf_counter()
    evidence = compare(k, reference, other, x)
    stop = perf_counter()
    if x is None:
        row = None
    else:
        row = simulate(k, [reference, other], [x])[0]
        assert row[0] == answer(k, x) and row[0] != row[1]
    return dict(hash=fingerprint(other), full=x is None, witness=x, proof=raw, replay=row,
                sat_s=t-start, smt_s=stop-t, total_s=perf_counter()-start, **evidence)


def groups(out):
    candidates = {k: {} for k in MAPS}
    queries = {k: set() for k in MAPS}
    for task, k, sources, initial_x, _ in schedule(out, "judge"):
        for src in sources:
            candidates[k][fingerprint(src)] = src
        trace = read(out/"query"/(task+".json.gz"))
        queries[k].add(initial_x)
        # Check even the unselected points in the archived prediction matrix.
        queries[k].update(trace["points"])
    return candidates, queries


def run(out, jobs):
    t0 = perf_counter()
    check(out, "design")
    check(out, "selection")
    (out/"proofs").mkdir()
    candidates, queries = groups(out)
    refs = {k: (out/"source"/(m.module+".sv")).read_text() for k, m in MAPS.items()}
    for k in MAPS:
        test = random_vectors(k, seed(k)+500, 1024)
        points = sorted(queries[k].union(test))
        values = simulate(k, [refs[k]], points)
        assert values == [[answer(k, x)] for x in points]
        store(out/"proofs"/(k+".json.gz"), dict(points=points, values=values, test=test))
        print(k, len(candidates[k]), len(points), flush=True)

    def tasks():
        for k, designs in candidates.items():
            rows = list(designs.values())
            for start in range(0, len(designs), 16):
                yield k, start, rows[start:start+16]

    def batch(args):
        k, start, sources = args
        tests = random_vectors(k, seed(k)+500, 1024)
        expected = [answer(k, v) for v in tests]
        ids = [fingerprint(s) for s in sources]
        records = [assess(k, refs[k], src) for src in sources]
        data = simulate(k, sources, tests)
        for j, design in enumerate(records):
            misses = sum(row[j] != y for row, y in zip(data, expected))
            assert not (design["full"] and misses)
            design["misses"] = misses
        store(out/"proofs"/f"{k}-{start:04d}.json.gz", dict(rows=records, ids=ids, sim=data))
        print(k, start, len(sources), sum(o["full"] for o in records), flush=True)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(batch, tasks()))
    checkpoint(out, "judgment", ["proofs"], perf_counter()-t0, jobs, "selection")


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--jobs", type=int, default=8)
    arg = cli.parse_args()
    run(arg.out, arg.jobs)
