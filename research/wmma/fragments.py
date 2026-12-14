"""Observe native Spike writes, then replay controlled single-stream edits.

Inputs are the existing wide.py directory and the isolated link-fragments.sh
overlay. The archive is immutable in --verify mode.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import io
import json
import math
import os
from pathlib import Path
import re
import struct
import sys

from audit import require, records
from audit_wide import audit
from experiment import ROOT, command, save, sha


def layout(row):
    packed = row["name"].split(".")[4] == "f16"
    return int(row["elements"]) // (1 + packed), packed


def plan(src, row):
    slots, packed = layout(row)
    words = struct.unpack("<256I", (src/"expected.bin").read_bytes())
    descriptor = [int(row["word"], 16), 12, slots, int(packed)]
    return " ".join(f"{n:08x}" for n in descriptor + list(words[:slots])) + "\n"


def execute(args, row):
    src = args.wide/row["name"]/row["case"]
    dest = args.out/row["name"]/row["case"]
    dest.mkdir(parents=True)
    (dest/"plan.txt").write_text(plan(src, row))
    (dest/"kernel.riscv").symlink_to(os.path.relpath(src/"kernel.riscv", dest))
    (dest/"input.bin").write_bytes((src/"fixed/input.bin").read_bytes())
    entry = re.search(r"^([0-9a-f]+) <probe>:", (src/"asm.txt").read_text(), re.M)[1]
    env = {k:v for k,v in os.environ.items() if not k.startswith(("VENTUS_", "GVM_", "MATRIX_"))}
    env.update(VENTUS_BACKEND="spike", VENTUS_INSTALL_PREFIX=str(args.prefix),
               VENTUS_SPIKE_LOG="0", LD_LIBRARY_PATH=f"{args.overlay}:{args.prefix}/lib")
    rc = command(dest, env, [args.wide/"loader", entry], "sim.log", check=False)
    (dest/"sim.exit").write_text(f"{rc}\n")
    require(rc == 0, dest)
    rc = command(dest, env, [args.overlay/"replay"], "replay.csv", check=False)
    (dest/"replay.exit").write_text(f"{rc}\n")
    require(rc == 0, dest)


def predictions(words, packed):
    """Independent oracle for the first alarm, with close counted as one step."""
    n = len(words)
    ok = ("ok", 0)
    yield "reverse", -1, ok, ok
    for i, word in enumerate(words):
        yield "drop", i, ("count", n), ("count", n)
        yield "duplicate", i, ("duplicate", i + 2), ("count", n + 2)
        yield "mask", i, ("mask", i + 1), ("mask", i + 1)
        yield "outside", i, ("position", i + 1), ("position", i + 1)
        yield "copy", i, ("duplicate", min(i + 2, n)), ok
        fmt = "<ee" if packed else "<f"
        for k in range(1 + packed):
            a = struct.unpack(fmt, struct.pack("<I", word))[k]
            b = struct.unpack(fmt, struct.pack("<I", word ^ (1 << (16 * k))))[k]
            result = ok if math.isnan(a) and math.isnan(b) else ("value", i + 1)
            yield f"bit{16*k}", i, result, result


def verify(args, row):
    src = args.wide/row["name"]/row["case"]
    d = args.out/row["name"]/row["case"]
    require((d/"sim.exit").read_text().strip() == (d/"replay.exit").read_text().strip() == "0", d)
    require(str(args.overlay/"libspike_main.so") in (d/"libraries.txt").read_text().splitlines(), d)
    require((d/"plan.txt").read_text() == plan(src, row), d)
    require((d/"kernel.riscv").resolve() == src/"kernel.riscv", d)
    require((d/"input.bin").read_bytes() == (src/"fixed/input.bin").read_bytes(), d)
    output = (d/"result.bin").read_bytes()
    require(output == (src/"fixed/result.bin").read_bytes(), d)
    n, packed = layout(row)
    words = struct.unpack("<256I", output)[:n]
    events = [f'begin {row["word"]}']
    events += [f"write {12+i//32} {i%32} {x:08x}" for i,x in enumerate(words)]
    events += [f"end {n} {n} ok 0"]
    require(events == (d/"events.txt").read_text().splitlines(), d)
    metrics = Counter(programs=1, slots=n, elements=int(row["elements"]), nan=int(row["nan"]))
    for actual, (op, i, bitmap, total) in zip(records(d/"replay.csv"), predictions(words, packed), strict=True):
        expected = dict(operation=op, target=str(i), bitmap=bitmap[0], when=str(bitmap[1]),
                        count_only=total[0], count_when=str(total[1]))
        require(expected == actual, (d, expected, actual))
        key = "lsb" if op.startswith("bit") else op
        metrics[key + "_trials"] += 1
        metrics[key + "_bitmap"] += int(bitmap[1] != 0)
        metrics[key + "_count_only"] += int(total[1] != 0)
        if op == "copy":
            metrics["copy_max_delay"] = max(metrics["copy_max_delay"], bitmap[1] - i - 1)
            metrics["copy_same_event"] += int(bitmap[1] == i + 1)
    return dict(name=row["name"], case=row["case"], **metrics,
                event_sha=sha(d/"events.txt"), replay_sha=sha(d/"replay.csv"))


def summary(data):
    fields = [k for k in data[0] if k not in ("case","name") and not k.endswith("sha")]
    return {k:(max if k.endswith("_max_delay") else sum)(r[k] for r in data) for k in fields}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for field in ("prefix", "wide", "overlay", "out"):
        p.add_argument(field, type=lambda s: Path(s).resolve())
    p.add_argument("--verify", action="store_true")
    p.add_argument("--jobs", type=int, default=5)
    a = p.parse_args()
    audit(a.wide)
    cases = [r for r in records(a.wide/"results.csv") if r["mode"] == "fixed"]
    require(len(cases)==192 and len({r["name"] for r in cases})==64, "missing programs")
    files = [ROOT/f for f in ("fragments.py","audit.py","audit_wide.py","wide.py","oracle.py","experiment.py")]
    files += [a.overlay/f for f in ("replay","libspike_main.so","observer.patch","inputs.sha256")]
    files += [a.wide/"loader", a.wide/"results.csv", a.prefix/"lib/libventus_driver.so"]
    inputs = {str(f):sha(f) for f in files}
    if a.verify:
        require(inputs == json.loads((a.out/"manifest.json").read_text())["sha256"], "input hashes")
    else:
        a.out.mkdir()
        save(a.out/"manifest.json", dict(argv=sys.argv, sha256=inputs, cases=cases))
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        if not a.verify:
            list(pool.map(lambda row: execute(a, row), cases))
        data = list(pool.map(lambda row: verify(a, row), cases))
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(data[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)
    stats = summary(data)
    if a.verify:
        require((a.out/"results.csv").read_bytes() == buf.getvalue().encode(), "per-program report")
        require(json.loads((a.out/"summary.json").read_text()) == stats, "summary")
    else:
        (a.out/"results.csv").write_text(buf.getvalue())
        save(a.out/"summary.json", stats)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
