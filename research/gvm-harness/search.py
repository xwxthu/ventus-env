"""Second experiment on ScalarALU. Only the explicit infer command sends paid requests."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random

from alu import SITES, VISIBLE, replay
from campaign import read, response
from deepseek import save, MAPPING
from edits import generate, screen, select
from harness import sha
from trial import call, packet, patch, wire

PRIOR = ("final", "harness")
BUDGETS = (16, 128, 512, 4096)
FILES = ("search.py", "edits.py", "alu.py", "trial.py", "judge.py", "harness.py", "campaign.py", "deepseek.py")


def drivers():
    return {f: sha(Path(__file__).with_name(f).read_bytes()) for f in FILES}


def sampling(calibration):
    """Sample source lines, then variants within lines. Exclude every earlier site."""
    excluded = {v[0] for v in SITES.values()}
    groups = defaultdict(list)
    for i, (edit, bad) in enumerate(zip(calibration["edits"], calibration["visible"], strict=True)):
        if bad >= 0 and edit["line"] not in excluded:
            groups[edit["line"]].append(i)
    lines = sorted(groups)
    rng = random.Random(30967)
    rng.shuffle(lines)
    return {f"N{i:02d}": rng.choice(groups[n]) for i, n in enumerate(lines[:12], 1)}


def setup(source, out):
    out.mkdir(mode=0o700)
    screen((source/"clean/dut.sv").read_text(), out/"calibration.json")


def freeze(source, out):
    f = out/"calibration.json"
    cal = read(f)
    src = (source/"clean/dut.sv").read_text()
    assert cal["source"] == sha(src.encode()) and cal["first"] == -1
    assert cal["edits"] == list(generate(src))
    choices = sampling(cal)
    tasks = {}
    for case, pos in choices.items():
        code = patch(src, cal["edits"][pos])
        result = replay(source, out/case, code)
        assert result["bad"][0] == cal["visible"][pos] + 4
    jobs = [(k, a) for k in choices for a in PRIOR]
    random.Random(30968).shuffle(jobs)
    for i, (case, arm) in enumerate(jobs):
        d = out/f"job-{i:03d}"
        d.mkdir()
        m = packet(out/case, arm)
        save(d/"prompt.json", m)
        tasks[d.name] = dict(case=case, arm=arm, sha=wire(m))
    save(out/"manifest.json", dict(calibration=sha(f.read_bytes()), choices=choices, tasks=tasks,
                                   mapping=MAPPING, drivers=drivers(), budgets=BUDGETS))


def manifest(out):
    obj = read(out/"manifest.json")
    assert obj["drivers"] == drivers()
    assert sha((out/"calibration.json").read_bytes()) == obj["calibration"]
    return obj


def infer(source, out):
    obj = manifest(out)
    assert obj["mapping"] == MAPPING
    for name, job in obj["tasks"].items():
        d = out/name
        m = read(d/"prompt.json")
        assert wire(m) == job["sha"] and m == packet(out/job["case"], job["arm"])
        call(d/"model", m)
        print(name, "done", flush=True)


def sweep(source, out):
    obj = manifest(out)
    def run(item):
        root, dest, case = item
        code = (root/case/"dut.sv").read_text()
        p = dest/(case+".json")
        if not p.exists():
            screen(code, p)
        data = read(p)
        assert data["source"] == sha(code.encode()) and data["edits"] == list(generate(code))
        assert data["first"] == read(root/case/"replay.json")["bad"][0]-4
    jobs = []
    for root, subset, cases in ((source, "retro", SITES), (out, "new", obj["choices"])):
        folder = out/subset
        folder.mkdir(exist_ok=True)
        jobs.extend((root, folder, case) for case in cases)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(run, jobs))


def choose(source, out):
    obj = manifest(out)
    candidates = out/"selected"
    candidates.mkdir()
    models, results, inputs = [], [], {}
    for root, subset, cases, info in ((source, "retro", SITES, read(source/"trial.json")),
                                      (out, "new", obj["choices"], obj)):
        jobs = {(v["case"],v["arm"]): k for k,v in info["tasks"].items()}
        for case in cases:
            src = (root/case/"dut.sv").read_text()
            datafile = out/subset/(case+".json")
            inputs[str(datafile.relative_to(out))] = sha(datafile.read_bytes())
            data = read(datafile)
            assert data["source"] == sha(src.encode())
            assert len(data["edits"]) <= max(BUDGETS)
            def record(method, mode, budget, probes, edited):
                key = sha(edited.encode()) if edited else ""
                if key and not (candidates/key).exists():
                    (candidates/key).write_text(edited)
                results.append(dict(subset=subset, case=case, method=method, mode=mode,
                                    budget=budget, probes=probes, candidate=key))
            for method in ("none", *PRIOR):
                proposal = {}
                if method in PRIOR:
                    job = jobs[case,method]
                    folder = root/job
                    path = folder/("1/model" if root == source else "model")
                    meta = read(path/"metadata.json")
                    assert meta["sha256"] == sha((path/"request.json").read_bytes()) == info["tasks"][job]["sha"]
                    assert meta["requested"] == meta["model"] == "deepseek-flash"
                    assert meta["documented_mapping"] == info["mapping"] and meta["mapping_verified_for_request_date"]
                    assert wire(packet(root/case, method)) == meta["sha256"]
                    proposal = response(path) or {}
                    models.append(dict(subset=subset, case=case, method=method, job=job,
                                       answer=sha((path/"response.json").read_bytes()),
                                       line=proposal.get("line"), tokens=meta["usage"]["total_tokens"]))
                    try:
                        direct = patch(src, proposal)
                    except ValueError:
                        direct = None
                    record(method, "direct", 1, 1, direct)
                for probe in (False, True):
                    for budget in BUDGETS:
                        idx, count = select(data, proposal, budget, probe)
                        edited = patch(src, data["edits"][idx]) if idx is not None else None
                        record(method, "extra" if probe else "visible", budget, count, edited)
    save(out/"selection.json", dict(models=models, screens=inputs, results=results, drivers=drivers()))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["setup", "freeze", "infer", "sweep", "choose"])
    p.add_argument("source", type=Path, help="Calibrated ALU reference trial")
    p.add_argument("out", type=Path)
    a = p.parse_args()
    globals()[a.action](a.source.resolve(), a.out.resolve())
