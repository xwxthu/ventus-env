#!/usr/bin/env python3
"""Distinguish two sources of PMU alarms using matched kernels, handshakes and writeback evidence."""
import argparse
import json
from pathlib import Path
import subprocess

from audit import verify_rows
from compare import check
from completion import summarize
from direct import extract, analyze_wave
from run import digest


def contrast(root):
    control = summarize(root / "clean-5255", root / "clean-5256")
    results = {"clean": control}
    reports = []
    for interval in (5255, 5256):
        path = root / f"h01-{interval}"
        report = verify_rows(path)
        clean = json.loads((root / f"clean-{interval}" / "report.json").read_text())
        reports.append(report)
        for key in ("backend", "seed", "source_sha256", "trace_end", "watchdog"):
            check(report[key] == clean[key], f"unmatched {key}")
        check(report["watchdog"] == interval and report["expect"] == "stalled", "wrong probe")
        for key in ("input_sha256", "kernel_sha256", "pc", "insn", "vd"):
            check(report["results"][0][key] == clean["results"][0][key], f"unmatched {key}")
        for key, value in clean["library_sha256"].items():
            changed = key == "libVentusGVM-withcache.so"
            check((report["library_sha256"][key] != value) == changed, f"wrong variant {key}")
        trace = path / "direct33/waveform.gvm.fst"
        with subprocess.Popen(["fst2vcd", trace], stdout=subprocess.PIPE, text=True) as proc:
            owner, seq = extract(proc.stdout)
            check(proc.wait() == 0, "FST conversion failed")
        wave = analyze_wave(seq, True)
        row = report["results"][0]
        actual = row["hang"]["interval"]
        check(actual % 5 == 0 and interval <= actual < interval + 5, "bad PMU time quantization")
        check(wave["window_end"] == row["hang"]["time"], "truncated failure trace")
        check(wave["writeback"] <= row["alarm_time"] < wave["consumer"], "wrong diagnostic time")
        wave.update(scope=owner, trace_sha256=digest(trace), first_error=row["alarm_time"],
                    requested_interval=interval, observed_interval=actual, stop=row["hang"]["time"])
        results[f"h01-{interval}"] = wave
    check(reports[0]["library_sha256"] == reports[1]["library_sha256"], "different H01 libraries")
    for key in ("issue", "issue_vd", "writeback", "wb_vd", "consumer", "read3", "first_error"):
        check(results["h01-5255"][key] == results["h01-5256"][key], f"different {key}")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    print(json.dumps(contrast(parser.parse_args().root), indent=2))
