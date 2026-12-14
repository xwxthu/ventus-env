"""Run paired one-shot fault and clean tests against the online DPI checker."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import dataclass
import os
from pathlib import Path
import random
import re
import struct
import sys

from experiment import ROOT, LEGACY, command, save, sha
from oracle import bits, real, fp32, vector
from tiles import GUARD, prepare

BACKENDS = ("gvm-no-cache", "gvm-with-cache")
MUTANTS = ("lsb", "bit16", "layout", "mask", "tail", "drop", "duplicate")
SEED = 317120


@dataclass(frozen=True)
class Probe:
    name: str
    n: int
    data: bytes
    category: str
    backend: str
    original: Path = None


def expected(data, n):
    """Model two 4x8 by 8x4 dot products with intermediate binary32 rounding."""
    words = struct.unpack("<192I", data)
    values = list(map(real, words))
    accum = values[128:144]
    result = []
    for t in range(n):
        for i in range(4):
            for j in range(4):
                terms = [fp32(values[32*t+8*i+k] * values[64+32*t+8*j+k]) for k in range(8)]
                for size in (4, 2, 1):
                    terms = [fp32(terms[k] + terms[k+size]) for k in range(size)]
                accum[4*i+j] = fp32(accum[4*i+j]+terms[0])
        result.append([bits(x) for x in accum])
    return result


def stimuli(n):
    # Short exact dot products. The final sum has < 20 significant bits.
    unit = [bits(float(i == k)) for i in range(4) for k in range(8)]
    b = [bits(float(i+4*k+1)) for i in range(4) for k in range(8)]
    yield "identity", unit + [0]*32 + b + [0]*32 + [0]*16
    hot = [0]*144
    hot[31] = hot[64+31] = bits(1.0)
    yield "onehot", hot
    rng = random.Random(SEED + n)
    for case in range(16):
        vals = [bits(rng.randint(-31, 31)/8) for _ in range(144)]
        # Accumulator tags do not overlap modulo 1/64.
        vals[128:144] = [bits((i+1)/2048) for i in range(16)]
        yield f"random-{case:02d}", vals


def probes(tiles, pilot):
    for backend in BACKENDS:
        if not pilot:
            for wd in sorted(tiles.glob(f"mma.*/*/{backend}/[0-3]")):
                name = "-".join([wd.parents[2].name, wd.parents[1].name, wd.name])
                n = int((wd/"kernel.riscv").resolve().parent.name)
                yield Probe(name, n, (wd/"input.bin").read_bytes(), "tiles", backend, wd)
        for n in (1, 2):
            for case, data in stimuli(n):
                if pilot and case not in ("onehot", "random-00"):
                    continue
                payload = struct.pack("<192I", *(data+[GUARD]*48))
                yield Probe(f"{case}-{n}", n, payload, "directed", backend)
        for stim in ("cancel", "small"):
            data, _, _ = vector(LEGACY, stim)
            yield Probe(stim, 1, struct.pack("<192I", *data), "order", backend)


def plan(program):
    ops = re.findall(r"^([a-f0-9]+):\s+((?:[a-f0-9]{2}\s+){4})vftta\.vv\s+",
                     (program.parent/"asm.txt").read_text(), re.M)
    return [(int(pc, 16), int.from_bytes(bytes.fromhex(word), "little")) for pc, word in ops]


def run(probe, out, elf, env, fault):
    wd = out/probe.category/probe.name/probe.backend/fault
    wd.mkdir(parents=True)
    program, entry = elf[probe.n]
    ops = plan(program)
    ref = expected(probe.data, probe.n)
    if len(ops) != len(ref):
        raise ValueError(f"wrong ISA path for {probe.name}")
    (wd/"kernel.riscv").symlink_to(os.path.relpath(program, wd))
    (wd/"input.bin").write_bytes(probe.data)
    with (wd/"expectation.txt").open("w") as output:
        for (pc, inst), row in zip(ops, ref):
            print(" ".join(f"{x:08x}" for x in [pc, inst, *row]), file=output)
    local = dict(env, VENTUS_BACKEND=probe.backend, MATRIX_FAULT=fault)
    rc = command(wd, local, [out/"loader", entry], "sim.log", check=False, timeout=60)
    return summarize(wd, probe, fault, ref, rc, Path(env["LD_LIBRARY_PATH"].split(":")[0]))


def summarize(wd, probe, fault, ref, rc, libdir):
    log = (wd/"sim.log").read_text(errors="replace")
    loaded = (wd/"libraries.txt").read_text().splitlines()
    so = "libVentusGVM-" + ("nocache" if probe.backend == BACKENDS[0] else "withcache") + ".so"
    blob = (wd/"result.bin").read_bytes() if (wd/"result.bin").exists() else b""
    events = (wd/"events.txt").read_text() if (wd/"events.txt").exists() else ""
    queue = re.findall(r"^MATRIX_QUEUE (.+?) -> (.+)$", log, re.M)
    finish = re.findall(r"^finish (\d+) (\d+) (\d+)$", events, re.M)
    if len(finish) != 1 or len(queue) != 1 or str(libdir/so) not in loaded:
        raise RuntimeError(f"no complete evidence in {wd} (rc={rc})")
    dispatched, checked, issues = map(int, finish[0])
    alarms = re.findall(r"^error (\w+) (\d+) ([-\d]+)$", events, re.M)
    retired = len(re.findall(r"GVM retire: .*VFTTA_VV", log))
    gvm = re.findall(r"GVM (?:ERROR|INTERNAL error|WARN)\[?(\w*)", log)
    before, after = ([int(x, 16) for x in side.split()] for side in queue[0])
    first = [(int(lane), int(mask), int(word, 16)) for lane, mask, word in re.findall(
        r"^write 0 (\d+) 8 1 (\d) ([0-9a-f]+)$", events, re.M)]
    # Cross-check injection at the source AND at the actual DPI sink.
    received = Counter((i, (after[2] >> i) & 1, value)
                       for i, value in enumerate(after[:2]+ref[0][2:]+[0]*7+[after[3]]+[0]*8))
    first_lane = (0, 1, before[0])
    if fault == "drop":
        del received[first_lane]
    if fault == "duplicate":
        received[first_lane] += 1
    delivery = before == [*ref[0][:2], 0xffffffff, 0] and Counter(first) == received
    activated = before != after or fault in ("duplicate", "drop")
    final = struct.pack("<16I", *ref[-1])
    unchanged = (probe.original is None or
                 blob == (probe.original/"result.bin").read_bytes())
    ok = (delivery and rc == 0 and len(blob) == 1024 and blob[:768] == probe.data and
          blob[896:] == probe.data[-128:] and unchanged and
          dispatched == probe.n and issues == len(alarms) and
          checked == 16*probe.n - int(fault in ("mask", "drop")))
    if fault == "none":
        ok &= retired == probe.n and not issues and blob[768:832] == final
    row = dict(delivery=int(delivery), category=probe.category, case=probe.name, n=probe.n, backend=probe.backend,
               fault=fault, triggered=int(activated), gvm=int(bool(gvm)), monitor=int(bool(issues)),
               final=int(blob[768:832] != final), tail=int(blob[832:896] != bytes(64)),
               checked=checked, dispatched=dispatched, retired=retired,
               first_error="/".join(alarms[0]) if alarms else "", gvm_errors=" ".join(gvm),
               rc=rc, valid=int(ok), input_sha256=sha(wd/"input.bin"))
    save(wd/"report.json", row)
    return row


def aggregate(rows, out):
    with (out/"results.csv").open("w", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    summary = {}
    for row in rows:
        key = "/".join([row["category"], row["fault"], row["backend"]])
        group = summary.setdefault(key, Counter())
        group["runs"] += 1
        for field in ("triggered", "gvm", "monitor", "final", "tail", "checked",
                      "dispatched", "retired", "valid"):
            group[field] += row[field]
    save(out/"summary.json", summary)
    for key, stats in sorted(summary.items()):
        print(key, *[f"{k}={v}" for k, v in stats.items()])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("prefix", "tiles", "overlay", "out"):
        p.add_argument(arg, type=lambda x: Path(x).resolve())
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--pilot", action="store_true")
    a = p.parse_args()
    out = a.out
    out.mkdir()
    cases = list(probes(a.tiles, a.pilot))
    if not a.pilot and sum(c.category == "tiles" for c in cases) != 256:
        raise ValueError("expected 16 forms x 2 stimuli x 4 subtiles x 2 GVM backends")
    env = {k:v for k,v in os.environ.items() if not k.startswith(("GVM_", "VENTUS_", "MATRIX_"))}
    env.update(VENTUS_INSTALL_PREFIX=str(a.prefix),
               LD_LIBRARY_PATH=f"{a.overlay}/lib:{a.prefix}/lib",
               VENTUS_VERILATOR_SEED="10086", VENTUS_SPIKE_LOG="0")
    elf = prepare(a.prefix, out, env)
    files = [ROOT/x for x in ("monitor.py","monitor.cc","instrument.py","link-monitor.sh",
             "tiles.py","tiles.S","loader.cc","oracle.py","experiment.py","start.S")]
    files += [x[0] for x in elf.values()] + list((a.overlay/"lib").glob("*.so"))
    files += [a.prefix/"lib"/x for x in ("libgvmref.so", "libventus_driver.so")]
    trials = [(c, f) for c in cases for f in (("none", *MUTANTS) if c.category == "directed"
                                               else ("none",))]
    save(out/"manifest.json", dict(argv=sys.argv, seed=SEED, verilator_seed=10086,
         sha256={str(f):sha(f) for f in files},
         probes=[(c.category, c.name, c.backend, f) for c, f in trials]))
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        jobs = [pool.submit(run, c, out, elf, env, f) for c, f in trials]
        rows = [j.result() for j in jobs]
    aggregate(rows, out)
    return int(not all(r["valid"] for r in rows))


if __name__ == "__main__":
    sys.exit(main())
