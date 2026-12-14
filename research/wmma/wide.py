"""Exercise every LLVM MMA form with non-overlapping register windows in Spike.

The 8-register output includes all unused guard words. Only NaN payloads and
signs are ignored, never finite outputs, infinity signs, or signed zeros.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import itertools
import math
import os
from pathlib import Path
import random
import re
import struct
import sys

from experiment import ROOT, LAYOUTS, TYPES, command, save, sha
from oracle import convert, flatten, fp32, pack

SEED = 120864
CASES = ("random", "rounding", "special")
GUARD = 0x41234567


def generate(m, n, la, lb, ab, cd, case):
    k = 8 if ab == "tf32" else 16
    a = [[0.0]*k for i in range(m)]
    b = [[0.0]*n for t in range(k)]
    c = [[0.0]*n for i in range(m)]
    if case == "random":
        # Identical logical matrices across layouts. Asymmetric tags exercise
        # both column blocks and full-width register windows.
        rng = random.Random(SEED + 1000*m + 10*n + k)
        a = [[rng.randint(-13, 13)/8 for _ in range(k)] for _ in range(m)]
        b = [[rng.randint(-7, 7)/8 for _ in range(n)] for _ in range(k)]
        c = [[(n*i+j+1)/256 for j in range(n)] for i in range(m)]
    elif case == "rounding":
        step = 2.0**(-10 if cd=="f16" else -23)
        a[0][0], b[0][0], b[0][1] = step/2, 1, 1
        c[0][0], c[0][1] = 1, 1+step
        a[-1][-1], b[-1][-1] = -(2.0**-24), 1
        if ab == "tf32":
            a[-2][2], b[2][-2] = 1+2.0**-12, 1
    elif case == "special":
        # Distinct categories in C, plus invalid zero times infinity on one row.
        c[-1][-1], c[-1][-2], c[-1][-3] = math.inf, -math.inf, math.nan
        a[0][0] = math.inf
        b[0][0], b[0][1] = 2.0, -2.0
        a[1] = [-0.0]*k
        for row in b:
            row[2] = 1.0
        c[1][2] = -0.0
    else:
        raise ValueError(case)
    def padded(values, fmt, words):
        coded = pack(values, fmt)
        if len(coded) > words:
            raise ValueError("register range")
        return coded + [GUARD]*(words-len(coded))
    src = (padded(flatten(a, la=="col"), ab, 128) +
           padded(flatten(b, lb=="row"), ab, 128) + padded(flatten(c), cd, 256))
    dest = []
    for i in range(m):
        for j in range(n):
            v = convert(c[i][j], cd)[1]
            for t in range(k):
                product = convert(a[i][t],ab)[1]*convert(b[t][j],ab)[1]
                if math.isfinite(product) and fp32(product) != product:
                    raise ValueError("rounded product would require a more precise oracle")
                v = fp32(v+product)
            dest.append(v)
    return struct.pack("<512I",*src), struct.pack("<256I",*padded(dest,cd,256))


def differences(actual, ref, cd, count):
    fmt = "e" if cd == "f16" else "f"
    fmt_size = struct.calcsize("<"+fmt)
    cutoff = count*fmt_size
    wrong = 0
    nans = 0
    for offset in range(0, cutoff, fmt_size):
        x, y = actual[offset:offset+fmt_size], ref[offset:offset+fmt_size]
        if math.isnan(struct.unpack("<"+fmt,y)[0]):
            nans += 1
            wrong += int(not math.isnan(struct.unpack("<"+fmt,x)[0]))
        else:
            wrong += int(x != y)
    return wrong, nans, int(actual[cutoff:] != ref[cutoff:])


def evaluate(prefix, variants, out, env, form):
    (m,n), (la,lb), (ab,cd), case = form
    k = 8 if ab == "tf32" else 16
    name = f"mma.m{m}n{n}k{k}.{la}.{lb}.{cd}.{ab}.{ab}.{cd}"
    wd = out/name/case
    wd.mkdir(parents=True)
    payload, expected = generate(m,n,la,lb,ab,cd,case)
    (wd/"operands.bin").write_bytes(payload)
    (wd/"expected.bin").write_bytes(expected)
    command(wd, env, [prefix/"bin/clang", "-target", "riscv32", "-mcpu=ventus-gpgpu",
                     "-DOP="+name, ROOT/"start.S", ROOT/"wide.S", "-nostdlib",
                     "-Wl,-T,"+str(prefix/"lib/ldscripts/ventus/elf32lriscv.ld"),
                     "-o","kernel.riscv"], "compile.log")
    command(wd, env, [prefix/"bin/llvm-objdump", "-d", "--mattr=+v,+zfinx", "kernel.riscv"], "asm.txt")
    asm = (wd/"asm.txt").read_text()
    entry = re.search(r"^([0-9a-f]+) <probe>:", asm, re.M)[1]
    pc = re.search(r"^([0-9a-f]+) <matrix_op>:", asm, re.M)[1]
    row = next(x for x in asm.splitlines() if x.startswith(pc+":"))
    word = int.from_bytes(bytes.fromhex(row.split(":")[1].strip()[:11]), "little")
    if (word >> 7 & 31, word >> 15 & 31, word >> 20 & 31) != (12,4,8):
        raise ValueError(f"unexpected register tuple {row}")
    reports = []
    for mode in ("stock","fixed"):
        d = wd/mode
        d.mkdir()
        (d/"kernel.riscv").symlink_to("../kernel.riscv")
        (d/"input.bin").write_bytes(bytes([0xed])*768)
        local = dict(env, VENTUS_BACKEND="spike",
                     LD_LIBRARY_PATH=f"{variants/mode}:{prefix}/lib")
        rc = command(d, local, [out/"loader",entry],"sim.log",check=False)
        actual = (d/"result.bin").read_bytes()
        loaded = (d/"libraries.txt").read_text().splitlines()
        if rc or len(actual) != 1024 or str(variants/mode/"libspike_main.so") not in loaded:
            raise ValueError(f"incomplete {d}")
        trap, cause, epc, tval = struct.unpack("<4I",actual[768:784])
        wrong, nans, guard = differences(actual,expected,cd,m*n)
        status = "mismatch" if wrong or guard else "match"
        if trap == 0x74726170 and epc in (int(pc,16),int(pc,16)+2):
            status = f"trap-{cause}"
            wrong, nans, guard = None, None, None
        record = dict(name=name, case=case, mode=mode, pc=pc, word=f"{word:08x}",
                      elements=m*n, wrong=wrong, nan=nans, guard=guard, status=status, rc=rc,
                      payload_sha=sha(wd/"operands.bin"), elf_sha=sha(wd/"kernel.riscv"))
        save(d/"record.json",record)
        reports.append(record)
    return reports


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("prefix","variants","out"):
        p.add_argument(arg,type=lambda s:Path(s).resolve())
    p.add_argument("--jobs",type=int,default=3)
    p.add_argument("--pilot",action="store_true")
    a = p.parse_args()
    out = a.out
    out.mkdir()
    env = {k:v for k,v in os.environ.items() if not k.startswith(("VENTUS_","GVM_"))}
    env.update(VENTUS_INSTALL_PREFIX=str(a.prefix), LD_LIBRARY_PATH=str(a.prefix/"lib"),
               VENTUS_SPIKE_LOG="0")
    command(out, env, ["c++","-std=c++17","-O2","-I",a.prefix/"include",ROOT/"loader.cc",
                      "-L",a.prefix/"lib","-lventus_driver","-o","loader"], "loader.log")
    files = [ROOT/x for x in ("wide.py","wide.S","start.S","loader.cc","oracle.py","experiment.py")]
    files += [a.variants/m/"libspike_main.so" for m in ("stock","fixed")]
    save(out/"manifest.json",dict(seed=SEED,argv=sys.argv,sha256={str(f):sha(f) for f in files}))
    forms = list(itertools.product(itertools.product((8,16),repeat=2),LAYOUTS,TYPES,CASES))
    if a.pilot:
        forms = forms[-12:]
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        jobs = [pool.submit(evaluate, a.prefix, a.variants, out, env, form) for form in forms]
        rows = [row for job in jobs for row in job.result()]
    with (out/"results.csv").open("w",newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    counts = Counter(f"{r['mode']}/{r['status']}" for r in rows)
    fixed = [r for r in rows if r["mode"]=="fixed"]
    report = dict(counts=counts, expected_elements=sum(r["elements"] for r in fixed),
                  nan_elements=sum(r["nan"] or 0 for r in fixed))
    save(out/"summary.json",report)
    print(report)
    return int(any(r["status"]!="match" for r in fixed))


if __name__ == "__main__":
    sys.exit(main())
