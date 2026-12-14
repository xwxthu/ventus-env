"""Freeze a second mutation per eligible line, excluding all previously used designs."""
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


def prepare(source, search, first, out, jobs, verify):
    prior = [(source, SITES), (search, read(search / "manifest.json")["choices"]),
             (first, read(first / "plan.json")["choices"])]
    previous = {sha((base / case / "dut.sv").read_bytes()) for base, cases in prior for case in cases}
    cal = read(search / "calibration.json")
    original = (source / "clean/dut.sv").read_text()
    assert sha(original.encode()) == cal["source"] and list(generate(original)) == cal["edits"]
    eligible = defaultdict(list)
    for pos, (edit, bad) in enumerate(zip(cal["edits"], cal["visible"], strict=True)):
        if bad >= 0 and sha(patch(original, edit).encode()) not in previous:
            eligible[edit["line"]].append(pos)
    rng = random.Random(402019)
    choices = {f"C{i:02}": rng.choice(eligible[line]) for i, line in enumerate(sorted(eligible), 1)}
    plan = dict(protocol=sha((out / "protocol.md").read_bytes()), previous=sorted(previous),
                eligible=sum(map(len, eligible.values())), choices=choices,
                sampler=sha(Path(__file__).read_bytes()), calibration=sha((search / "calibration.json").read_bytes()))
    if not verify:
        save(out / "plan.json", plan)
    assert read(out / "plan.json") == plan

    def record(case):
        pos = choices[case]
        code = patch(original, cal["edits"][pos])
        d = out / case
        if not verify:
            replay(source, d, code)
            screen(code, d / "screen.json")
        data = read(d / "screen.json")
        assert sha(code.encode()) not in previous and (d / "dut.sv").read_text() == code
        assert read(d / "replay.json")["bad"][0] == cal["visible"][pos] + 4 == data["first"] + 4
        assert list(generate(code)) == data["edits"]
        assert list(map(int, data["probe"])) == [i for i, v in enumerate(data["visible"]) if v < 0]
        return [case, sha((d / "screen.json").read_bytes()), sha(code.encode())]

    with ThreadPoolExecutor(jobs) as threads:
        records = list(threads.map(record, choices))
    if not verify:
        save(out / "screened.json", records)
    assert read(out / "screened.json") == records
    print(len(previous), "prior designs,", plan["eligible"], "eligible edits,", len(records), "fresh designs")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "search", "first", "out"):
        p.add_argument(name, type=lambda x: Path(x).resolve())
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    prepare(a.source, a.search, a.first, a.out, a.jobs, a.verify)
