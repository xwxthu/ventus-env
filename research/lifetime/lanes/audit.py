#!/usr/bin/env python3
"""Reconstruct all 65,536 v33 lanes per run, independent of GVM verdicts."""
from pathlib import Path
import argparse
import collections
import csv
import json
import re
import sys

if not __debug__:
    raise RuntimeError("Requires Python assertions")
here = Path(__file__).resolve().parent
exp = here.parents[4] / "experiments"
lab = exp.parent / "fork/ventus-env/research/scripts/loads"
sys.path.insert(0, str(lab))
import endprg
from pair_nn import ERROR, OVERLAP, RTL

LANES = set(range(32))


def trace(log):
    alloc = {}
    owners = {}
    issue = {}
    before = {}
    spill = {}
    reads = {}
    final = {}
    late = {}
    overlap = {}
    alarms = {}
    for i, line in enumerate(log.open(errors="replace"), 1):
        if line.startswith("V33 "):
            _, action, sm, hw, *args = line.split()
            slot = sm, hw
            if action == "ALLOC":
                wg, sw, base, width = args
                owner = wg, sw
                assert width == "32" and owner not in alloc
                owners[slot] = owner
                alloc[owner] = (i, slot, base)
            elif action == "INIT":
                lane, word = args
                k = owners[slot], int(lane)
                assert k not in before
                before[k] = (i, word)
            elif action == "ISSUE":
                tag, pc, inst = args
                assert pc == "80000164" and inst == "7f4020ab" and (slot, tag) not in issue
                issue[slot, tag] = (i, owners[slot])
            elif action == "WB":
                tag, pc, inst, lane, word = args
                current = owners[slot]
                if pc != "80000164":
                    # Check for any other architectural v33 write before the spill.
                    assert current in spill, (i, line)
                    continue
                assert inst == "7f4020ab"
                issued_at, owner = issue[slot, tag]
                k = owner, int(lane)
                assert k not in final
                final[k] = (i, tag, word)
                if owner != current:
                    k = current, int(lane)
                    assert k not in late and issued_at < alloc[current][0] < i
                    late[k] = (i, owner, tag, word)
            else:
                raise ValueError(line)
        elif "lsu." in line and "v 33 " in line and (m := RTL.match(line)):
            sm, hw, pc, rest = m.groups()
            owner = owners[sm, hw]
            if pc == "0x800000bc":
                assert rest.startswith("lsu.w v 33 op 3 mask " + "1" * 32)
                words = {int(l): (d, a) for l, d, a in re.findall(r"\[l(\d+)\]=(\w+)@(\w+)", rest)}
                assert set(words) == LANES and owner not in spill
                spill[owner] = (i, words)
            else:
                assert rest.startswith("lsu.r v 33 op 3")
                addresses = {int(l): a for l, a in re.findall(r"\[l(\d+)\]=(\w+)", rest)}
                assert set(addresses) == LANES and owner not in reads
                reads[owner] = (i, addresses)
        elif "GVM late VReg:" in line:
            sm, hw, wg, sw, tag, nxt, sub = OVERLAP.search(line).groups()
            assert (nxt, sub) not in overlap
            overlap[nxt, sub] = (i, (sm, hw), (wg, sw), tag)
        elif "GVM ERROR" in line or "GVM WARN" in line or "GVM INTERNAL" in line:
            wg, sw, tag, lane, dut, ref = ERROR.search(line).groups()
            k = (wg, sw), int(lane)
            assert k not in alarms
            alarms[k] = (i, tag, dut, ref)
    assert len(alloc) == len(issue) == len(spill) == len(reads) == 2048
    assert len(before) == len(final) == 65536
    assert set(owner for owner, lane in late) == set(overlap) and len(late) == len(overlap) * 32
    rows = []
    for owner, (allocated_at, slot, base) in alloc.items():
        saved_at, words = spill[owner]
        read_at, addrs = reads[owner]
        assert len(set(addrs.values())) == 32
        for lane in sorted(LANES):
            k = owner, lane
            sampled_at, snapshot = before[k]
            restored_at, tag, restored = final[k]
            value, address = words[lane]
            assert allocated_at < sampled_at < saved_at < read_at < restored_at, (owner, lane)
            assert addrs[lane] == address and value == restored, (owner, lane)
            if k in late:
                late_at, old, prev_id, prev_value = late[k]
                notice, slot2, old2, tag2 = overlap[owner]
                assert slot == slot2 and old == old2 and prev_id == tag2
                assert sampled_at < late_at < saved_at
                # A callback can occur in the reallocation cycle. Do not assume
                # it won the physical write port. Retain both possible values.
                assert value in (snapshot, prev_value), (log, owner, lane, old, snapshot, value, prev_value)
                rows.append(dict(sm=slot[0], hw=slot[1], old_group=old[0], old_warp=old[1],
                    new_group=owner[0], new_warp=owner[1], old_base=alloc[old][2], new_base=base,
                    old_id=prev_id, new_id=tag, lane=lane, snapshot=snapshot, address=address, word=value, old_word=prev_value,
                    init_line=sampled_at, notice_line=notice, late_line=late_at, spill_line=saved_at,
                    read_line=read_at, restore_line=restored_at, mismatch_line=alarms.get(k, ("",))[0]))
            else:
                assert snapshot == restored, (owner, lane, snapshot, restored)
            assert (snapshot != restored) == (k in alarms), (owner, lane)
            if k in alarms:
                assert alarms[k][1:] == (tag, restored, snapshot)
    return dict(allocations=len(alloc), lanes=len(before), cross=len(overlap), cross_lanes=len(late),
                changed_base_lanes=sum(r["old_base"] != r["new_base"] for r in rows),
                equal_values=sum(r["snapshot"] == r["old_word"] for r in rows),
                kept_snapshot=sum(r["snapshot"] != r["old_word"] and r["word"] == r["snapshot"] for r in rows),
                picked_late=sum(r["snapshot"] != r["old_word"] and r["word"] == r["old_word"] for r in rows),
                failed_lanes=len(alarms)), rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--csv", type=Path)
    args = p.parse_args()
    out = args.out.resolve()
    endprg.out = out
    plan = json.loads((out / "plan.json").read_text())
    assert len(plan["jobs"]) == 4
    baseline = exp / "runs/core-r9-candidate-20261214"
    prior = json.loads((baseline / "results.json").read_text())["rows"]
    for spec in plan["builds"].values():
        for f, digest in spec["inputs"].items():
            assert endprg.digest(Path(f)) == digest, f
    summary = []
    pairs = []
    for mode, seed, case in plan["jobs"]:
        counts = endprg.check((mode, seed, case))
        assert counts in prior
        log = out / "logs" / f"{mode}-{seed}" / (case + ".log")
        stats, data = trace(log)
        assert stats["cross"] == counts["late"] and stats["failed_lanes"] == counts["lane_failures"]
        summary.append(dict(mode=mode, seed=seed, **stats))
        pairs.extend(dict(mode=mode, seed=seed, **r) for r in data)
    if args.csv:
        with args.csv.open("x", newline="") as f:
            w = csv.DictWriter(f, list(pairs[0]))
            w.writeheader()
            w.writerows(pairs)
    print(json.dumps(summary, indent=2))
