"""Prepare a disjoint line sample for the candidate-disagreement study."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import random

from alu import SITES, replay
from campaign import read
from deepseek import save
from edits import generate, screen
from harness import sha
from trial import patch
from search import sampling


def choose(cal):
    used = {site[0] for site in SITES.values()}
    used.update(cal["edits"][i]["line"] for i in sampling(cal).values())
    remaining = defaultdict(list)
    for i, (e, bad) in enumerate(zip(cal["edits"], cal["visible"], strict=True)):
        if bad >= 0 and e["line"] not in used:
            remaining[e["line"]].append(i)
    rand = random.Random(177604)
    return {f"T{j:02}": rand.choice(remaining[line]) for j, line in enumerate(sorted(remaining), 1)}


def prepare(root, search, dst, jobs, verify):
    cal = read(search / "calibration.json")
    src = (root / "clean/dut.sv").read_text()
    assert sha(src.encode()) == cal["source"] and list(generate(src)) == cal["edits"]
    assert read(search / "manifest.json")["choices"] == sampling(cal)
    plan = dict(protocol=sha((dst / "protocol.md").read_bytes()),
                calibration=sha((search / "calibration.json").read_bytes()),
                sampler=sha(Path(__file__).read_bytes()), choices=choose(cal))
    if not verify:
        save(dst / "plan.json", plan)
    assert read(dst / "plan.json") == plan

    def task(key):
        position = plan["choices"][key]
        code = patch(src, cal["edits"][position])
        d = dst / key
        if not verify:
            replay(root, d, code)
            screen(code, d / "screen.json")
        assert (d / "dut.sv").read_text() == code
        result = read(d / "screen.json")
        assert read(d / "replay.json")["bad"][0] == cal["visible"][position] + 4 == result["first"] + 4
        assert result["edits"] == list(generate(code))
        assert list(map(int, result["probe"])) == [i for i, f in enumerate(result["visible"]) if f < 0]
        return [key, sha((d / "screen.json").read_bytes()), sha(code.encode())]

    with ThreadPoolExecutor(jobs) as pool:
        frozen = list(pool.map(task, plan["choices"]))
    if not verify:
        save(dst / "screened.json", frozen)
    assert read(dst / "screened.json") == frozen
    print("checked", len(frozen), "new tasks")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "search", "out"):
        p.add_argument(name, type=lambda arg: Path(arg).resolve())
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    prepare(a.source, a.search, a.out, a.jobs, a.verify)
