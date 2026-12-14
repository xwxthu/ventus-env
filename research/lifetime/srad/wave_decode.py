#!/usr/bin/env python3
"""Decode fired L2 transfers and reservation state from filter.cc output.

Each sample is the settled low clock phase immediately before the rising
edge. This configuration has one L2 slice, 32 sets and 128 bytes per line.
SourceD and directory references are taken from the same scheduler.
"""
import argparse
import collections
import hashlib
import json
from pathlib import Path

PREFIX = ".TOP.GPGPU_SimTop.gpgpu.GPU.Scheduler"
SCOPES = {PREFIX: "scheduler", PREFIX + ".directory": "directory", PREFIX + ".sourceD": "sourceD"}


def iter_wave(folder):
    names = collections.defaultdict(list)
    with (folder / "signals.tsv").open() as signals:
        for line in signals:
            ref, scope, name = line.split()
            if scope in SCOPES:
                names[ref].append((SCOPES[scope], name))
    state = collections.defaultdict(dict)
    tick = None
    with (folder / "cache.vcd").open() as data:
        for row in data:
            if row[0] == "#":
                if tick is not None and state["scheduler"]["clock"] == 0:
                    yield tick, state
                tick = int(row[1:])
            else:
                if row[0] == "b":
                    word, ref = row[1:].split()
                elif row[0] in "01xz":
                    word, ref = row[0], row[1:].strip()
                else:
                    continue
                if ref in names:
                    number = int(word, 2) if set(word) <= {"0", "1"} else None
                    for scope, name in names[ref]:
                        state[scope][name] = number
    if tick is not None and state["scheduler"]["clock"] == 0:
        yield tick, state


def fired(signals, port):
    # SinkD hardwires d.ready to true. The emitted Scheduler removes that port.
    ready = True if port == "io_out_d" else signals[port + "_ready"]
    return signals[port + "_valid"] and ready


def vector(number, width=32):
    return [i for i in range(width) if (number >> i) & 1]


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def analyze(folder, addr):
    if addr & 127:
        raise ValueError("Expected a 128-byte line address")
    set_id, tag = (addr >> 7) & 31, addr >> 12
    events, observed, pending_responses = [], [], {}
    clears = collections.Counter()
    samples = 0
    for tick, state in iter_wave(folder):
        s, d, src = (state[x] for x in ("scheduler", "directory", "sourceD"))
        if samples == 0:
            start = tick
        elif tick != end + 10:
            raise ValueError(f"Nonuniform sample at {tick}")
        end = tick
        samples += 1
        if s["reset"]:
            raise ValueError("Wave window includes reset")
        evict = [i for i in range(32) if s[f"evictReadPending_{i}"]]
        mixed = [i for i in range(32) if s[f"mixedVec_{i}"]]
        match = vector(s["tagMatches"])
        stamp = dict(time=tick, reserved=vector(d[f"reservation_{set_id}"], 16),
                     evict_pending=evict, selected=vector(s["mshr_selectOH"]), owners=vector(s["mshr_ownedOH"]))
        result = {k: d["io_result_bits_" + k] for k in ("opcode", "tag", "set", "hit", "dirty", "way",
                                                        "victim_tag", "flush", "source")}
        if d["io_resv_clear_valid"]:
            bad = any(i not in match for i in mixed)
            clears["total"] += 1
            clears["unmatched"] += int(bad)
            clears["unaccepted"] += int(not fired(d, "io_result"))
            if d["io_resv_clear_bits_set"] == set_id:
                events.append(dict(**stamp, event="cancel", result=result, matches=match, mixed=mixed,
                                   way=d["io_resv_clear_bits_way"], accepted=bool(fired(d, "io_result"))))
        if fired(d, "io_result") and result["set"] == set_id:
            if result["tag"] == tag or (result["dirty"] and result["victim_tag"] == tag):
                events.append(dict(**stamp, event="directory", result=result, matches=match))
        if src["io_evict_read_done_valid"] and src["io_evict_read_done_bits_set"] == set_id:
            events.append(dict(**stamp, event="eviction_queued", way=src["io_evict_read_done_bits_way"]))
        for channel in ("in_a", "in_d", "out_a", "out_d"):
            p = "io_" + channel
            if not fired(s, p):
                continue
            prefix = p + "_bits_"
            key = s[prefix + "source"]
            op = s[prefix + "opcode"]
            if channel == "out_d":
                # Get and Put use different source namespaces. Distinguish
                # AccessAck from AccessAckData in addition to the source ID.
                if not pending_responses.pop((key, op), False):
                    continue
            elif s[prefix + "address"] != addr:
                continue
            if channel == "out_a":
                pending_responses[(key, int(op == 4))] = True
            row = dict(**stamp, event=channel, source=key, opcode=op)
            if channel in ("in_a", "out_a"):
                row["mask"] = f"{s[prefix+'mask']:032x}"
            if op != 4 and (channel.endswith("_a") or op == 1):
                row["data"] = [f"{(s[prefix+'data'] >> (32*i)) & 0xffffffff:08x}" for i in range(32)]
            observed.append((tick, channel, key, op))
            events.append(row)
    if not samples:
        raise ValueError("Empty wave window")
    files = {k: digest(folder / k) for k in ("wave.fst", "signals.tsv", "cache.vcd")}
    return dict(address=hex(addr), start=start, end=end, samples=samples, set=set_id, tag=tag, hashes=files,
                cancel_all_sets=clears, target_transfers=observed, events=events)


def verify_reproduction(report, log):
    """Cross-check the observed R10 seed 10086 chain against all 32 LSU words."""
    from trace import scan
    diagnostic, = scan(log)["different"]
    if diagnostic["addr"][0] != report["address"][2:] or not diagnostic["matches_previous"]:
        raise ValueError("Wrong LSU observation")
    by_key = {(r["time"], r["event"]): r for r in report["events"]}
    store = by_key[5919620, "in_a"]
    accepted = by_key[5919650, "in_d"]
    before = by_key[5919980, "directory"]
    clear = by_key[5920010, "cancel"]
    lookup = by_key[5920030, "in_a"]
    miss = by_key[5920040, "directory"]
    read = by_key[5920050, "out_a"]
    wb = by_key[5920060, "out_a"]
    response = by_key[5920120, "out_d"]
    returned = by_key[5920180, "in_d"]
    conditions = dict(
        store=store["opcode"] == 1 and store["source"] == accepted["source"] and accepted["opcode"] == 0,
        full=store["mask"] == wb["mask"] == "f" * 32,
        victim=before["result"]["dirty"] and before["result"]["victim_tag"] == report["tag"],
        spurious=clear["matches"] == [] and clear["mixed"] == [0] and clear["accepted"]
                 and clear["result"]["set"] != report["set"] and clear["result"]["opcode"] == 1,
        released=before["result"]["way"] == clear["way"] == 2 and 2 in clear["reserved"]
                 and 2 not in miss["reserved"] and not miss["result"]["hit"],
        pending=read["selected"] == [3] and 0 in read["evict_pending"] and 0 in wb["evict_pending"],
        read=lookup["opcode"] == read["opcode"] == 4 and read["source"] == response["source"]
             and returned["source"] == lookup["source"] and wb["opcode"] == 0,
        store_data=store["data"] == wb["data"] == list(diagnostic["data"]),
        stale=response["data"] == returned["data"] == list(diagnostic["returned"])
              == list(diagnostic["previous"][1]) and len(diagnostic["wrong"]) == 31,
        no_intervening_write=not any(c == "in_a" and op < 2 and 5919620 < t < 5920180
                                   for t, c, _, op in report["target_transfers"]),
    )
    if not all(conditions.values()):
        raise ValueError([k for k, v in conditions.items() if not v])
    report["cross_checks"] = conditions
    report["log_sha256"] = digest(log)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--address", type=lambda x: int(x, 0), default=0x9040c980)
    p.add_argument("--r10-log", type=Path)
    a = p.parse_args()
    report = analyze(a.folder, a.address)
    if a.r10_log:
        verify_reproduction(report, a.r10_log)
    print(json.dumps(report, indent=2))
