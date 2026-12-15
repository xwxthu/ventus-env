#!/usr/bin/env python3
"""Pair the directed tests and classify missed diagnoses by logical destination."""
import argparse
from collections import Counter
import csv
from itertools import product
import json
from pathlib import Path

from build import sha
from directed import OPS, MODES, PREFIXES, DESTS, CHANGES, VERSIONS


def summarize(root):
    with (root / "records.csv").open() as stream:
        raw = list(csv.DictReader(stream))
    keys = ("op", "prefix", "dest", "cache", "change", "version")
    cases = {tuple(r[k] for k in keys):r for r in raw}
    matrix = list(product(OPS, PREFIXES, map(str, DESTS), MODES, CHANGES, VERSIONS))
    assert len(raw) == len(cases) == len(matrix) and cases.keys() == set(matrix)
    groups = {}
    ops = {}
    counterfactual_misses = []
    for key, row in cases.items():
        op, prefix, index, cache, mode, revision = key
        dest, sent = int(index), int(row["sent_dest"])
        # Only the input to the checker differs. The ELF, readback, raw DUT
        # word and original value must match across revisions and changes.
        original = cases[(*key[:4], "normal", "r12")]
        assert all(original[field] == row[field] for field in ("elf_sha256", "result_sha256", "insn", "original"))
        log = root / row["log"]
        assert sha(log) == row["sha256"]
        alarms = [x for x in log.read_text(errors="replace").splitlines() if "GVM ERROR" in x]
        flagged = int(row["flagged"])
        assert len(alarms) == flagged
        if flagged and dest:
            expected = f"DUT reg_idx: {sent}, REF reg_idx: {dest}, DUT rd: 0x{row['sent_data']}, REF rd: 0x{row['original']}"
            assert expected in alarms[0], log
        if flagged and not dest:
            assert "insn type mismatch" in alarms[0] and sent == 32
        # Evaluate a hypothetical alternative on logged callbacks only.
        # A design that drops ALL reports with DUT target zero necessarily
        # suppresses even a genuine x32 -> x0 destination mismatch.
        if revision == "r13" and sent == 0 and flagged:
            counterfactual_misses.append(row["log"])
        category = "true_x0" if not dest else ("extended_low_zero" if dest % 32 == 0 else "other")
        for table, variable in ((groups, category), (ops, op)):
            counter = table.setdefault(revision, {}).setdefault(variable, {}).setdefault(mode, Counter())
            counter.update(total=1, positive=int(row["need_alarm"]), detected=flagged)
    return dict(by_destination=groups, by_operation=ops, same_elf_and_readback=True,
                offline_dut_zero_skip_would_miss=len(counterfactual_misses), examples=counterfactual_misses)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directed", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    text = json.dumps(summarize(args.directed), indent=2) + "\n"
    file = args.directed / "breakdown.json"
    if args.verify:
        assert file.read_text() == text
    else:
        with file.open("x") as stream:
            stream.write(text)
    print(text)
