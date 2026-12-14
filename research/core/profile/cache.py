#!/usr/bin/env python3
"""Randomized paired verification of the R7 trace disassembly cache."""
import argparse
import json
import os
from pathlib import Path
import random
import re
import resource
import sys

from analyze import estimate, METRICS
from run import ROOT, build, cpu_topology, expected_libs, facts, now, process, sha, write


def checked(condition, detail):
    if not condition:
        raise ValueError(detail)


def verify(out):
    plan = json.loads((out/"plan.json").read_text())
    traces, coverage, cycles, groups = set(), set(), set(), []
    for name, value in plan["digests"].items():
        checked(sha(out/name) == value, name)
    for i, order in enumerate(plan["order"]):
        group = {}
        for j, bit in enumerate(order):
            wd = out/f"{i:02d}-{j}-{bit}"
            row = json.loads((wd/"record.json").read_text())
            checked(row["rc"] == 0, wd)
            detail = facts(wd, "on", plan)
            checked(detail["ok"], (wd, detail["problems"]))
            trace = [r.split("GVM retire: ")[1] for r in (wd/"sim.log").read_text().splitlines() if "GVM retire: " in r]
            traces.add(tuple(trace))
            cycles.add(detail["active_cycles"])
            counts = json.loads((wd/"coverage.jsonl").read_text())
            checked(counts["disasm_cache"] == bool(bit) and counts["drain_enabled"] and counts["store_enabled"], wd)
            checked(counts["drain_pending"] == counts["vreg_failed_lanes"] == 0, wd)
            hits, scans = counts["disasm_hits"], counts["disasm_scans"]
            checked(hits + scans == len(trace) and bool(hits) == bool(bit), wd)
            coverage.add(json.dumps({k:v for k,v in counts.items() if k != "pid" and not k.startswith("disasm_")}, sort_keys=True))
            group[bit] = dict(**row, hits=hits, scans=scans)
        if i:
            groups.append(group)
    checked(len(traces) == len(coverage) == len(cycles) == 1, "retirement, coverage or clock mismatch")
    return dict(rounds=plan["rounds"], pairs=len(groups), active_cycles=next(iter(cycles)),
                coverage=json.loads(next(iter(coverage)))["totals"],
                scans_off=sorted({g[0]["scans"] for g in groups}),
                scans_on=sorted({g[1]["scans"] for g in groups}),
                hits_on=sorted({g[1]["hits"] for g in groups}),
                on_over_off={k:estimate([g[1][k]/g[0][k] for g in groups]) for k in METRICS})


def run(args):
    out = args.out
    os.sched_setaffinity(0, set(args.cpus))
    os.nice(max(0,13-os.nice(0)))
    resource.setrlimit(resource.RLIMIT_CORE, (0,0))
    out.mkdir()
    libs = expected_libs("on", args.prefix, args.overlay)
    ref = args.ref/"lib/libgvmref.so"
    libs = sorted([str(ref.resolve()) if p.endswith("/libgvmref.so") else p for p in libs])
    order = [[0,1], [1,0]] * 6
    random.Random(args.seed).shuffle(order)
    order.insert(0,[0,1])
    build(args)
    plan = dict(start=now(), argv=sys.argv, cpus=args.cpus, topology=cpu_topology(args.cpus), load=os.getloadavg(),
                seed=args.seed, order=order, rounds=args.rounds, libraries={"on":libs},
                hashes={p:sha(Path(p)) for p in libs},
                sources={name:sha(ROOT/name) for name in ("run.py","analyze.py","cache.py","work.S","loader.cc")},
                digests={name:sha(out/name) for name in ("loader","kernel.riscv","input.bin","expected.bin","kernel.dump")})
    write(out/"plan.json", plan)
    for i, order in enumerate(plan["order"]):
        for j, bit in enumerate(order):
            wd = out/f"{i:02d}-{j}-{bit}"
            wd.mkdir()
            for name in ("kernel.riscv","input.bin"):
                (wd/name).symlink_to("../"+name)
            env = dict(VENTUS_GVM_DISASM_CACHE=str(bit), VENTUS_GVM_DRAIN="1", VENTUS_GVM_STORE="1",
                       LD_LIBRARY_PATH=os.pathsep.join(str(path/"lib") for path in (args.overlay,args.ref,args.prefix)))
            row = process("on", wd, args, settings=env)
            write(wd/"record.json",row)
            checked(row["rc"] == 0 and facts(wd, "on", plan)["ok"], wd)
            print(wd.name, row["wall_s"], flush=True)
    checked(all(sha(Path(p)) == value for p,value in plan["hashes"].items()), "libraries changed")
    write(out/"summary.json", verify(out))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--prefix", type=Path)
    parser.add_argument("--overlay", type=Path)
    parser.add_argument("--ref", type=Path)
    parser.add_argument("--cpus")
    parser.add_argument("--rounds", type=int, default=512)
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--seed", type=int, default=10086)
    args = parser.parse_args()
    args.out = args.out.resolve()
    if args.verify:
        result = verify(args.out)
        checked(result == json.loads((args.out/"summary.json").read_text()), "summary mismatch")
        print(json.dumps(result, indent=2))
    else:
        if not all((args.prefix,args.overlay,args.ref,args.cpus)) or not 1 <= args.rounds <= 2047:
            parser.error("Supply --prefix --overlay --ref --cpus and 1 to 2047 rounds")
        args.cpus = sorted(map(int,args.cpus.split(",")))
        args.prefix,args.overlay,args.ref = (p.resolve() for p in (args.prefix,args.overlay,args.ref))
        run(args)
