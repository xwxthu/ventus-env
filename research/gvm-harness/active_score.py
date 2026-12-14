"""Score the frozen disagreement and random decisions. This stage needs the reference."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
from statistics import mean

from active import candidates, select
from alu import run, hidden, sim
from campaign import read
from deepseek import save
from harness import sha
from judge import MITER, check_module


def proof_status(ref, d, code):
    assert (d / "dut.sv").read_text() == code and (d / "gold.sv").read_text() == ref
    assert (d / "proof.ys").read_text() == MITER
    verify = read(d / "judgment.json")
    log = (d / "proof.log").read_text()
    ok = "SAT proof finished - no model found: SUCCESS!" in log
    assert ok != ("SAT proof finished - model found: FAIL!" in log)
    assert ok == verify["equivalent"] and (code == ref) == verify["exact"]
    assert verify["digest"] == sha(code.encode())
    if not ok:
        assert all(re.search(r"\\in_io_" + field + r"\s+", log) for field in ("func", "in1", "in2"))
    return ok


def arm_scores(keys, good):
    assert good <= set(keys)
    return dict(unambiguous=int(bool(keys) and set(keys) <= good),
                first=int(bool(keys) and keys[0] in good), remaining=len(keys))


def summarize(decisions, reference):
    items, arms = {}, {}
    for d in decisions:
        case, good = d["case"], set(d["good"])
        original = list(map(int, d["candidates"]))
        assert list(sorted(original)) == original
        assert d["inverse"] == [k for k in original if d["candidates"][str(k)] == reference]
        scores = {"visible": arm_scores(original, good), "extra": arm_scores(d["extra"], good)}
        for size in ("10", "11"):
            info = d["domains"].get(size, {"active": {"steps": [], "stop": "empty"},
                                           "random": [[[]] * 4] * 32})
            steps = info["active"]["steps"]
            for b in (1, 2, 4):
                step = steps[min(b, len(steps)) - 1]["keep"] if steps else original
                rows = [arm_scores(seq[b - 1], good) for seq in info["random"]]
                scores[f"random{size}-{b}"] = {k: mean(r[k] for r in rows) for k in rows[0]}
                scores[f"active{size}-{b}"] = dict(**arm_scores(step, good), used=min(b, len(steps)),
                                                  stop=info["active"]["stop"] if len(steps) <= b else "budget")
        for name, stats in scores.items():
            totals = arms.setdefault(name, Counter())
            totals.update({k: v for k, v in stats.items() if k != "stop"})
            if "stop" in stats:
                totals[stats["stop"]] += 1
        items[case] = dict(good=sorted(good), inverse=d["inverse"], results=scores)
    assert len(items) == len(decisions)
    return dict(arms=arms, items=items)


def judge(source, root, run_dir, out, jobs, verify):
    select(root, run_dir, jobs, True)
    src = (source / "clean/dut.sv").read_text()
    ref = sha(src.encode())
    pool, trials = {}, []
    for row in read(root / "screened.json"):
        case = row[0]
        d = read(run_dir / (case + ".json"))
        codes = candidates(root, row)
        for idx, code in codes.items():
            sig = sha(code.encode())
            assert d["candidates"][str(idx)] == sig
            pool[sig] = code
        d["inverse"] = [k for k, code in codes.items() if code == src]
        d["extra"] = [int(k) for k, bad in read(root / case / "screen.json")["probe"].items() if bad < 0]
        trials.append(d)
    plan = dict(selected=sha((run_dir / "freeze.json").read_bytes()), gold=ref,
                candidates=sorted(pool), judge=sha(Path(__file__).with_name("judge.py").read_bytes()))
    if not verify:
        out.mkdir()
        save(out / "plan.json", plan)
        expected = sim(out / "ref", src, hidden())
        with ThreadPoolExecutor(jobs) as threads:
            list(threads.map(lambda code: check_module(out / code, pool[code], src, expected), pool))
    assert read(out / "plan.json") == plan
    assert (out / "ref/dut.sv").read_text() == src
    full = {key: proof_status(src, out / key, code) for key, code in pool.items()}
    for d in trials:
        d["good"] = [int(k) for k, sig in d["candidates"].items() if full[sig]]
    summary = summarize(trials, ref)
    summary.update(n=len(trials), unique=len(pool), proofs=sum(full.values()),
                   inverse=sum(bool(d["inverse"]) for d in trials),
                   equivalent=sum(len(d["good"]) for d in trials))
    if not verify:
        save(out / "summary.json", summary)
    assert read(out / "summary.json") == summary
    print({k: v for k, v in summary.items() if k not in ("items", "arms")})
    for name, vals in summary["arms"].items():
        print(name, dict(vals))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "sample", "active", "out"):
        p.add_argument(name, type=lambda arg: Path(arg).resolve())
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    judge(a.source, a.sample, a.active, a.out, a.jobs, a.verify)
