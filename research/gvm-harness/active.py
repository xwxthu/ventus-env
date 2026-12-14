"""Find distinguishing inputs using only previously screened candidates.

Inputs are the faulty source and the list of edits that survived the initial
ten public operations. The SAT problem contains no golden implementation.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import random
import re

from alu import reference, VISIBLE, run
from campaign import read
from deepseek import save
from harness import sha
from trial import patch


CODES = sorted(f for f, _, _ in VISIBLE)
SOLVE = """read_verilog -sv query.sv
hierarchy -top Query
proc
flatten
opt
sat -set conflict 1 -show-inputs
"""


def oracle(f, x, y):
    return x if f == 9 else reference(f, x, y)


def variants(designs):
    return "".join(code.replace("module ScalarALU(", f"module D{i}(")
                   for i, code in enumerate(designs))


def conflict(designs, codes):
    """Use the first candidate as a pivot. A disagreement exists iff one differs from it."""
    assert len(designs) > 1
    program = [variants(designs), "module Query(input [4:0] f, input [31:0] x,y, output conflict);"]
    for i in range(len(designs)):
        program.append(f"wire [31:0] z{i}; D{i} d{i}(f,y,x,z{i},);")
    valid = " || ".join(f"(f == 5'd{code})" for code in codes)
    diff = " || ".join(f"(z0 != z{i})" for i in range(1, len(designs)))
    program.append(f"assign conflict = ({valid}) && ({diff});\nendmodule\n")
    return "\n".join(program)


def write(directory, name, contents, verify):
    if not verify:
        with (directory / name).open("x") as fp:
            fp.write(contents)
    assert (directory / name).read_text() == contents


def witness(log, codes):
    if "SAT solving finished - no model found." in log:
        assert "SAT solving finished - model found:" not in log
        return None
    assert "SAT solving finished - model found:" in log
    bits = dict(re.findall(r"^\s*\\([fxy])\s+\S+\s+\S+\s+([01]+)\s*$", log, re.M))
    assert set(bits) == set("fxy")
    point = [int(bits[k], 2) for k in "fxy"]
    assert point[0] in codes
    return point


def still_valid(active, expected, observed):
    assert len(observed) == len(active)
    return [idx for idx, v in zip(active, observed) if v == expected]


def simulate(d, designs, points, verify):
    tb = [variants(designs), "module tb; reg [4:0] f; reg [31:0] x,y; integer file;"]
    for i in range(len(designs)):
        tb.append(f"wire [31:0] z{i}; D{i} d{i}(f,y,x,z{i},);")
    tb.append('initial begin file=$fopen("tests.txt","r");')
    tb.append('while ($fscanf(file,"%x %x %x",f,x,y)==3) begin #1;')
    tb.append('$display("' + ' '.join(['%08x'] * len(designs)) + '",' +
              ','.join(f"z{i}" for i in range(len(designs))) + '); end end endmodule\n')
    write(d, "testbench.sv", "\n".join(tb), verify)
    write(d, "tests.txt", "".join(f"{f:x} {x:x} {y:x}\n" for f, x, y in points), verify)
    if not verify:
        run(d, ["iverilog", "-g2012", "-s", "tb", "-o", "sim", "testbench.sv"], "compile.log")
        run(d, ["vvp", "sim"], "outputs.txt")
    values = [[int(tok, 16) for tok in line.split()] for line in (d / "outputs.txt").read_text().splitlines()]
    assert len(values) == len(points) and all(len(row) == len(designs) for row in values)
    return values


def random_control(d, edits, codes, case, verify):
    rng = random.Random(812739 + 1000 * len(codes) + int(case[1:]))
    points = [[rng.choice(codes), rng.getrandbits(32), rng.getrandbits(32)] for _ in range(128)]
    outputs = simulate(d, list(edits.values()), points, verify)
    sequences = []
    for j in range(0, 128, 4):
        keep = list(edits)
        trajectory = []
        for i in range(j, j + 4):
            passed = still_valid(list(edits), oracle(*points[i]), outputs[i])
            keep = [k for k in keep if k in passed]
            trajectory.append(keep)
        sequences.append(trajectory)
    return sequences


def distinguish(base, edits, codes, verify):
    before = list(edits)
    trajectory = []
    for step in range(4):
        if len(before) < 2:
            break
        d = base / str(step)
        if not verify:
            d.mkdir()
        designs = [edits[k] for k in before]
        write(d, "query.sv", conflict(designs, codes), verify)
        write(d, "solve.ys", SOLVE, verify)
        if not verify:
            run(d, ["yosys", "-s", "solve.ys"], "solve.log")
        point = witness((d / "solve.log").read_text(), codes)
        if point is None:
            return dict(steps=trajectory, stop="indistinguishable")
        observed, = simulate(d, designs, [point], verify)
        assert len(set(observed)) > 1
        keep = still_valid(before, oracle(*point), observed)
        assert len(keep) < len(before)
        trajectory.append(dict(point=point, keep=keep))
        before = keep
    return dict(steps=trajectory, stop="exhausted" if len(before) > 1 else "singleton" if before else "empty")


def candidates(root, row):
    key, recorded, source = row
    d = root / key
    assert sha((d / "screen.json").read_bytes()) == recorded
    src = (d / "dut.sv").read_text()
    s = read(d / "screen.json")
    assert sha(src.encode()) == s["source"] == source
    return {i: patch(src, s["edits"][i]) for i, miss in enumerate(s["visible"]) if miss < 0}


def select(root, out, jobs, verify):
    if not verify:
        out.mkdir()

    def task(row):
        case = row[0]
        edits = candidates(root, row)
        results = dict(case=case, candidates={str(k): sha(src.encode()) for k, src in edits.items()}, domains={})
        if edits:
            for codes in (CODES, sorted(CODES + [9])):
                d = out / case / str(len(codes))
                if not verify:
                    d.mkdir(parents=True)
                results["domains"][str(len(codes))] = dict(
                    active=distinguish(d, edits, codes, verify),
                    random=random_control(d, edits, codes, case, verify))
        if not verify:
            save(out / (case + ".json"), results)
        assert read(out / (case + ".json")) == results
        print(case, len(edits), flush=True)
        return [case, sha((out / (case + ".json")).read_bytes())]

    with ThreadPoolExecutor(jobs) as pool:
        files = list(pool.map(task, read(root / "screened.json")))
    freeze = dict(screened=sha((root / "screened.json").read_bytes()),
                  algorithm=sha(Path(__file__).read_bytes()), files=files)
    if not verify:
        save(out / "freeze.json", freeze)
    assert read(out / "freeze.json") == freeze


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "out"):
        p.add_argument(name, type=lambda arg: Path(arg).resolve())
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    select(a.sample, a.out, a.jobs, a.verify)
