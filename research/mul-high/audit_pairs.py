#!/usr/bin/env python3
"""Separate repeated inputs from paired backend comparisons in the directed arithmetic trial."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path


def summary(rows):
    return dict(runs=len(rows), outputs=sum(int(r["checked_outputs"]) for r in rows),
                wrong_runs=sum(int(r["incorrect"]) for r in rows),
                wrong_outputs=sum(int(r["incorrect_outputs"]) for r in rows),
                causes=Counter(r["mechanism"] for r in rows if r["mechanism"]),
                type_messages=sum(int(r["wb_type"]) for r in rows),
                type_runs=sum(int(r["wb_type"]) > 0 for r in rows),
                type_runs_correct=sum(int(r["wb_type"]) > 0 and r["incorrect"] == "0" for r in rows),
                direct_xreg=sum(int(r["xreg"]) for r in rows),
                direct_vreg=sum(int(r["vreg"]) for r in rows),
                downstream=sum(int(r["store"]) for r in rows))


def analyze(rows):
    # Input equality includes the actual kernel bytes and the predecessor.
    # Ignore only the run location and volatile log/counter hashes.
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in ("operation", "form", "predecessor", "lhs", "rhs", "cache"))].append(row)
    fixed = set(rows[0]) - {"group", "idx", "path", "log_sha256", "counters_sha256"}
    by_cache = defaultdict(dict)
    for (*key, cache), batch in groups.items():
        assert all(len({row[field] for row in batch}) == 1 for field in fixed), batch
        by_cache[tuple(key)][cache] = batch[0]
    unique = [bucket[0] for bucket in groups.values()]
    different = []
    for pair in by_cache.values():
        left, right = pair["nocache"], pair["withcache"]
        assert left["elf_sha256"] == right["elf_sha256"]
        if left["result_sha256"] != right["result_sha256"]:
            different.append({cache:row["path"] for cache,row in pair.items()})
    return dict(all=summary(rows), distinct=summary(unique),
                multiplicity=Counter(len(batch) for batch in groups.values()), pairs=len(by_cache),
                cache_disagreements=different)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("--verify", action="store_true")
    p.add_argument("--until", choices=("table", "r15"), default="r15")
    args = p.parse_args()
    with (args.archive / f"arithmetic-{args.until}.csv").open() as stream:
        records = list(csv.DictReader(stream))
    versions = ("r13", "table", "r15") if args.until == "r15" else ("r13", "table")
    data = {v:analyze([row for row in records if row["revision"] == v]) for v in versions}
    result = json.dumps(data, indent=2) + "\n"
    path = args.archive / f"pairs-{args.until}.json"
    if args.verify:
        assert path.read_text() == result
    else:
        with path.open("x") as stream:
            stream.write(result)
    print(result, end="")
