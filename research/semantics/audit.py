#!/usr/bin/env python3
"""Reconstruct all event checks and paired controls from three raw archives."""
import argparse
from collections import Counter, defaultdict
import csv
import io
import json
from pathlib import Path
import re
import struct

import atomic
import retry
from run import BACKENDS, GUARD, HERE, cases, digest, key

BASE = 0x80000000
BARRIER = BASE + 0x64
BAR_OP = 0x0400400B
ALL = (1 << 32) - 1


def require(predicate, context):
    if not predicate:
        raise ValueError(str(context))


def load(p):
    return json.loads(p.read_text())


def parse(log):
    for line in log.splitlines():
        if line.startswith("EV "):
            _, kind, *data = line.split()
            yield kind, tuple(map(int, data))


def replay(events, warps, metrics):
    # Check each instruction against its dynamic reference step. A blocked
    # barrier stays pending. JOIN at the same PC is a separate instruction.
    hw = {}
    issued = defaultdict(list)
    retired = defaultdict(list)
    waiting = set()
    retries = 0
    released = 0
    attempted = set()
    passed = set()
    next_pc = defaultdict(lambda: BASE)
    completed = 0
    for tag, row in events:
        if tag == "CTA":
            wg, w, sm, slot, cta, nt = row
            require(wg == 0 and nt == 32 and (sm, slot) not in hw and cta == 0, row)
            hw[sm, slot] = w
        elif tag == "D":
            sm, slot, pc, op, seq = row
            w = hw[sm, slot]
            require(seq == len(issued[w]) + 1, row)
            issued[w].append((pc, op))
            require(w not in waiting, ("dispatch before release", row))
            if op == BAR_OP:
                require(pc == BARRIER, row)
                waiting.add(w)
        elif tag == "B":
            sm, cta, pc, op, seq = row
            require(waiting == set(range(warps)) and (cta, pc, op) == (0, BARRIER, BAR_OP), row)
            ids = [len(issued[w]) for w in waiting]
            require(len(set(ids)) == warps and seq in ids, row)
            waiting.clear()
            released += 1
        elif tag == "R":
            wg, w, pc, op, nxt = row
            require(wg == 0 and (pc, op) == issued[w][len(retired[w])], row)
            require(next_pc[w] == pc, row)
            next_pc[w] = nxt
            if op == BAR_OP:
                require(released > completed and w not in passed, row)
                attempted.add(w)
                if pc == nxt:
                    require(len(attempted) < warps, row)
                    retries += 1
                    continue
                require(nxt == pc + 4 and len(attempted) == warps, row)
                passed.add(w)
                if len(passed) == warps:
                    completed += 1
                    passed.clear()
                    attempted.clear()
            retired[w].append((pc, op))
        elif tag in ("V", "X"):
            sm, slot, pc, seq, *_ = row
            require(issued[hw[sm, slot]][seq - 1][0] == pc, row)
        else:
            raise ValueError(tag)
    require(len(hw) == warps and set(hw.values()) == set(range(warps)), hw)
    for w in range(warps):
        require(
            next_pc[w] == issued[w][-1][0] and issued[w][-1][1] == 0x400B and issued[w][:-1] == retired[w],
            w,
        )
    total = sum(map(len, retired.values()))
    require(completed == released and not (waiting or attempted or passed), "incomplete generation")
    require(
        total == metrics["totals"]["retired"]
        and retries == metrics["barrier_retries"]
        and total + retries == metrics["ref_executed"],
        metrics,
    )
    return released, issued


def path_valid(paths, k):
    # Path execution order is deliberately not used. The program has no
    # inter-path effects except disjoint lane updates of v3.
    masks = {0x28: ALL ^ ((1 << k) - 1), 0x30: (1 << k) - 1}
    want = {pc: mask for pc, mask in masks.items() if mask}
    return len(paths) == len(want) and dict(paths) == want


def split(events, issued, k, mode, diagnostics):
    fault = {"drop": (0x38, 31), "suppress": (0x30, 0), "leak": (0x28, 0)}.get(mode)
    lanes = defaultdict(dict)
    for tag, row in events:
        if tag != "V":
            continue
        sm, hw, pc, seq, reg, lane, before, after, data = row
        offset = pc - BASE
        require(lane in range(32) and lane not in lanes[seq], row)
        require(after == (before ^ int(fault == (offset, lane))), row)
        lanes[seq][lane] = before
        if offset in (0x28, 0x30, 0x38):
            require(reg == (4 if offset == 0x38 else 3), row)
            if before:
                value = {0x28: lane + 1, 0x30: lane + 2, 0x38: lane + 4 + (lane < k)}[offset]
                require(data == value, row)
    paths = []
    merged = []
    for seq in sorted(lanes):
        require(len(lanes[seq]) == 32, seq)
        mask = sum(bit << lane for lane, bit in lanes[seq].items())
        offset = issued[0][seq - 1][0] - BASE
        if offset in (0x28, 0x30):
            paths.append((offset, mask))
        else:
            require(mask == ALL, offset)
        if offset == 0x38:
            merged.append(seq)
    offsets = [p - BASE for p, op in issued[0]]
    require(len(lanes) == len(paths) + 5 and path_valid(paths, k), paths)
    require(
        merged == [offsets.index(0x38) + 1] and offsets.count(0x34) == (3 if 0 < k < 32 else 1), offsets
    )
    if fault:
        pc, lane = fault
        seq = offsets.index(pc) + 1
        bits = "".join(str(lanes[seq][i]) for i in range(32))
        changed = bits[:lane] + str(1 - int(bits[lane])) + bits[lane + 1 :]
        expected = [
            "GVM ERROR[VREG]",
            f"dispatch_id {seq}, pc 0x{BASE+pc:08x}",
            f"DUT mask: {changed}, REF mask: {bits}",
        ]
        require(all(s in diagnostics[0] for s in expected), diagnostics)
    extra = {}
    if mode == "clean" and len(paths) == 2:
        # Synthetic replay over the projected pair (PC, mask). Keep the union,
        # disjointness and both populations, but exchange lanes 0 and 31.
        reverse = paths[::-1]
        exchange = [(pc, mask ^ 0x80000001) for pc, mask in paths]
        a, b = [mask for pc, mask in exchange]
        require(reverse != paths and path_valid(reverse, k), reverse)
        require(
            a & b == 0
            and a | b == ALL
            and all(x[1].bit_count() == y[1].bit_count() for x, y in zip(paths, exchange))
            and not path_valid(exchange, k),
            exchange,
        )
        extra = dict(reverse_accepted=1, exchange_rejected=1)
    return dict(first=hex(paths[0][0]), joins=offsets.count(0x34), **extra)


def inspect(rtl, config, backend, job):
    seed, case, value, mode = job
    wd = rtl / backend / key(*job)
    warps = value if case == "barrier" else 1
    run = load(wd / "sim.json")
    metrics = load(wd / "metrics.jsonl")
    t = metrics["totals"]
    log = (wd / "sim.log").read_text()
    events = list(parse(log))
    libs = {Path(p).resolve() for p in (wd / "loaded.txt").read_text().splitlines() if p.startswith("/")}
    expected = {
        Path(config["ref"]) / "lib/libgvmref.so",
        Path(config["prefix"]) / "lib/libventus_driver.so",
        Path(config["prefix"]) / "lib/libgvm_driver.so",
    }
    libdir = Path(config["overlay"]) / "lib" if mode == "bare" else wd.parent
    model = (libdir / f"libVentusGVM-{BACKENDS[backend][1]}.so").resolve()
    require(
        {p.resolve() for p in expected}.issubset(libs)
        and {p for p in libs if p.name.startswith("libVentusGVM")} == {model},
        wd,
    )
    require(
        run["cmd"][-1] == str(warps)
        and run["env"]["VENTUS_VERILATOR_SEED"] == str(seed)
        and run["env"]["VENTUS_BACKEND"] == metrics["backend"] == backend,
        wd,
    )
    require(digest(wd / "kernel.riscv") == digest(rtl / (case + ".riscv")), wd)
    words = [value] + [GUARD] * 63
    require((wd / "input.bin").read_bytes() == struct.pack("<64I", *words), wd)
    row = dict(
        backend=backend,
        seed=seed,
        case=case,
        value=value,
        mode=mode,
        rc=run["rc"],
        tracked=t["tracked"],
        retired=t["retired"],
        compared=t["compared"],
        failed=t["failed"],
        pending=t["pending"],
        ref_steps=metrics["ref_executed"],
        retries=metrics["barrier_retries"],
    )
    if case == "atomic":
        require(
            run["rc"] != 0 and metrics["event"] == "process_exit" and not (wd / "result.bin").exists(), wd
        )
        require(
            re.search(r"UNDEFINED INSTRUCTION .*PC 0x80000018: 0x006523af", log)
            and [r[2:] for t, r in events if t == "D"][-1] == (BASE + 0x18, 0x006523AF, 7),
            wd,
        )
        return dict(**row, result="undefined")
    fault = mode not in ("clean", "bare")
    diag = [s for s in log.splitlines() if re.search("GVM (ERROR|WARN|INTERNAL error)", s)]
    require(run["rc"] == 0 and len(diag) == int(fault) and metrics["event"] == "finish", wd)
    require(
        t["tracked"] == t["retired"] == metrics["dispatch_events"] - warps
        and t["pics"] == t["compared"] == t["passed"] + t["failed"]
        and t["failed"] == int(fault),
        wd,
    )
    require(
        metrics["endprg"] == metrics["drain_completed"] == warps
        and not any(
            metrics[name]
            for name in (
                "pc_mismatches",
                "store_failed",
                "store_pending",
                "store_protocol_errors",
                "drain_pending",
                "no_warp",
                "duplicate_dispatch",
            )
        )
        and not (t["pending"] or t["unknown"]),
        wd,
    )
    if case == "split":
        words[32:] = [i + 4 + int(i < value) for i in range(32)]
    else:
        for g in range(4):
            for w in range(warps):
                words[32 + 8 * g + w] = 127 + 8 * g + (w + 1) % warps
        require(
            metrics["store_compared"] == 8 * warps and metrics["barrier_retries"] == 4 * (warps - 1), wd
        )
    require((wd / "result.bin").read_bytes() == struct.pack("<64I", *words), wd)
    if mode == "bare":
        clean = load(rtl / backend / key(seed, case, value, "clean") / "metrics.jsonl")
        require({**clean, "pid": metrics["pid"]} == metrics and not events, wd)
    else:
        releases, issued = replay(events, warps, metrics)
        require(releases == (4 if case == "barrier" else 0), wd)
        if case == "split":
            row.update(split(events, issued, value, mode, diag))
        else:
            row.update(releases=releases, arrivals=warps * releases)
    return dict(**row, result="mask_mismatch" if fault else "clean")


def csv_text(rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(key for row in rows for key in row)))
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def tables(rtl, barriers, amo):
    """TeX row bodies, generated exclusively from audited measurements."""

    def line(*values):
        return "    " + " & ".join(map(str, values)) + " " + chr(92) * 2 + "\n"

    split_rows = []
    for label, mode in (
        ("原库", "bare"),
        ("仅采集", "clean"),
        ("跳转路径漏写", "suppress"),
        ("顺序路径多写", "leak"),
        ("重汇合后漏写", "drop"),
    ):
        group = [r for r in rtl if r["case"] == "split" and r["mode"] == mode]
        split_rows.append(
            line(
                label,
                len({r["value"] for r in group}),
                len(group),
                sum(r["failed"] for r in group),
                sum(r["pending"] for r in group),
            )
        )
    retry_rows = []
    for w in (2, 4, 8):
        group = [r for r in barriers if r["warps"] == w]
        count = Counter(r["mode"] for r in group)
        eager = sum(r["premature"] for r in group if r["mode"] == "eager")
        guarded = sum(r["premature"] for r in group if r["mode"] == "guard")
        retry_rows.append(line(w, count["phase"], count["eager"], eager, count["guard"], guarded))
    amo_rows = []
    for label, mode in (("不同位权", "bits"), ("相抵更新", "ties")):
        group = [r for r in amo if r["mode"] == mode]
        clean = [r for r in group if r["probe"] == "clean"]
        changed = [r for r in group if r["probe"] == "exchange" and r["changed"]]
        amo_rows.append(
            line(
                label,
                len(clean),
                sum(1 - r["fixed"] for r in clean),
                sum(r["count"] > 1 for r in clean),
                len(changed),
                sum(r["count"] > 0 for r in changed),
            )
        )
    return {k: "".join(v) for k, v in (("split", split_rows), ("retry", retry_rows), ("atomic", amo_rows))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("rtl", "atomic", "retry", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument(
        "--check", action="store_true", help="Read-only reproduction, including raw checksums"
    )
    parser.add_argument(
        "--chapter", type=Path, help="Check the three generated row blocks in a local TeX source"
    )
    args = parser.parse_args()
    rtl, amo, ret, out = (p.resolve() for p in (args.rtl, args.atomic, args.retry, args.out))
    if not args.check:
        out.mkdir(parents=True)

    def emit(filename, content):
        path = out / filename
        if args.check:
            require(path.read_bytes() == content.encode(), path)
        else:
            path.write_bytes(content.encode())

    for base in (rtl, amo, ret):
        for p, d in load(base / "sources.json").items():
            require(digest(Path(p)) == d, p)
    config = load(rtl / "config.json")
    require(config["plan"] == [list(item) for item in cases()], "unexpected plan")
    rows = []
    for backend in BACKENDS:
        for job in cases():
            try:
                rows.append(inspect(rtl, config, backend, job))
            except Exception as exc:
                raise RuntimeError(f"{backend} {job}") from exc
    emit("rtl.csv", csv_text(rows))
    a = atomic.analyze(amo)
    require((amo / "orders.csv").read_bytes() == csv_text(a).encode(), "atomic summary")
    b = retry.analyze(ret, rtl)
    require(load(ret / "summary.json") == b, "barrier summary")
    emit("retry.csv", csv_text(b))
    body = tables(rows, b, a)
    for label, block in body.items():
        emit(label + "-rows.tex", block)
        if args.chapter:
            require(args.chapter.read_text().count(block) == 1, "Unexpected thesis rows: " + label)

    s = {}
    s["rtl"] = Counter(f"{r['case']}.{r['mode']}" for r in rows)
    s["rtl"]["total"] = len(rows)
    s["rtl"]["faults"] = sum(r["failed"] for r in rows)
    for k in ("releases", "arrivals", "reverse_accepted", "exchange_rejected"):
        s["rtl"][k] = sum(r.get(k, 0) for r in rows)
    s["rtl"]["retries_observed"] = sum(r["retries"] for r in rows if r["mode"] == "clean")
    s["rtl"]["first"] = Counter(r["first"] for r in rows if r.get("reverse_accepted"))
    s["retry"] = Counter(f"{r['warps']}.{r['mode']}" for r in b)
    s["retry"]["zero_early"] = sum(r["last_value"] == 0 for r in b)
    for mode in atomic.MODES:
        clean = [r for r in a if r["mode"] == mode and r["probe"] == "clean"]
        s[mode] = dict(
            legal_orders=Counter(r["count"] for r in clean),
            fixed_reject=sum(1 - r["fixed"] for r in clean),
            probe=Counter(
                f"{r['probe']}.{r['verdict']}.changed{r['changed']}" for r in a if r["mode"] == mode
            ),
        )
    summary = json.dumps(s, indent=2, sort_keys=True) + "\n"
    emit("summary.json", summary)
    paths = [p for base in (rtl, amo, ret) for p in sorted(base.rglob("*")) if p.is_file()]
    paths.append(HERE / "audit.py")
    emit("raw.sha256", "".join(f"{digest(p)}  {p}\n" for p in paths))
    print(summary)


if __name__ == "__main__":
    main()
