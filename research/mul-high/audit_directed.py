#!/usr/bin/env python3
"""Reconstruct arithmetic outcomes and checker diagnostics from all archived input/output words."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import io
from itertools import product
import json
from pathlib import Path
import re
import struct

import divide
import edge_div
import measure
from measure import MASK, GUARD, BACKENDS, LIBS, loaded, digest, EXP

ALARM = re.compile(r"GVM (ERROR\[\w+\]|WARN\[\w+\]|INTERNAL error)")
CATEGORIES = {"multiply":"", "divide":"-div", "boundaries":"-edge"}
REVISIONS = ("r13", "table", "r15")


def validate_sources(data):
    for path, sha in data.items():
        assert digest(Path(path)) == sha, path


def jobs(folder, group):
    assert (folder.parent / f"{folder.name}.exit").read_text().strip() == "0"
    plan = json.loads((folder / "plan.json").read_text())
    validate_sources(plan["hashes"])
    if group != "multiply":
        validate_sources(json.loads((folder / "division.json").read_text()))
    pairs = {"multiply":measure.PAIRS, "divide":divide.PAIRS, "boundaries":edge_div.PAIRS}[group]
    assert plan["pairs"] == [list(p) for p in pairs]
    forms = ("scalar",) if group == "divide" else measure.FORMS
    operations = measure.OPS if group == "multiply" else divide.OPS
    expected = set(product(range(len(pairs)), operations, forms, BACKENDS))
    assert len(plan["jobs"]) == len(expected)
    for idx, operation, form, cache in plan["jobs"]:
        if group == "boundaries":
            history, op = operation.split("_")
            assert history == {5:"zero", 6:"nonzero"}.get(idx, "plain")
        else:
            history, op = "plain", operation
        expected.remove((idx, op, form, cache))
        path = folder / f"{operation}-{form}" / f"{cache}-{idx:02d}"
        lib = Path(plan["libraries"][cache]) / f"libVentusGVM-{cache}.so"
        yield group, idx, op, form, cache, history, pairs[idx], path, lib
    assert not expected


def inspect(item):
    revision, job = item
    group, idx, op, form, cache, history, (a, b), wd, lib = job
    loaded(wd, [*LIBS, lib])
    assert (wd / "kernel.riscv").read_bytes() == (wd.parent / "kernel.riscv").read_bytes()
    raw = (wd / "input.bin").read_bytes()
    assert raw == struct.pack("<32I", a & MASK, b & MASK, *range(2, 32))
    expected = (measure.expected if group == "multiply" else divide.expected)(op,a,b)
    result = (wd / "result.bin").read_bytes()
    assert len(result) == 256 and result[:128] == raw
    output = struct.unpack_from("<32I", result, 128)
    scalar = form == "scalar"
    n = 1 if scalar else 32
    assert output[n:] == (GUARD,) * (32-n), wd
    bad = {lane:value for lane,value in enumerate(output[:n]) if value != expected}
    incorrect = int(bool(bad))
    observed = bad[min(bad)] if bad else output[0]
    assert len(set(bad.values())) <= 1, wd
    source = json.loads((wd / "settings.json").read_text())
    assert source["VENTUS_VERILATOR_SEED"] == "10086" and source["VENTUS_BACKEND"] == BACKENDS[cache]
    row = json.loads((wd / "metrics.jsonl").read_text())
    assert row["event"] == "finish" and row["backend"] == BACKENDS[cache]
    assert row["drain_started"] == row["drain_completed"] == row["endprg"] == 1
    assert row["store_enabled"] and row["drain_enabled"] and row["disasm_cache"]
    assert not any(row[k] for k in ("store_pending","pc_mismatches","store_protocol_errors","drain_pending"))
    totals = row["totals"]
    assert not any(totals[k] for k in ("pending","unretired","unknown"))
    log = (wd / "sim.log").read_text(errors="replace")
    alarms = Counter(ALARM.findall(log))
    skipped = scalar and revision == "r13" and op != "mul"
    xreg_errors = int(scalar and not skipped and incorrect)
    vector_errors = int(not scalar and incorrect)
    store_errors = int(scalar and incorrect)
    expected_alarms = Counter({"ERROR[XREG_WB_TYPE]":(1 + int(history != "plain")) if skipped else 0,
                               "ERROR[XREG]":xreg_errors, "ERROR[VREG]":len(bad) * vector_errors, "ERROR[STORE]":store_errors})
    assert +expected_alarms == alarms, (wd,alarms,expected_alarms)
    assert totals["failed"] == xreg_errors + vector_errors + store_errors, wd
    assert row["vreg_failed_lanes"] == len(bad) * vector_errors and row["store_failed"] == store_errors
    assert row["store_selected"] == row["store_compared"] == int(scalar)
    if scalar:
        count = 1 + int(history != "plain")
        bucket = row["by_opcode"]["51"]
        assert bucket["tracked"] == count and bucket["skipped_other"] == (count if skipped else 0), wd
        assert bucket["compared"] == bucket["rgis"] == (0 if skipped else count), wd
    else:
        assert row["by_opcode"]["87"]["failed"] == vector_errors, wd
    if incorrect:
        if scalar:
            assert f"data=0x{observed:08x}" in log and f"data=0x{expected:08x}" in log, wd
            if xreg_errors:
                assert f"DUT rd: 0x{observed:08x}, REF rd: 0x{expected:08x}" in log
        else:
            failures = re.findall(r"vec_element_idx (\d+), DUT value: 0x(\w+), REF value: 0x(\w+)", log)
            assert len(failures) == len(bad)
            assert {int(i):int(value,16) for i,value,_ in failures} == bad, wd
            assert all(int(ref,16)==expected for _,_,ref in failures), wd
    # Verify the externally observed discrepancy against the particular
    # hardware mechanism before attributing it to that mechanism.
    mechanism = ""
    if incorrect:
        if op == "mulhsu":
            assert observed == (a*b) & MASK, wd
            mechanism = "low_half"
        elif op in ("div", "divu"):
            assert b == 1 and a & 0x80000000 and observed == (MASK if op == "div" else 1), wd
            mechanism = "iteration_width"
        elif op == "rem":
            assert history in ("zero", "plain") and (a,b)==(-2147483648,-1) and observed == 0x80000000
            mechanism = "previous_zero" if history == "zero" else "no_predecessor"
        else:
            raise AssertionError(wd)
    return dict(revision=revision, group=group, idx=idx, operation=op, form=form, cache=cache, predecessor=history,
                lhs=f"{a&MASK:08x}", rhs=f"{b&MASK:08x}", expected=f"{expected:08x}", first_word=f"{output[0]:08x}",
                first_bad=f"{observed:08x}" if bad else "", bad_mask=f"{sum(1 << i for i in bad):08x}",
                incorrect_outputs=len(bad),
                incorrect=incorrect, mechanism=mechanism, checked_outputs=n, wb_type=alarms["ERROR[XREG_WB_TYPE]"],
                xreg=xreg_errors, vreg=vector_errors, vreg_lanes=len(bad) * vector_errors, store=store_errors,
                checker_failed=totals["failed"], path=str(wd.relative_to(wd.parents[2])),
                log_sha256=digest(wd/"sim.log"), counters_sha256=digest(wd/"metrics.jsonl"),
                elf_sha256=digest(wd/"kernel.riscv"), result_sha256=digest(wd/"result.bin"))


def summarize(rows):
    unique = {(r["operation"],r["form"],r["cache"],r["predecessor"],r["lhs"],r["rhs"]) for r in rows}
    fields = ("checked_outputs","incorrect_outputs","incorrect","wb_type","xreg","vreg","vreg_lanes","store","checker_failed")
    return dict(runs=len(rows), distinct_inputs=len(unique), totals={key:sum(r[key] for r in rows) for key in fields},
                errors=Counter(r["mechanism"] for r in rows if r["incorrect"]),
                direct=sum(r["xreg"]+r["vreg"] for r in rows),
                type_alarm_with_correct_output=sum(int(bool(r["wb_type"])) for r in rows if not r["incorrect"]))


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("--until", choices=REVISIONS, default="r15")
    p.add_argument("--verify", action="store_true")
    p.add_argument("--jobs", type=int, default=6)
    args = p.parse_args()
    root = args.archive.resolve()
    prefix = root / f"arithmetic-{args.until}"
    data = {}
    records = []
    originals = {}
    for version in REVISIONS[:REVISIONS.index(args.until)+1]:
        if version == "table":
            for cache in BACKENDS:
                manifest = EXP / "build-logs/mul-high-20261215/table" / cache / "inputs.json"
                validate_sources(json.loads(manifest.read_text()))
        data[version] = {}
        items = []
        for category, suffix in CATEGORIES.items():
            items.extend((version,job) for job in jobs(root/(version+suffix), category))
        with ThreadPoolExecutor(args.jobs) as pool:
            rows = list(pool.map(inspect, items))
        for r in rows:
            key = (r["group"],r["idx"],r["operation"],r["form"],r["cache"])
            if version == "r13":
                assert key not in originals
                originals[key] = r
            else:
                assert r["elf_sha256"] == originals[key]["elf_sha256"]
                if version == "table":
                    assert r["result_sha256"] == originals[key]["result_sha256"]
                else:
                    assert r["incorrect"] == 0 and r["checker_failed"] == 0, r["path"]
        records.extend(rows)
        data[version] = {group:summarize([r for r in rows if r["group"]==group]) for group in CATEGORIES}
        data[version]["all"] = summarize(rows)
        print(version, data[version]["all"], flush=True)
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=records[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    for file, content in ((prefix.with_suffix(".csv"),out.getvalue()),
                          (prefix.with_suffix(".json"), json.dumps(data, indent=2)+"\n")):
        if args.verify:
            assert file.read_text() == content, file
        else:
            with file.open("x") as fp:
                fp.write(content)


if __name__ == "__main__":
    main()
