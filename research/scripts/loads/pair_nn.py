#!/usr/bin/env python3
"""Compare full nn_64k diagnostics and reconstruct the register lifetime.

The absolute no-error test in nn_late.py must still fail on a dirty baseline.
This supplementary check isolates the one extra lane failure and preserves
every original diagnostic. Inputs are independent server-local archives.
"""
import argparse
import collections
import json
from pathlib import Path
import re

ALLOC = re.compile(r"NN_ALLOC sm=(\d+) hw=(\d+) wg=(\d+) sw=(\d+) base=(\d+)")
INIT = re.compile(r"NN_INIT sm=(\d+) hw=(\d+) v=33 lane=0 data=([\da-f]+)")
OVERLAP = re.compile(r"GVM late VReg: sm_id=(\d+) hw_warp=(\d+) old_wg=(\d+) old_warp=(\d+) id=(\d+) pc=0x80000164 new_wg=(\d+) new_warp=(\d+)")
RTL = re.compile(r"sm\s+(\d+) warp (\d+) (0x80000(?:164|0bc)) \w+ (.+)")
ERROR = re.compile(r"software_wg_id (\d+), software_warp_id (\d+), dispatch_id (\d+), pc 0x80000164, insn 0x7f4020ab, vreg_idx 33, vec_element_idx (\d+), DUT value: 0x(\w+), REF value: 0x(\w+)")
LOG = "logs/gvm-with-cache/nn_64k.log"


def read(base, flip, initial):
    assert json.loads((base / "runner.json").read_text()) == {"rc": 0, "tag": "ok"}
    s = json.loads((base / "metrics.jsonl").read_text())
    assert s["drain_started"] == s["drain_completed"] == s["endprg"] == 2048
    assert s["late_vreg_expected"] == s["late_vreg_received"] == s["overlap_reuses"]
    t = s["totals"]
    assert t["tracked"] == t["retired"] and t["pics"] == t["compared"] == t["passed"] + t["failed"]
    alloc, addr, init, old, events, failures, markers = {}, {}, {}, {}, {}, [], []
    with (base / LOG).open(errors="replace") as stream:
        for lineno, line in enumerate(stream, 1):
            if "GVM ERROR" in line or "GVM INTERNAL" in line or "GVM WARN" in line:
                match = ERROR.search(line)
                assert match and "GVM ERROR[VREG]" in line, line
                failures.append((lineno, match.groups()))
            if "NN_LATE" in line:
                assert f"site=0/0/223 v=33 lane=11 before=00000000 after=0000000{flip}" in line
                markers.append(lineno)
            if match := OVERLAP.search(line):
                sm, hw, wg, sw, dispatch, nxt, sub = match.groups()
                key = (nxt, sub)
                assert key not in events
                row = events[key] = dict(line=lineno, sm=sm, hw=hw, old_group=wg, old_warp=sw,
                    successor=nxt, successor_warp=sub, dispatch=dispatch)
                if initial:
                    assert alloc[sm, hw] == key
                    row.update(old_base=addr[wg, sw], new_base=addr[key], snapshot=init[key])
                    old[sm, hw] = row
            if not initial:
                continue
            if match := ALLOC.match(line):
                sm, hw, wg, sw, vbase = match.groups()
                alloc[sm, hw] = (wg, sw)
                addr[wg, sw] = int(vbase)
            if match := INIT.match(line):
                sm, hw, data = match.groups()
                init[alloc[sm, hw]] = data
            if "v 33" not in line or not (match := RTL.match(line)):
                continue
            sm, hw, pc, payload = match.groups()
            if (sm, hw) not in old:
                continue
            row = old[sm, hw]
            if payload.startswith("v 33 ") and pc == "0x80000164":
                if "late_word" not in row:
                    row.update(late_line=lineno, late_word=payload.split()[-1])
                else:
                    row.update(restore_line=lineno, restored=payload.split()[-1])
                    del old[sm, hw]
            elif payload.startswith("lsu.w v 33 ") and pc == "0x800000bc":
                data, address = re.search(r"\[l0\]=(\w+)@(\w+)", payload).groups()
                row.update(spill_line=lineno, spilled=data, spill_addr=address)
            elif payload.startswith("lsu.r v 33 ") and pc == "0x80000164" and "late_word" in row:
                row.update(load_line=lineno, load_addr=re.search(r"\[l0\]=(\w+)", payload)[1])
    assert len(events) == s["overlap_reuses"] and len(markers) == 1
    assert events["5", "1"]["line"] < markers[0]
    assert len(failures) == s["vreg_failed_lanes"]
    assert len(set(x[:3] for i, x in failures)) == t["failed"]
    if flip:
        assert failures[0][0] > markers[0] and failures[0][1] == ("8", "0", "223", "11", "00000001", "00000000")
    if initial:
        assert len(alloc) and len(init) == len(addr) == 2048
        by_warp = collections.defaultdict(dict)
        for lineno, (wg, sw, dispatch, lane, dut, ref) in failures:
            assert (wg, sw) in events, (wg, sw)
            by_warp[wg, sw][lane] = (lineno, dispatch, dut, ref)
        for key, row in events.items():
            row["failed_lanes"] = len(by_warp[key])
            assert row["late_line"] < row["spill_line"] < row["load_line"] < row["restore_line"]
            assert row["load_addr"] == row["spill_addr"]
            assert row["late_word"] == row["spilled"] == row["restored"]
            if row["failed_lanes"]:
                lineno, dispatch, dut, ref = by_warp[key]["0"]
                assert row["failed_lanes"] == 32 and row["snapshot"] == ref and row["restored"] == dut
                row.update(error_line=lineno, error_id=dispatch)
            else:
                assert row["snapshot"] == row["restored"]
    return [x for _, x in failures], list(events.values()), t, s["vreg_failed_lanes"]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires asserts")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("control", type=Path)
    p.add_argument("perturbed", type=Path)
    p.add_argument("initial", type=Path)
    args = p.parse_args()
    clean, ev, counts, lanes = read(args.control, 0, False)
    fault, ev2, counts2, lanes2 = read(args.perturbed, 1, False)
    overlap, timeline, counts3, lanes3 = read(args.initial, 0, True)
    assert clean == fault[1:] == overlap and counts == counts3 and lanes == lanes3
    assert [{k: v for k, v in row.items() if k != "line"} for row in ev] == [
            {k: v for k, v in row.items() if k != "line"} for row in ev2]
    assert counts["compared"] == counts2["compared"] and counts["failed"] + 1 == counts2["failed"]
    print(json.dumps(dict(absolute_test="failed", compared=counts["compared"], original=counts["failed"],
        original_lanes=lanes, perturbed=counts2["failed"], perturbed_lanes=lanes2, extra=fault[0],
        overlaps=len(ev), changed_base=sum(e["old_base"] != e["new_base"] for e in timeline),
        timeline=timeline), indent=2))
