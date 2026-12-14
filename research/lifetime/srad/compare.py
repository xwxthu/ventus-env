#!/usr/bin/env python3
"""Align the last SRAD WG 60, warp 3 spill by software identity and compare all words."""
import argparse
import json
from pathlib import Path
import re

from wave_decode import analyze, digest, verify_reproduction
from trace import scan

if not __debug__:
    raise RuntimeError("Run without -O")

PCS = ("800021e8", "80002230", "80002244")
RETIRE = re.compile(rb"@(\d+) GVM retire: sm_id: (\d+), hardware_warp_id: (\d+), software_wg_id: 60, "
                    rb"software_warp_id: 3, dispatch_id: (\d+), pc: 0x(800021e8|80002230|80002244),")
ADDRESS = 0x9040c980


def dynamic_occurrence(log):
    instructions = []
    with log.open("rb") as rows:
        for index, line in enumerate(rows, 1):
            if b"software_wg_id: 60, software_warp_id: 3," in line and (m := RETIRE.search(line)):
                tick, sm, slot, dispatch = map(int, m.groups()[:4])
                instructions.append(dict(line=index, time=tick, sm=sm, slot=slot, dispatch=dispatch, pc=m[5].decode()))
    assert tuple(x["pc"] for x in instructions) == PCS * 3
    return instructions[-3:]


def one(events, event, opcode):
    item, = [x for x in events if x["event"] == event and x["opcode"] == opcode]
    return item


def check(root, revision, folder):
    directory = root / folder
    log_key = {"r10": "candidate", "r11": "r11", "r12": "r12"}[revision]
    log = directory / "wave/logs" / f"{log_key}-10086/srad_1_1_64.log"
    handshakes = analyze(directory, ADDRESS)
    if revision == "r10":
        verify_reproduction(handshakes, root / "withcache-gvm/logs/rtlsim-with-cache-gvm/srad_1_1_64.log")
    # Serialize tuples as JSON arrays before comparing to the saved trace.
    assert json.loads(json.dumps(handshakes)) == json.loads((directory / "chain.json").read_text())
    ops = dynamic_occurrence(log)
    assert handshakes["start"] < ops[0]["time"] <= ops[-1]["time"] < handshakes["end"]
    events = handshakes["events"]
    accepted, ack = one(events, "in_a", 1), one(events, "in_d", 0)
    lookup, data = one(events, "in_a", 4), one(events, "in_d", 1)
    assert accepted["source"] == ack["source"] and lookup["source"] == data["source"]
    assert ops[0]["time"] <= accepted["time"] < ack["time"] < lookup["time"] < data["time"] <= ops[1]["time"]
    assert accepted["mask"] == "f" * 32
    wrong = [i for i, (w, r) in enumerate(zip(accepted["data"], data["data"], strict=True)) if w != r]
    assert len(wrong) == (31 if revision == "r10" else 0)
    external = [e for e in events if e["event"].startswith("out")]
    result = dict(log=str(log), sha256=digest(log), occurrence=ops, input=accepted["data"], wrong=wrong,
                  write=accepted["time"], ack=ack["time"], read=lookup["time"], returned=data["time"],
                  unmatched_cancels=handshakes["cancel_all_sets"]["unmatched"])
    if revision != "r12":
        put, get, response = (one(events, c, op) for c, op in (("out_a", 0), ("out_a", 4), ("out_d", 1)))
        assert put["data"] == accepted["data"] and response["data"] == data["data"]
        assert get["source"] == response["source"] == 3
        assert put["time"] == 5920060
        assert get["time"] == (5920050 if revision == "r10" else 5920080)
        clear, = [e for e in events if e["event"] == "cancel" and e["time"] == 5920010]
        assert clear["matches"] == [] and clear["mixed"] == [0] and clear["way"] == 2
        result.update(writeback=put["time"], fetch=get["time"], memory_response=response["time"])
    else:
        directory_hits = [e["result"]["hit"] for e in events if e["event"] == "directory"]
        assert directory_hits == [1, 1] and not external and result["unmatched_cancels"] == 0
        result["directory_hits"] = directory_hits
    pairs = scan(log)
    assert pairs["full_pairs"] == 379 and pairs["unmatched"] == 0
    assert len(pairs["different"]) == int(revision == "r10")
    result["pairs"] = pairs["full_pairs"]
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    r = p.parse_args().archive.resolve()
    rows = {mode: check(r, mode, path) for mode, path in (("r10", "srad"), ("r11", "r11"), ("r12", "r12/wg60"))}
    assert rows["r10"]["input"] == rows["r11"]["input"] == rows["r12"]["input"]
    print(json.dumps(rows, indent=2))
