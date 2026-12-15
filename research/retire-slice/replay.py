"""Replay existing evidence offline. No compilation, simulation or model inference."""
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import csv
import json

from retire_slice import attach, compare, legacy, slice_error


SRAD = "srad-readback-20261214"
NN = "core-r9-nn-20261214/logs"
CASES = {
    "srad": f"{SRAD}/paired/R10/sim.log",
    "cap32": f"{SRAD}/analysis/tests/cap32/R10/sim.log",
    "nn": f"{NN}/gvm-with-cache-1/nn_64k.log",
    "nn_no_cache": f"{NN}/gvm-no-cache-1/nn_64k.log",
    "c3_untimed": "alu-1214/C3/gvm.log",
}
EXTERNAL = {
    "srad": f"{SRAD}/analysis/evidence/failed.csv",
    "cap32": f"{SRAD}/analysis/tests/cap32/trace.json",
    "nn": "core-r10-20261214/lanes/paired.csv",
}


def baseline(path, groups):
    """Replay the unmodified slicer from each group's exact 128-entry prefix."""
    at = {g["events"][0]["line"]: g for g in groups}
    window = deque(maxlen=128)
    with TemporaryDirectory() as folder, path.open("rb") as src:
        cut = Path(folder) / "window.log"
        for line, raw in enumerate(src, 1):
            if not at:
                break
            if b"GVM retire:" in raw:
                window.append(raw)
            if line not in at:
                continue
            group = at.pop(line)
            cut.write_bytes(b"".join(window) + raw)
            result = legacy.slice_error(cut)
            assert int(result["identity"]["dispatch_id"]) == group["first_print"]
            group["legacy_matches"] = result["retirement_matches"]
            group["legacy_context"] = [int(legacy.identity(msg)["dispatch_id"])
                                       for msg in result.get("nearby_in_warp", [])]
    assert not at


def cross_check(name, groups, file):
    """Match the published per-instruction table, load analysis or per-lane trace."""
    if name == "srad":
        with file.open() as src:
            expected = {(int(r["dispatch"]), r["pc"], int(r["first_line"]),
                         int(r["lane"])+int(r["mask"])) for r in csv.DictReader(src)}
        assert {(r["dispatch"], r["pc"], r["line"], r["rows"])
                for g in groups for r in g["events"]} == expected
        assert len(expected) == 225
    elif name == "cap32":
        refs = json.loads(file.read_text())["reload"]
        for field, source in (("first_retire", "first_in_program_order"),
                              ("first_print", "first_in_log_order")):
            ref = refs[source]
            group = groups[0]
            row, = [r for r in group["events"] if r["dispatch"] == group[field]]
            # cap_trace.py reports offsets. check.py:pcstr adds the device image base.
            assert (group["wg"], row["dispatch"], int(row["pc"], 16), row["line"]) == (
                ref["group"], ref["dispatch"], 0x80000000 + ref["pc"], ref["line"])
    elif name == "nn":
        with file.open() as src:
            expected = Counter((int(r["sm"]), int(r["hw"]), int(r["new_group"]),
                                int(r["new_warp"]), int(r["new_id"]))
                               for r in csv.DictReader(src) if r["mode"] == "original"
                               and r["seed"] == "10086" and r["mismatch_line"])
        assert {(g["sm"], g["slot"], g["wg"], g["warp"], r["dispatch"]): r["rows"]
                for g in groups for r in g["events"]} == expected
        assert len(expected) == 8


def investigate(root, name):
    path = root / CASES[name]
    report = compare(path)
    first = slice_error(path)
    enriched = attach(first, report)
    groups = report["groups"]
    if name == "c3_untimed":
        assert not groups and first["identity"]["dispatch_id"] == "5"
        assert enriched["retirement_group"] == dict(first_retire=None, unknown=["missing_time"])
    elif name == "nn_no_cache":
        assert not groups and not report["unassigned"] and enriched is None
    else:
        assert groups and not report["unassigned"] and not any(g["unknown"] for g in groups)
        # With non-wrapping counters, dispatch order independently checks retirement-log order.
        assert all(g["first_retire"] == min(e["dispatch"] for e in g["events"]) for g in groups)
        assert enriched["retirement_group"]["first_print"] == int(first["identity"]["dispatch_id"])
        baseline(path, groups)
        assert groups[0]["legacy_context"] == [int(legacy.identity(s)["dispatch_id"])
                                              for s in first.get("nearby_in_warp", [])]
        check = root / EXTERNAL[name]
        cross_check(name, groups, check)
        report["cross_check"] = dict(path=EXTERNAL[name], sha256=sha256(check.read_bytes()).hexdigest())
    rows = sum(e["rows"] for g in groups for e in g["events"]) + len(report["unassigned"])
    report.update(log=CASES[name], first=first)
    stats = dict(rows=rows, instructions=sum(len(g["events"]) for g in groups), groups=len(groups),
                 multiple=sum(len(g["events"]) > 1 for g in groups),
                 changed=sum(g["first_print"] != g["first_retire"] for g in groups),
                 outside_old_context=sum(g["first_retire"] not in g["legacy_context"] for g in groups),
                 non_unique_old=sum(g["legacy_matches"] != 1 for g in groups),
                 unassigned=len(report["unassigned"]))
    return report, stats


def replay(runs, output, verify):
    if not verify:
        output.mkdir(parents=True, exist_ok=False)

    def save(filename, obj):
        data = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode()
        path = output / filename
        if verify:
            if data != path.read_bytes():
                raise ValueError(f"changed result: {filename}")
        else:
            with path.open("xb") as fp:
                fp.write(data)

    summary = {}
    with ProcessPoolExecutor(max_workers=3) as pool:
        jobs = {name: pool.submit(investigate, runs, name) for name in CASES}
        for name, job in jobs.items():
            report, summary[name] = job.result()
            save(name + ".json", report)
            print(name, summary[name])
    save("summary.json", summary)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run with Python assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verify", action="store_true", help="compare existing results without rewriting")
    options = parser.parse_args()
    replay(options.runs, options.output, options.verify)
