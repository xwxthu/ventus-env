#!/usr/bin/env python3
"""Verify the clean PMU cutoff against host handshakes at two adjacent thresholds."""
import argparse
import json
from pathlib import Path
import subprocess

from compare import check
from run import digest
from watchdog import classify

READY = "io_host_rsp_ready"
VALID = "io_host_rsp_valid"
COUNTERS = [f"io_pmu_{block}_{sm}_{field}" for sm in (0, 1)
            for block, field in (("pipeline", "totalScalarIssued"), ("pipeline", "totalVectorIssued"),
                                 ("instClass", "memIssued"), ("dcache", "totalReq"))]


def timeline(lines):
    refs, signals, samples = {}, {}, []
    depth = 0
    tick = None

    def sample():
        check(len(signals) == len(COUNTERS) + 2, "missing or unknown PMU/host waveform")
        samples.append((tick, signals[READY], signals[VALID], *(signals[c] for c in COUNTERS)))

    for line in lines:
        if tick is None:
            if line.startswith("$scope "):
                depth += 1
            elif line.startswith("$upscope "):
                depth -= 1
            elif depth == 1 and line.startswith("$var "):
                ref, name = line.split()[3:5]
                if name in COUNTERS or name in (READY, VALID):
                    refs[ref] = name
        if line.startswith("#"):
            if tick is not None:
                sample()
            tick = int(line[1:])
        elif line[0] in "01xXzZ":
            ref = line[1:].strip()
            if ref in refs:
                signals[refs[ref]] = int(line[0])
        elif line[0] == "b":
            bits, ref = line[1:].split()
            if ref in refs:
                signals[refs[ref]] = int(bits, 2)
    if tick is not None:
        sample()
    check(len(samples) > 1, "empty trace")
    return samples


def summarize(short, long):
    reports = [json.loads((d / "report.json").read_text()) for d in (short, long)]
    for field in ("library_sha256", "source_sha256", "seed", "backend", "trace_end"):
        check(reports[0][field] == reports[1][field], f"different {field}")
    for field in ("input_sha256", "kernel_sha256"):
        check(reports[0]["results"][0][field] == reports[1]["results"][0][field], f"different {field}")
    cutoff, done = classify(short), classify(long)
    check(cutoff["false_alarm"] and not done["false_alarm"] and
          cutoff["interval"] + 1 == done["interval"], "not a paired interval boundary")
    traces, hashes = [], []
    for root in (short, long):
        trace = root / "direct33/waveform.gvm.fst"
        hashes.append(digest(trace))
        with subprocess.Popen(["fst2vcd", trace], stdout=subprocess.PIPE, text=True) as proc:
            traces.append(timeline(proc.stdout))
            check(proc.wait() == 0, "wave conversion failed")
    first, second = traces
    check(second[:len(first)] == first, "PMU or host signals diverged before the cutoff")
    changes = [after for before, after in zip(first, first[1:]) if sum(before[3:]) != sum(after[3:])]
    check(changes[-1][0] == cutoff["last_progress"], "wrong last PMU change")
    valid = [r[0] for r in second if r[1:3] == (1, 1)]
    check(first[-1][0] == cutoff["pmu_alarm"] == valid[-1], "watchdog missed the handshake window")
    check(second[len(first)][0] == done["kernel_done"] and second[len(first)][2] == 0,
          "completion did not follow the cutoff")
    return dict(earlier=cutoff, later=done, trace_sha256=hashes, matched_samples=len(first),
                last_counters=dict(zip(COUNTERS, changes[-1][3:])), response_valid_ready=valid)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("short", type=Path)
    parser.add_argument("long", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.short, args.long), indent=2))
