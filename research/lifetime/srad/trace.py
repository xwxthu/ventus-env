#!/usr/bin/env python3
"""Independent same-warp check for a repeated spill/load pair in SRAD kernel 4.

Count only full-lane pairs with an identical vector of byte addresses.
A separate targeted review tests all observed intervening LSU requests.
"""
import argparse
import collections
import json
from pathlib import Path
import re

if not __debug__:
    raise RuntimeError("Requires Python assertions")
SLOT = re.compile(r"sm\s+(\d+) warp (\d+) (0x800021e8 0xe820282b|0x80002230 0x690020ab) (.+)")
STORE = re.compile(r"\[l(\d+)\]=([a-f0-9]{8})@([a-f0-9]{8})")
LOAD = re.compile(r"\[l(\d+)\]=([a-f0-9]{8})")
lanes = set(range(32))


def scan(path):
    pending, prior, latest, different, available = {}, {}, {}, [], {}
    count = 0
    excluded = collections.Counter()
    active = False
    with path.open() as fp:
        for i, line in enumerate(fp, 1):
            if "kernel 4 srad_kernel activate" in line:
                active = True
            elif "kernel 5 srad2_kernel activate" in line:
                active = False
                break
            if not active or not (match := SLOT.match(line)):
                continue
            sm, hw, inst, detail = match.groups()
            key = sm, hw
            if detail.startswith("lsu.w v "):
                if key in pending:
                    excluded["replaced"] += 1
                words = {int(n): (v, a) for n, v, a in STORE.findall(detail)}
                if not (set(words) == lanes and "mask " + "1"*32 in detail):
                    excluded["partial"] += 1
                    pending.pop(key, None)
                    continue
                addresses = tuple(words[n][1] for n in range(32))
                values = tuple(words[n][0] for n in range(32))
                pending[key] = dict(store=i, addr=addresses, data=values, preceding=latest.get(addresses))
                latest[addresses] = (i, values)
            elif detail == "lsu.w finish":
                if key in pending:
                    pending[key]["ack"] = i
            elif detail.startswith("lsu.r v "):
                addresses = {int(n): a for n, a in LOAD.findall(detail)}
                if key not in pending or set(addresses) != lanes:
                    excluded["no full store"] += 1
                    continue
                cur = pending[key]
                if cur["addr"] != tuple(addresses[n] for n in range(32)):
                    excluded["address"] += 1
                    pending.pop(key)
                else:
                    cur["read"] = i
            elif detail.startswith("v "):
                cur = pending.pop(key, None)
                if not cur or not cur.get("read") or not (" " + "1"*32 + " " in detail):
                    excluded["no full pair"] += 1
                    continue
                assert detail.split()[1] == "1"
                count += 1
                rd = tuple(detail.split()[-32:][::-1])
                if rd != cur["data"]:
                    prev = cur.pop("preceding")
                    wrong = [j for j in range(32) if rd[j] != cur["data"][j]]
                    different.append(dict(sm=sm, hw=hw, **cur, wb=i, returned=rd, wrong=wrong,
                                          matches_previous=prev is not None and rd == prev[1], previous=prev))
    assert not active and count > 0
    return dict(log=str(path), full_pairs=count, excluded=excluded, unmatched=len(pending), different=different)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("logs", nargs="+", type=Path)
    args = p.parse_args()
    print(json.dumps([scan(path) for path in args.logs], indent=2))
