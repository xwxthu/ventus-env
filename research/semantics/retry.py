#!/usr/bin/env python3
"""Probe repeated static barrier PCs with the actual Spike stepping API."""
import argparse
import itertools
import json
import os
from pathlib import Path
import resource
import shutil

from run import HERE, digest, launch, save


def plans():
    for w in (2, 4, 8):
        ids = "01234567"[:w]
        orders = (
            [ids[i:] + ids[:i] for i in range(w)]
            if w == 8
            else ["".join(p) for p in itertools.permutations(ids)]
        )
        for order in orders:
            yield order, w - 1, "phase"
            for done in range(w - 1):
                for mode in ("eager", "guard"):
                    yield order, done, mode


def name(order, done, mode):
    return f"{order}-{done}-{mode}"


def simulate(out, ref, rtl):
    out.mkdir(parents=True)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VENTUS_", "GVM_", "LD_", "SEM_"))}
    env.update(VENTUS_SPIKE_LOG="0", LD_LIBRARY_PATH=str(ref / "lib"))
    sources = [
        HERE / "retry.cc",
        HERE / "run.py",
        HERE / "retry.py",
        rtl / "barrier.riscv",
        ref / "lib/libgvmref.so",
        HERE.parents[1] / "spike/gvmref/gvmref_interface.h",
    ]
    save(out / "sources.json", {str(p): digest(p) for p in sources})
    save(out / "config.json", list(plans()))
    launch(
        out,
        [
            "c++",
            "-std=c++20",
            "-O2",
            "-UNDEBUG",
            f"-I{HERE.parents[1]/'spike/gvmref'}",
            HERE / "retry.cc",
            f"-L{ref/'lib'}",
            "-lgvmref",
            "-o",
            "retry",
        ],
        env,
        "build",
    )
    for order, done, mode in plans():
        wd = out / name(order, done, mode)
        wd.mkdir()
        shutil.copyfile(rtl / "barrier.riscv", wd / "kernel.riscv")
        launch(wd, [out / "retry", order, done, mode], env, "ref")


def read(wd):
    record = json.loads((wd / "ref.json").read_text())
    if record["rc"] or name(record["cmd"][1], int(record["cmd"][2]), record["cmd"][3]) != wd.name:
        raise ValueError(wd)
    events = []
    for line in (wd / "ref.log").read_text().splitlines():
        if line.startswith(("TRY ", "OFFER ", "HOLD ", "READ ")):
            tag, *args = line.split()
            events.append((tag, *map(int, args)))
    return events


def analyze(out, rtl):
    results = []
    for order, done, mode in plans():
        wd = out / name(order, done, mode)
        events = read(wd)
        if digest(wd / "kernel.riscv") != digest(rtl / "barrier.riscv"):
            raise ValueError(wd)
        # Reconstruct each generation independently, predicting each response
        # except the final response of the intentionally premature schedule.
        w = len(order)
        ptr = 0
        barrier = 0x80000064
        normal = 0

        def expect(*item):
            nonlocal ptr
            if item != events[ptr]:
                raise ValueError((wd, ptr, item, events[ptr]))
            ptr += 1

        def arrive(warp, gen, count):
            nonlocal normal
            passed = count == w
            expect("TRY", warp, gen, count, barrier, barrier + 4 * passed)
            if passed:
                expect("READ", warp, gen, 127 + 8 * gen + (warp + 1) % w)
                normal += 1

        premature = False
        readback = None
        ids = list(map(int, order))
        for gen in range(4):
            if gen == 1 and mode == "guard":
                ids = [ids[-1], *ids[:-1]]
            for i, warp in enumerate(ids):
                arrive(warp, gen, i + 1)
            for i, warp in enumerate(ids[:-1]):
                if not gen and i == done:
                    fast = ids[-1]
                    expect("OFFER", fast, 1, 0, i)
                    if mode == "guard":
                        expect("HOLD", fast, 1)
                    else:
                        expect("TRY", fast, 1, 1, barrier, barrier + 4)
                        readback = events[ptr][-1]
                        expect("READ", fast, 1, readback)
                        if readback == 135 + (fast + 1) % w:
                            raise ValueError("Early read unexpectedly matched")
                        premature = True
                        break
                arrive(warp, gen, w)
            if premature:
                break
        if ptr != len(events) or premature != (mode == "eager") or (not premature and normal != 4 * w):
            raise ValueError(wd)
        results.append(
            dict(
                order=order,
                warps=w,
                prior_retries=done,
                mode=mode,
                correct_reads=normal,
                premature=int(premature),
                last_value=readback,
                wanted=135 + (int(order[-1]) + 1) % w if premature else None,
            )
        )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ("out", "ref", "rtl"):
        parser.add_argument("--" + opt, type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    simulate(out, args.ref.resolve(), args.rtl.resolve())
    rows = analyze(out, args.rtl.resolve())
    save(out / "summary.json", rows)
    print("runs", len(rows), "early", sum(r["premature"] for r in rows))
