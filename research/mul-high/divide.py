#!/usr/bin/env python3
"""Exercise the scalar DIV/REM operations with the same loader as the multiplier trials."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
from pathlib import Path
import resource
import sys

import measure as bench
from measure import MASK, signed

OPS = ("div", "divu", "rem", "remu")
PAIRS = ((17, 3), (-17, 3), (17, -3), (-17, -3), (0, 5), (-1, 1), (-2147483648, -1),
         (-2147483648, 3), (2147483647, -1), (0, 0), (19, 0), (-19, 0), (-2147483648, 0))


def expected(op, a, b):
    as_int = (lambda x:x & MASK) if op.endswith("u") else signed
    x, y = as_int(a), as_int(b)
    # Signed RV32 division rounds toward zero. Wrapping the final quotient
    # also implements INT_MIN / -1. Remainder is zero in that case.
    if y == 0:
        return (x & MASK) if op.startswith("rem") else MASK
    quotient = (abs(x) // abs(y)) * (-1 if (x < 0) != (y < 0) else 1)
    return ((x - y * quotient) if op.startswith("rem") else quotient) & MASK


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--nocache", type=Path, default=bench.BASE)
    parser.add_argument("--withcache", type=Path, default=bench.BASE)
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    root = args.root.resolve()
    libs = {cache:getattr(args, cache).resolve() for cache in bench.BACKENDS}
    bench.OPS, bench.PAIRS, bench.FORMS, bench.expected = OPS, PAIRS, ("scalar",), expected
    jobs = list(product(range(len(PAIRS)), OPS, bench.FORMS, bench.BACKENDS))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    bench.prepare(root, libs, jobs, PAIRS)
    (root / "division.json").write_text(json.dumps({str(Path(__file__).resolve()):bench.digest(Path(__file__))}))
    with ThreadPoolExecutor(args.jobs) as pool:
        ok = list(pool.map(lambda key:bench.run_case(root, libs, key), jobs))
    sys.exit(int(not all(ok)))
