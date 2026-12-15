#!/usr/bin/env python3
"""Exercise maximum division count and history-sensitive signed overflow in scalar/VV/VX forms."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
from pathlib import Path
import resource
import sys

import measure as bench
from divide import OPS, expected

# Reuse values with different predecessor quotients. The vector forms
# place the same operation in every lane so the execution order is defined.
PAIRS = ((-2147483648, 1), (-2147483647, 1), (-1, 1), (2147483647, 1), (-1, 2),
         (-2147483648, -1), (-2147483648, -1), (-2147483648, -1),
         (-1, 0), (0, 0), (-17, 3), (-17, -3), (3, -17), (17, -3))
BASE_ASM = bench.asm


def program(op, form):
    # One kernel contains a bypassing zero-quotient operation followed by
    # overflow. Alternate kernels run an ordinary nonzero quotient first.
    prior, op = op.split("_")
    source = BASE_ASM(op, form)
    if prior == "plain":
        return source
    if form == "scalar":
        marker = f"  {op} t3,t1,t2"
        value = 0 if prior == "zero" else 3
        return source.replace(marker, f"  li t4,{value}\n  div t5,t4,t2\n" + marker)
    marker = f"  v{op}.{form} v3"
    value = 0 if prior == "zero" else 3
    return source.replace(marker, f"  li t4,{value}\n  vmv.v.x v5,t4\n  vdiv.vx v6,v5,t2\n" + marker)


def target(op, a, b):
    return expected(op.split("_")[1], a, b)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("--nocache", type=Path, default=bench.BASE)
    p.add_argument("--withcache", type=Path, default=bench.BASE)
    p.add_argument("--jobs", type=int, default=3)
    args = p.parse_args()
    root = args.root.resolve()
    libs = {cache:getattr(args,cache).resolve() for cache in bench.BACKENDS}
    prior = ["plain"] * len(PAIRS)
    prior[5:8] = ["zero", "nonzero", "plain"]
    bench.OPS = tuple(f"{m}_{op}" for m in ("zero", "nonzero", "plain") for op in OPS)
    bench.PAIRS, bench.expected, bench.asm = PAIRS, target, program
    jobs = [(idx, f"{prior[idx]}_{op}", form, cache) for idx,op,form,cache in
            product((5, 6, 7, 0, 1, 2, 3, 4, *range(8, len(PAIRS))), OPS, bench.FORMS, bench.BACKENDS)]
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    bench.prepare(root, libs, jobs, PAIRS)
    (root / "division.json").write_text(json.dumps({str(p):bench.digest(p) for p in [Path(__file__).resolve(),
                                                         bench.HERE / "divide.py"]}))
    with ThreadPoolExecutor(args.jobs) as pool:
        ok = list(pool.map(lambda key:bench.run_case(root, libs, key), jobs))
    sys.exit(int(not all(ok)))
