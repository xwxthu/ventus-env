#!/usr/bin/env python3
"""Replay single-word AMOADD.W observations, preserving per-warp order only."""
import argparse
import csv
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import permutations
import json
import os
from pathlib import Path
import resource
import shutil

from run import HERE, digest, launch, save

MASK = 0xFFFFFFFF
INITIAL = 0xFFFFFFF0
ADDRESS = 0x90000000
MODES = ("bits", "ties")


@dataclass(frozen=True)
class Update:
    warp: int
    index: int
    operand: int
    old: int
    writes: int
    address: int
    size: int
    new: int


def orders():
    # Lexicographic ordering is only for arranging runs and the fixed-order control.
    yield from sorted(set("".join(s) for s in permutations("001122")))


def delta(mode, w, i):
    return 1 << (w + 3 * i) if mode == "bits" else (1, MASK)[i]


def classify(events, final, mode):
    """Return (verdict, # legal serializations) ignoring callback order.

    An unavailable event is inconclusive. An observed event must be uniquely
    identified, have its predicted operand, and report one full word at ADDRESS.
    For addition, all paths reaching a vector of consumed counts have the same
    accumulated value. Memoization bounds states by 3^3 for this workload.
    """
    table = {}
    for e in events:
        k = e.warp, e.index
        if k in table or e.warp not in range(3) or e.index not in range(2):
            return "invalid", 0
        if e.operand != delta(mode, *k) or e.writes not in (-1, 1):
            return "invalid", 0
        if e.writes == 1 and (e.address != ADDRESS or e.size != 4):
            return "invalid", 0
        table[k] = e
    if len(table) != 6 or any(e.writes == -1 for e in events) or final is None:
        return "unknown", None

    @lru_cache(None)
    def visit(counts, value):
        if counts == (2, 2, 2):
            return int(value == final)
        total = 0
        for w, i in enumerate(counts):
            if i == 2:
                continue
            e = table[w, i]
            if e.old == value and e.new == ((value + e.operand) & MASK):
                succ = list(counts)
                succ[w] += 1
                total += visit(tuple(succ), e.new)
        return total

    n = visit((0, 0, 0), INITIAL)
    return ("consistent" if n else "invalid"), n


def expected(mode, order):
    """Direct replay, independent of the search. Used as an exhaustive oracle."""
    state = INITIAL
    indices = [0] * 3
    rows = []
    for w in map(int, order):
        i = indices[w]
        change = delta(mode, w, i)
        result = (state + change) & MASK
        rows.append(Update(w, i, change, state, 1, ADDRESS, 4, result))
        state = result
        indices[w] += 1
    return rows, state


def simulate(out, ref, prefix):
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    out.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VENTUS_", "GVM_", "LD_", "SEM_"))}
    env.update(
        VENTUS_SPIKE_LOG="0", LD_LIBRARY_PATH=os.pathsep.join(map(str, (ref / "lib", prefix / "lib")))
    )
    sources = [
        HERE / file for file in ("orders.cc", "orders.S", "../ref-index/index.ld", "run.py", "atomic.py")
    ]
    sources.extend(
        [
            ref / "lib/libgvmref.so",
            HERE.parents[1] / "spike/gvmref/gvmref_interface.h",
            prefix / "bin/clang",
        ]
    )
    save(out / "sources.json", {str(p): digest(p) for p in sources})
    save(out / "config.json", dict(modes=MODES, schedules=list(orders()), initial=INITIAL, address=ADDRESS))
    launch(
        out,
        [
            "c++",
            "-std=c++20",
            "-O2",
            "-UNDEBUG",
            f"-I{HERE.parents[1]/'spike/gvmref'}",
            HERE / "orders.cc",
            f"-L{ref/'lib'}",
            "-lgvmref",
            "-o",
            "orders",
        ],
        env,
        "build",
    )
    for mode in MODES:
        base = out / mode
        base.mkdir()
        flags = ["-DTIES"] if mode == "ties" else []
        launch(
            base,
            [
                prefix / "bin/clang",
                "-target",
                "riscv32",
                "-mcpu=ventus-gpgpu",
                "-nostdlib",
                *flags,
                HERE / "orders.S",
                "-Wl,-T," + str(HERE / "../ref-index/index.ld"),
                "-o",
                "orders.riscv",
            ],
            env,
            "kernel",
        )
        launch(base, [prefix / "bin/llvm-objdump", "-d", "orders.riscv"], env, "dump")
        for order in orders():
            wd = base / order
            wd.mkdir()
            shutil.copyfile(base / "orders.riscv", wd / "orders.riscv")
            launch(wd, [out / "orders", order], env, "ref")


def read(wd):
    if json.loads((wd / "ref.json").read_text())["rc"] != 0 or digest(wd / "orders.riscv") != digest(
        wd.parent / "orders.riscv"
    ):
        raise ValueError(wd)
    updates = []
    final = []
    for line in (wd / "ref.log").read_text().splitlines():
        if line.startswith("AMO "):
            updates.append(Update(*map(int, line.split()[1:])))
        elif line.startswith("LW "):
            final.append(tuple(map(int, line.split()[1:])))
    if len(final) != 3 or [w for w, val in final] != list(range(3)) or len({val for w, val in final}) != 1:
        raise ValueError(f"Missing or inconsistent readback: {wd}")
    return updates, final[0][1]


def signature(events):
    return tuple(sorted(events, key=lambda e: (e.warp, e.index)))


def probes(events, final):
    yield "clean", None, events, final
    yield "final", None, events, final ^ 1
    for i, e in enumerate(events):
        index = f"{e.warp}.{e.index}"
        for field in ("old", "new", "address"):
            bit = 4 if field == "address" else 1
            other = replace(e, **{field: getattr(e, field) ^ bit})
            yield field, index, events[:i] + [other] + events[i + 1 :], final
        yield "unavailable", index, events[:i] + [replace(e, writes=-1)] + events[i + 1 :], final
        yield "duplicate", index, events + [e], final
    # Exchange all *measurements* of one pair of equal-operation first updates,
    # keeping the operation identity and input fixed. Some results are still legal.
    a, b = next(i for i, e in enumerate(events) if e.warp == 0 and not e.index), next(
        i for i, e in enumerate(events) if e.warp == 1 and not e.index
    )
    other = events.copy()
    for i, j in ((a, b), (b, a)):
        other[i] = replace(events[i], old=events[j].old, new=events[j].new)
    yield "exchange", None, other, final


def analyze(out):
    result = []
    for mode in MODES:
        universe = {}
        for order in orders():
            events, value = expected(mode, order)
            universe.setdefault((signature(events), value), []).append(order)
        fixed = signature(expected(mode, "001122")[0])
        for order in orders():
            events, final = read(out / mode / order)
            if (events, final) != expected(mode, order):
                raise ValueError(f"Unexpected Spike run {mode} {order}")
            for kind, index, perturbed, value in probes(events, final):
                verdict, count = classify(perturbed, value, mode)
                match = universe.get((signature(perturbed), value), [])
                truth = (
                    ("unknown", None)
                    if kind == "unavailable"
                    else ("consistent" if match else "invalid", len(match))
                )
                if (verdict, count) != truth:
                    raise ValueError((mode, order, kind, index, verdict, count, truth))
                result.append(
                    dict(
                        mode=mode,
                        order=order,
                        probe=kind,
                        index=index,
                        verdict=verdict,
                        count=count,
                        fixed=int(signature(perturbed) == fixed and value == final),
                        terminal=int(value == final),
                        changed=int((perturbed, value) != (events, final)),
                        witness=match[0] if match else "",
                    )
                )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ("prefix", "ref", "out"):
        parser.add_argument("--" + opt, type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    simulate(out, args.ref.resolve(), args.prefix.resolve())
    rows = analyze(out)
    with (out / "orders.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    print("runs", 2 * len(list(orders())), "observations", len(rows))
