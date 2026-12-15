"""Freeze the modules, sample detectable single/double fault cases, then screen one-edit candidates."""
from collections import Counter
from itertools import combinations
from random import Random
from pathlib import Path
from time import perf_counter
from concurrent.futures import ThreadPoolExecutor
import platform
import shutil
import subprocess

from contracts import MAPS, answer, stimuli
from hardware import HERE, patch, edits, digest, fingerprint, read, store, simulate


def seed(k):
    return 202612150 + 10000 * list(MAPS).index(k)


def select(k, clean):
    """Run the complete calibration sweep once per module."""
    clock = perf_counter()
    rng = Random(seed(k)+2)
    test = stimuli(k, seed(k))
    expected = [answer(k, x) for x in test]
    atlas = list(edits(k, clean))
    variants = [patch(clean, op) for op in atlas]
    assert len(set(variants)) == len(atlas)
    for op, variant in zip(atlas, variants):
        inverse = op[:3]+op[:2:-1]
        assert inverse in edits(k, variant) and patch(variant, inverse) == clean
    outputs = [list(y) for y in zip(*simulate(k, [clean]+variants, test))]
    assert outputs.pop(0) == expected
    bad = [{idx for idx, y in enumerate(row) if expected[idx] != y} for row in outputs]
    cases = []
    for kind in ("op", "id", "const", "index"):
        valid = [i for i, op in enumerate(atlas) if op[2] == kind and bad[i]]
        rng.shuffle(valid)
        used = Counter()
        count = 0
        for previous in (0, 1):
            for idx in valid:
                loc = tuple(atlas[idx][:2])
                if count < 12 and used[loc] == previous and [idx] not in [ids for ids, _ in cases]:
                    x = rng.choice(sorted(bad[idx]))
                    cases.append(([idx], x))
                    count += 1
                    used[loc] += 1
    pairs = [[i, j] for i, j in combinations(range(len(atlas)), 2)
             if atlas[i][:2] != atlas[j][:2] and atlas[i][2] != atlas[j][2]
             and bad[i]-bad[j] and bad[j]-bad[i]]
    rng.shuffle(pairs)
    pairs = pairs[:128]
    joint = [apply(clean, atlas, p) for p in pairs]
    both = [list(y) for y in zip(*simulate(k, joint, test))] if pairs else []
    selected = 0
    for (i, j), values in zip(pairs, both):
        a = [t for t in sorted(bad[i]-bad[j]) if values[t] == outputs[i][t]]
        b = [t for t in sorted(bad[j]-bad[i]) if values[t] == outputs[j][t]]
        if a and b and selected < 16:
            cases.append(([i, j], rng.choice(a+b)))
            selected += 1
    tasks = []
    for num, (indices, t) in enumerate(cases):
        task = f"{k}{len(indices)}-{num:03d}"
        assert expected[t] != (outputs[indices[0]] if len(indices) == 1 else both[pairs.index(indices)])[t]
        tasks.append(dict(task=task, faults=indices, kinds=[atlas[i][2] for i in indices],
                          index=t, x=test[t], y=expected[t]))
    return dict(module=k, stimuli=test, expected=expected, edits=atlas, outputs=outputs,
                failures=[len(b) for b in bad], pairs=pairs, joint=both, tasks=tasks,
                seconds=perf_counter()-clock)


def apply(clean, atlas, faults):
    # Replace from right to left so earlier token offsets stay fixed.
    for op in sorted([atlas[i] for i in faults], reverse=True):
        clean = patch(clean, op)
    return clean


def screen(k, clean, atlas, case):
    clock = perf_counter()
    source = apply(clean, atlas, case["faults"])
    changes = list(edits(k, source))
    candidates = [patch(source, op) for op in changes]
    hashes = [fingerprint(s) for s in candidates]
    assert len(set(hashes)) == len(candidates)
    v, *answers = simulate(k, [source]+candidates, [case["x"]])[0]
    assert v != case["y"]
    keep = [j for j, y in enumerate(answers) if y == case["y"]]
    assert (MAPS[k].sha256 in [hashes[j] for j in keep]) == (len(case["faults"]) == 1)
    return dict(**case, dut=fingerprint(source), observed=v, edits=changes, answers=answers,
                digests=hashes, keep=keep, seconds=perf_counter()-clock)


def versions():
    rows = dict(python=platform.python_version())
    for name in ("yosys", "iverilog", "vvp", "z3"):
        p = subprocess.run([name, "-version" if name == "z3" else "-V"], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, check=True)
        rows[name] = p.stdout.splitlines()[0]
    return rows


def checkpoint(out, step, folders, elapsed, jobs, previous=None):
    """Hash each stage separately so that appending later evaluations never changes prior evidence."""
    saved = out / "drivers" / step
    saved.mkdir(parents=True)
    for path in sorted(HERE.glob("*.py")):
        shutil.copyfile(path, saved / path.name)
    artifacts = [saved] + [out / name for name in folders]
    if previous:
        artifacts.append(out / (previous + ".json"))
    files = {}
    for src in artifacts:
        for p in sorted(src.rglob("*")) if src.is_dir() else [src]:
            if p.is_file():
                files[str(p.relative_to(out))] = digest(p)
    store(out / (step+".json"), dict(stage=step, workers=jobs, elapsed=elapsed, versions=versions(), files=files))


def check(out, step):
    meta = read(out / (step+".json"))
    for p, hashval in meta["files"].items():
        assert digest(out / p) == hashval, p


def schedule(out, stage):
    data = {k: read(out/"calibration"/(k+".json.gz")) for k in MAPS}
    clean = {k: (out/"source"/(m.module+".sv")).read_text() for k, m in MAPS.items()}
    for k in MAPS:
        assert fingerprint(clean[k]) == MAPS[k].sha256
        for case in data[k]["tasks"]:
            if stage == "screen":
                yield (k, clean[k], data[k]["edits"], case)
            else:
                rec = read(out/"screen"/(case["task"]+".json.gz"))
                dut = apply(clean[k], data[k]["edits"], case["faults"])
                sources = [patch(dut, rec["edits"][idx]) for idx in rec["keep"]]
                assert all(fingerprint(s) == rec["digests"][j] for s, j in zip(sources, rec["keep"]))
                # Queries get the candidate texts, initial I/O and an anonymous row order only.
                yield case["task"], k, sources, case["x"], case["y"]


def prepare(source, protocol, out, jobs):
    start = perf_counter()
    out.mkdir(parents=True, exist_ok=True)
    if not (out/"protocol.md").exists():
        shutil.copyfile(protocol, out/"protocol.md")
    assert digest(out/"protocol.md") == digest(protocol)
    for folder in ("source", "calibration", "screen"):
        (out/folder).mkdir()
    for k, m in MAPS.items():
        path = source/(m.module+".sv")
        assert digest(path) == m.sha256, path
        shutil.copyfile(path, out/"source"/path.name)

    def run(k):
        data = select(k, (out/"source"/(MAPS[k].module+".sv")).read_text())
        store(out/"calibration"/(k+".json.gz"), data)
        print(k, len(data["edits"]), sum(bool(t) for t in data["failures"]), len(data["tasks"]), flush=True)

    def first(args):
        res = screen(*args)
        store(out/"screen"/(res["task"]+".json.gz"), res)
        return len(res["keep"])

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(run, MAPS))
        sizes = list(pool.map(first, schedule(out, "screen")))
    checkpoint(out, "design", ["source","protocol.md","calibration","screen"], perf_counter()-start, jobs)
    print(f"{len(sizes)} tasks, {sum(sizes)} survivors, largest set {max(sizes)}", flush=True)


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("protocol", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--jobs", type=int, default=8)
    arg = cli.parse_args()
    prepare(arg.source, arg.protocol, arg.out, arg.jobs)
