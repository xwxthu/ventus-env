#!/usr/bin/env python3
"""Reconcile every heartwall mutation and diagnosis against unmodified hardware and retirement traces."""
import argparse
from collections import Counter
import csv
import io
import json
from pathlib import Path
import re

from heartwall import CASE, ORIGINAL, MODES, CPUS, sha, regression

WB = re.compile(rb"^sm +(\d+) warp +(\d+) 0x800004e0 0xf4412003 x +(\d+) +([0-9a-fA-F]+)")
RETIRE = re.compile(rb"GVM retire: sm_id: (\d+), hardware_warp_id: (\d+), software_wg_id: (\d+), "
                    rb"software_warp_id: (\d+), dispatch_id: (\d+), pc: 0x800004e0, insn: 0xf4412003 LW")
ERROR = re.compile(rb"GVM ERROR\[XREG\]: insn result mismatch sm_id (\d+), hardware_warp_id (\d+), "
                   rb"software_wg_id (\d+), software_warp_id (\d+), dispatch_id (\d+), pc 0x800004e0, "
                   rb"insn 0xf4412003, insn_type XREG, DUT reg_idx: (\d+), REF reg_idx: (\d+), "
                   rb"DUT rd: 0x(\w+), REF rd: 0x(\w+)")


def traces(path):
    retired, writes, alarms = [], [], {}
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            if b"0xf4412003" not in line:
                continue
            if m := WB.match(line):
                writes.append((int(m[1]), int(m[2]), int(m[3]), int(m[4], 16)))
            elif m := RETIRE.search(line):
                retired.append(tuple(map(int, m.groups())))
            elif m := ERROR.search(line):
                key = tuple(map(int, m.groups()[:5]))
                assert key not in alarms, key
                alarms[key] = (int(m[6]), int(m[7]), int(m[8], 16), int(m[9], 16), number)
    return retired, writes, alarms


def compare(out, cache, version):
    label = f"{version}-{cache}"
    wd = out / label
    path = out / "logs" / label / f"{CASE}.log"
    reference = out.parent / f"{cache}-gvm/logs" / f"rtlsim-{MODES[cache]}-gvm" / path.name
    plan = json.loads((wd / "inputs.json").read_text())
    assert plan["affinity"] == CPUS[cache]
    for file, digest in plan["hashes"].items():
        assert sha(Path(file)) == digest, file
    assert json.loads((wd / "status.json").read_text()) == [0, "ok"]
    run = regression.parse(path)
    assert run["result"] == "ok" and run["rc"] == "0"
    baseline = ORIGINAL / ("gvm-" + MODES[cache]) / "pairs.csv"
    targets = {}
    with baseline.open() as stream:
        for r in csv.DictReader(stream):
            key = tuple(int(r[k]) for k in ("sm", "hw_warp", "wg", "sw_warp", "dispatch"))
            assert key not in targets
            assert r["dut_rd"] == r["ref_rd"] == "32" and r["dut"] == r["ref"] and r["match"] == "1"
            targets[key] = int(r["ref"], 16)
    retired, writes, alarms = traces(path)
    assert traces(reference) == (retired, writes, {}), label
    assert len(writes) == len(retired) == len(targets) == 408 and set(retired) == set(targets)
    events = {}
    for event in (wd / "trace.txt").read_text().splitlines():
        sm, warp, dispatch, mode, rd, value, sent, data, cpu = event.split()
        key = int(sm), int(warp), int(dispatch)
        assert key not in events and int(cpu) in CPUS[cache]
        events[key] = int(mode), int(rd), int(value, 16), int(sent), int(data, 16)
    assert len(events) == len(targets)
    assert Counter(writes) == Counter((a,b,rd,v) for (a,b,_), (_,rd,v,_,_) in events.items())
    rows = []
    for key in retired:
        sm, warp, wg, sw, dispatch = key
        mode, rd, val, sent, data = events[sm, warp, dispatch]
        assert mode == wg % 3 and rd == 32 and val == targets[key]
        assert sent == (0 if mode == 2 else 32)
        assert data == val ^ (0x80000000 if mode == 1 else 0)
        flagged = key in alarms
        assert flagged == (version == "r13" and mode != 0), (label, key)
        if flagged:
            assert alarms[key][:4] == (sent, 32, data, val)
        rows.append(dict(version=version, cache=cache, sm=sm, hw_warp=warp, dispatch=dispatch, wg=wg, sw_warp=sw,
                         mode=("normal", "data", "index")[mode], dut_dest=rd, dut_value=f"{val:08x}",
                         sent_dest=sent, sent_value=f"{data:08x}", ref_dest=32, ref_value=f"{targets[key]:08x}",
                         flagged=int(flagged), alarm_line=alarms[key][-1] if flagged else ""))
    assert len(alarms) == sum(r["flagged"] for r in rows)
    assert run["alarms"] == ({"ERROR[XREG]":len(alarms)} if alarms else {})
    expected = json.loads(reference.with_suffix(".jsonl").read_text())
    actual = json.loads(path.with_suffix(".jsonl").read_text())
    for bucket in (expected["by_opcode"]["3"], expected["totals"]):
        if version == "r12":
            for name in ("pics", "compared", "passed"):
                bucket[name] -= 408
            for name in ("skipped", "skipped_x0"):
                bucket[name] += 408
        else:
            bucket["passed"] -= len(alarms)
            bucket["failed"] += len(alarms)
    expected.pop("pid")
    actual.pop("pid")
    assert actual == expected, (path, [k for k in actual if actual[k] != expected[k]])
    summary = dict(eligible=len(rows), groups=len({r["wg"] for r in rows}), mode=Counter(r["mode"] for r in rows),
                   detected=Counter(r["mode"] for r in rows if r["flagged"]), host=run["result"],
                   coverage=sha(path.with_suffix(".jsonl")), trace=sha(wd/"trace.txt"), log=run["sha256"],
                   reference=sha(reference), target_overlay=sha(baseline))
    return summary, rows


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    out = args.root.resolve() / "heartwall"
    rows = []
    report = {}
    for cache in MODES:
        for version in ("r12", "r13"):
            result, tests = compare(out, cache, version)
            report[f"{version}-{cache}"] = result
            rows.extend(tests)
    text = json.dumps(report, indent=2) + "\n"
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    for name, content in (("summary.json", text), ("pairs.csv", buffer.getvalue())):
        if args.verify:
            assert (out/name).read_text() == content
        else:
            with (out/name).open("x") as fh:
                fh.write(content)
    print(text)


if __name__ == "__main__":
    main()
