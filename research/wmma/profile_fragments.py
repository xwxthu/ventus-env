"""Profile the in-memory checkers, excluding all simulator and trace I/O."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys

from audit import require, records
from experiment import ROOT, save, sha


def summarize(out, rows):
    checks = records(out/"equivalence.csv")
    require(len(checks) == len(rows) == 192, "case coverage")
    for index, (r, c) in enumerate(zip(rows, checks)):
        slots = int(r["slots"])
        # Ordered, reversed, seven edits per slot and one bit edit per element.
        expected = 2 + 7 * slots + int(r["elements"])
        require(c == dict(index=str(index), slots=str(slots), matched=str(expected)), c)
    table = records(out/"cost.csv")
    require(len(table) == 2 * 13 * 3, "block count")
    result = dict(equivalent_streams=sum(int(c["matched"]) for c in checks))
    permutations = ["count bitmap prefix", "prefix bitmap count", "bitmap prefix count",
                    "count prefix bitmap", "prefix count bitmap", "bitmap count prefix"]
    for order in ("native", "reverse"):
        timing = {}
        for b in range(-1, 12):
            block = [r for r in table if r["order"] == order and int(r["block"]) == b]
            require([r["position"] for r in block] == ["0", "1", "2"], block)
            require([r["checker"] for r in block] == permutations[max(b,0)%6].split(), block)
            for row in block:
                require(int(row["words"]) == 24192*256, row)
                for field in ("wall_ns", "cpu_ns"):
                    value = int(row[field]) / int(row["words"])
                    require(value > 0, row)
                    if b >= 0:
                        timing.setdefault((row["checker"], field), []).append(value)
        stats = result[order] = dict()
        for field in ("wall_ns", "cpu_ns"):
            stats[field + "_per_slot"] = {
                m:median(timing[m,field]) for m in ("count", "bitmap", "prefix")}
            for a,b in (("bitmap","count"),("prefix","bitmap")):
                ratios = sorted(x/y for x,y in zip(timing[a,field],timing[b,field]))
                stats[field + "_" + a + "_vs_" + b] = [median(ratios), ratios[2], ratios[9]]
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("programs", type=lambda s: Path(s).resolve())
    p.add_argument("out", type=lambda s: Path(s).resolve())
    p.add_argument("--verify", action="store_true")
    p.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    args = p.parse_args()
    out = args.out
    rows = records(args.programs/"results.csv")
    inputs = [ROOT/f for f in ("profile-fragments.cc", "profile_fragments.py", "fragments.hpp")]
    inputs.append(args.programs/"results.csv")
    queue = []
    for row in rows:
        directory = args.programs/row["name"]/row["case"]
        queue.append(str(directory))
        inputs += [directory/"plan.txt", directory/"events.txt"]
    hashes = {str(path):sha(path) for path in inputs}
    if args.verify:
        meta = json.loads((out/"manifest.json").read_text())
        require(meta["sha256"] == hashes and sha(out/"bench") == meta["binary"], "input hashes")
        require((out/"paths.txt").read_text().splitlines()==queue, "replay order")
        stats = summarize(out, rows)
        require(stats == json.loads((out/"summary.json").read_text()), "statistics")
    else:
        out.mkdir()
        compile_cmd = ["g++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                       str(ROOT/"profile-fragments.cc"), "-o", str(out/"bench")]
        run_cmd = ["taskset", "-c", str(args.cpu), str(out/"bench"), str(out/"equivalence.csv")]
        meta = dict(argv=sys.argv, sha256=hashes, compile=compile_cmd, run=run_cmd, cpu=args.cpu,
                    compiler=subprocess.check_output(["g++","--version"], text=True).splitlines()[0])
        (out/"paths.txt").write_text("".join(d+"\n" for d in queue))
        (out/"cpu.txt").write_bytes(subprocess.check_output(["lscpu"]))
        with (out/"build.log").open("wb") as buildlog:
            subprocess.run(compile_cmd, check=True, stdout=buildlog, stderr=buildlog)
        meta["binary"] = sha(out/"bench")
        meta["load_start"] = Path("/proc/loadavg").read_text().strip()
        meta["start"] = datetime.now().astimezone().isoformat()
        save(out/"manifest.json", meta)
        with (out/"cost.csv").open("wb") as cost, (out/"paths.txt").open("rb") as paths:
            subprocess.run(run_cmd, check=True, stdout=cost, stdin=paths)
        meta["end"] = datetime.now().astimezone().isoformat()
        meta["load_end"] = Path("/proc/loadavg").read_text().strip()
        save(out/"manifest.json", meta)
        stats = summarize(out, rows)
        save(out/"summary.json", stats)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
