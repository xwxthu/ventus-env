#!/usr/bin/env python3
"""Compare retirement prefixes across the four variants of isolate.sh on an existing workload."""
import argparse
import json
import os
from pathlib import Path
import re
import resource

from run import cpu_topology, expected_libs, facts, process, sha, write


def main(args):
    plan = json.loads((args.workload/"plan.json").read_text())
    args.cpus, args.seed, args.timeout = plan["cpus"], plan["seed"], plan["timeout"]
    cpu_topology(args.cpus)
    os.sched_setaffinity(0, set(args.cpus))
    os.nice(max(0, 13-os.nice(0)))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if (args.variants/"exit-code").read_text().strip() != "0":
        raise ValueError("Need four complete, verified variants")
    for name in ("loader","kernel.riscv","expected.bin","input.bin","kernel.dump"):
        if sha(args.workload/name) != plan["digests"][name]:
            raise ValueError("Inputs have changed")
    args.out.mkdir()
    for name in ("loader","kernel.riscv","expected.bin","input.bin","kernel.dump"):
        (args.out/name).symlink_to(os.path.relpath(args.workload/name, args.out))
    ref = next(row for row in map(json.loads, (args.workload/"records.jsonl").read_text().splitlines())
               if row["arm"] == "on" and row["ok"])
    ref_log = (args.workload/ref["folder"]/"sim.log").read_text()
    pattern = r"GVM retire: .*?dispatch_id: (\d+), pc: (0x[0-9a-f]+), insn: (0x[0-9a-f]+)"
    full = re.findall(pattern, ref_log)
    rows = []
    for mode in ("stock","bounds","init","both"):
        args.overlay = args.variants/mode
        wd = args.out/mode
        wd.mkdir()
        for name in ("kernel.riscv","input.bin"):
            (wd/name).symlink_to("../"+name)
        row = process("off", wd, args)
        if row["rc"]:
            raise RuntimeError((mode, row))
        plan["libraries"]["off"] = expected_libs("off", args.prefix, args.overlay)
        result = facts(wd, "off", plan)
        row.update(result)
        observed = re.findall(pattern, (wd/"sim.log").read_text())
        row.update(mode=mode, missing=full[len(observed):],
                   prefix_ok=observed == full[:len(observed)],
                   impl_sha256=sha(args.overlay/"lib/libVentusGVM-nocache.so"))
        if (not row["prefix_ok"] or row["active_cycles"] != ref["active_cycles"] or
                any(problem != "unmatched GVM retirement sequence" for problem in row["problems"])):
            raise ValueError(row)
        write(wd/"record.json", row)
        rows.append(row)
        print(mode, len(observed), row["missing"], flush=True)
    write(args.out/"comparison.json", rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("variants","workload","prefix","out"):
        parser.add_argument("--"+name, type=lambda x: Path(x).resolve(), required=True)
    main(parser.parse_args())
