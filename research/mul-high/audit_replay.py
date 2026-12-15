#!/usr/bin/env python3
"""Compare a fresh arithmetic replay against the archived ELF, inputs, host reads and checker counters."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path

from measure import digest


def rows(directory, csv_file):
    with (directory / csv_file).open() as data:
        yield from csv.DictReader(data)


def cases(directory):
    for row in rows(directory, "arithmetic-r15.csv"):
        yield row["revision"], Path(row["path"])
    for variant in ("r13-mixed", "r15-mixed"):
        for row in rows(directory / variant, "records.csv"):
            yield variant, Path(variant) / row["directory"]
    for row in rows(directory / "r15-prefix", "records.csv"):
        yield "r15-prefix", Path("r15-prefix") / Path(row["log"]).parent


def compare(root, replica):
    reports = ("arithmetic-r15.json", "pairs-r15.json", "r13-mixed/summary.json", "r15-mixed/summary.json",
               "r15-prefix/summary.json", "spike-check.json")
    assert all((root / report).read_bytes() == (replica / report).read_bytes() for report in reports)
    planned = list(cases(root))
    assert planned == list(cases(replica)) and len(planned) == len(set(planned))
    counts = Counter()
    for label, rel in planned:
        paths = [root / rel, replica / rel]
        counters = []
        for p in paths:
            data = json.loads((p / "metrics.jsonl").read_text())
            data.pop("pid")
            counters.append(data)
        assert counters[0] == counters[1], rel
        for artifact in ("kernel.riscv", "input.bin", "result.bin"):
            assert (paths[0]/artifact).read_bytes() == (paths[1]/artifact).read_bytes(), (rel,artifact)
        counts[label] += 1
    return dict(replay=str(replica), equal_runs=sum(counts.values()), cases=counts,
                ignored_counter_fields=["pid"], common_reports={r:digest(root/r) for r in reports})


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    root = args.archive.resolve()
    assert (root / "replay-check.exit").read_text().strip() == "0"
    result = compare(root, root / "replay-check")
    output = root / "replay-equality.json"
    text = json.dumps(result, indent=2) + "\n"
    if args.verify:
        assert output.read_text() == text
    else:
        with output.open("x") as fp:
            fp.write(text)
    print(text, end="")
