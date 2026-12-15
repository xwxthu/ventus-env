"""Order GVM discrepancies only within one timestamp and one bound warp."""
from collections import Counter, defaultdict, deque
from hashlib import sha256
from pathlib import Path
import argparse
import json
import re
import sys

# Call the unchanged implementation for legacy packets, including the 128-line window.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gvm-harness"))
try:
    import harness as legacy
finally:
    sys.path.pop(0)


FIELDS = ("sm_id", "hardware_warp_id", "software_wg_id", "software_warp_id",
          "dispatch_id", "pc", "insn")
STAMP = re.compile(rb"\[RTL\s+\w+\]@(\d+)\s")
BLOCK = re.compile(rb"\bblock(\d+)\s+dispatched to GPU \(kernel(\d+)\b")
GROUP = re.compile(rb"\bsoftware_wg_id[:= ]+(\d+)\b")
REGISTER = re.compile(rb"GVM ERROR\[(?:XREG|VREG)\]:.*?\bmismatch\b")


def stamp(raw):
    found = STAMP.search(raw)
    return int(found[1]) if found else None


def identity(line):
    """Require exactly one value for each field, including the hardware-slot alias."""
    pairs = [("hardware_warp_id" if k == "hw_warp_id" else k, v)
             for k, v in legacy.ID.findall(line)]
    if Counter(k for k, _ in pairs) != Counter(FIELDS):
        return None
    meta = dict(pairs)
    return tuple(int(meta[k], 16 if meta[k].lower().startswith("0x") else 10) for k in FIELDS)


def observations(path):
    """Find all groups before looking up retirements. Keep line numbers and byte offsets."""
    groups = defaultdict(dict)
    launches = defaultdict(list)
    problems = []
    digest = sha256()
    offset = 0
    with path.open("rb") as src:
        for lineno, raw in enumerate(src, 1):
            pos, offset = offset, offset + len(raw)
            digest.update(raw)
            if b"dispatched to GPU" in raw:
                owner = BLOCK.search(raw)
                if owner:
                    launches[int(owner[1])].append((lineno, int(owner[2])))
            if b"GVM ERROR" not in raw and b"GVM INTERNAL error" not in raw:
                continue
            line = raw.decode(errors="replace").strip()
            if not legacy.EVENT.search(line):
                continue
            t, key = stamp(raw), identity(line)
            if t is None or key is None or not REGISTER.search(raw):
                reason = ("missing_time" if t is None else "incomplete_identity" if key is None
                          else "unsupported_diagnostic")
                problems.append(dict(line=lineno, time=t, reason=reason))
                continue
            group = groups[t, *key[:4]]
            record = group.setdefault(key, dict(line=lineno, offset=pos, rows=0,
                                                diagnostic=line[line.index("GVM "):]))
            record["rows"] += 1
    return groups, launches, problems, digest.hexdigest()


def match(path, groups, launches):
    """Index only warps with diagnostics. Never compare dispatch numbers across slots."""
    wanted = {key[2:5] for items in groups.values() for key in items}
    warps = {key[:2] for key in wanted}
    workgroups = {wg for wg, _ in warps}
    history = defaultdict(lambda: deque(maxlen=5))
    matches = defaultdict(list)
    conflicts = defaultdict(set)
    bindings = {}
    for _, sm, slot, wg, warp_id in groups:
        warp = (wg, warp_id)
        if bindings.setdefault(warp, (sm, slot)) != (sm, slot):
            conflicts[warp].add("inconsistent_binding")
    offset = 0
    with path.open("rb") as src:
        for lineno, raw in enumerate(src, 1):
            pos, offset = offset, offset + len(raw)
            if b"GVM retire:" not in raw:
                continue
            wg = GROUP.search(raw)
            if wg and int(wg[1]) not in workgroups:
                continue
            text = raw.decode(errors="replace").strip()
            key = identity(text)
            t = stamp(raw)
            if key is None:
                for warp in warps:
                    if not wg or warp[0] == int(wg[1]):
                        conflicts[warp].add("incomplete_retirement")
                continue
            warp = key[2:4]
            if warp not in warps:
                continue
            owner = launches[warp[0]]
            if len(owner) != 1 or owner[0][0] >= lineno:
                conflicts[warp].add("ambiguous_launch")
            if bindings.setdefault(warp, key[:2]) != key[:2]:
                conflicts[warp].add("inconsistent_binding")
            recent = history[warp]
            recent.append(text.partition("GVM retire:")[2].strip())
            if key[2:5] in wanted:
                matches[key[2:5]].append((key, dict(line=lineno, time=t, offset=pos,
                                                   context=list(recent))))
    return matches, conflicts


def group_result(scope, items, launches, matches, conflicts, blocked):
    t, sm, slot, wg, warp = scope
    owner = launches[wg]
    reasons = set(conflicts[wg, warp])
    if len(owner) != 1:
        reasons.add("ambiguous_launch")
    if t in blocked or None in blocked:
        reasons.add("unassigned_diagnostic")
    rows = []
    for key, note in items.items():
        hits = matches[key[2:5]]
        row = dict(note, dispatch=key[4], pc=hex(key[5]), insn=f"0x{key[6]:08x}")
        if len(hits) != 1:
            reasons.add("ambiguous_retirement" if hits else "missing_retirement")
        else:
            seen, retirement = hits[0]
            if seen != key:
                reasons.add("identity_conflict")
            if (retirement["time"] is None or retirement["time"] > t or
                    retirement["line"] >= note["line"]):
                reasons.add("invalid_retirement_time")
            row["retire"] = retirement
        rows.append(row)
    winner = None
    if not reasons:
        ordered = sorted(rows, key=lambda r: r["retire"]["line"])
        for a, b in zip(ordered, ordered[1:]):
            if (a["dispatch"] >= b["dispatch"] or a["retire"]["time"] > b["retire"]["time"]):
                reasons.add("inconsistent_order")
        if not reasons:
            winner = ordered[0]["dispatch"]
    return dict(time=t, kernel=owner[0][1] if len(owner) == 1 else None,
                sm=sm, slot=slot, wg=wg, warp=warp, first_print=rows[0]["dispatch"],
                first_retire=winner,
                unknown=sorted(reasons), events=rows)


def compare(path):
    """Complete-log analysis. Groups are stored in first-appearance order, not ranked."""
    path = Path(path)
    before = path.stat()
    groups, launches, problems, digest = observations(path)
    matches, conflicts = match(path, groups, launches) if groups else ({}, {})
    after = path.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError("log changed during analysis")
    blocked = {p["time"] for p in problems}
    results = [group_result(scope, items, launches, matches, conflicts, blocked)
               for scope, items in groups.items()]
    return dict(sha256=digest, groups=results, unassigned=problems)


def slice_error(path, *, retirement=False):
    """Default output is the original packet. Optionally attach the first line's group only."""
    first = legacy.slice_error(Path(path))
    if first is None or not retirement:
        return first
    return attach(first, compare(path))


def attach(first, report):
    """Attach only a scope matching the original first diagnostic's exact byte offset."""
    if first is None:
        return None
    groups = report["groups"]
    if groups and groups[0]["events"][0]["offset"] == first["offset"]:
        return dict(first, retirement_group=groups[0])
    reason = report["unassigned"][0]["reason"] if report["unassigned"] else "unassigned"
    return dict(first, retirement_group=dict(first_retire=None, unknown=[reason]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--all", action="store_true", help="all timestamp/warp groups")
    args = parser.parse_args()
    result = compare(args.log) if args.all else slice_error(args.log, retirement=True)
    print(json.dumps(result, indent=2, ensure_ascii=False))
