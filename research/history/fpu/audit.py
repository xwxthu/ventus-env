#!/usr/bin/env python3
"""Rebuild H01 counts from archived binaries, GVM logs, FSTs and coverage counters."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import struct

from cases import CASES, WORDS
from compare import compare, check
from direct import summarize
from run import analyze, digest
from watchdog import classify, audit as watchdog_audit

GROUPS = ("h01", "h01-r4", "clean", "clean-r4", "rtl", "spike", "mask-only")
TITLES = {"gvm-no-cache": "无缓存", "gvm": "带缓存"}


def load(path):
    return json.loads(path.read_text())


def verify_rows(directory):
    report = load(directory / "report.json")
    check(report["ok"], f"{directory}: run failed")
    for row in report["results"]:
        name = row["case"]
        root = directory / name
        pc = row["pc"]
        check(row["ok"] and not row["timeout"], f"{root}: infrastructure failure")
        check(digest(root / "kernel.riscv") == row["kernel_sha256"], f"{root} different kernel")
        block = (root / "input.bin").read_bytes()
        check(digest(root / "input.bin") == row["input_sha256"] and
              struct.unpack("<32I", block) == WORDS, f"{root}: different input")
        data = root / "result.bin"
        if report["expect"] == "stalled":
            check(not data.exists() and row["exit_code"] == 1, f"{root}: stalled output")
        else:
            check(digest(data) == row["output_sha256"] and row["exit_code"] == 0, f"{root}: output")
            full = data.read_bytes()
            check(full[:128] == block and struct.unpack("<32I", full[128:]) ==
                  CASES[name].output(report["expect"] == "regressed"), f"{root}: wrong final buffer")
        if report["backend"] == "spike":
            continue
        lines = (root / "sim.log").read_text(errors="replace").splitlines()
        check(any(f'Verilator seed: {report["seed"]} (from VENTUS_VERILATOR_SEED)' in s for s in lines),
              f"{root}: wrong seed")
        parsed = analyze(lines, CASES[name], pc)
        for key in ("dut_vd", "mask_ok", "data_ok", "writes", "errors", "alarm_time", "hang"):
            check(parsed[key] == row[key], f"{root}: {key} differs")
        if report["backend"].startswith("gvm"):
            check(parsed["index_alarm"] == row["index_alarm"] and parsed["retired"] == 1,
                  f"{root}: wrong retirement or alarm")
            if report["comparator"] != "legacy":
                counts = load(root / "metrics.jsonl")
                check(counts["totals"] == row["coverage"] and counts["fp_repair_calls"] == 0 and
                      counts["totals"]["failed"] == int(row["index_alarm"]), f"{root}: coverage")
        if name == "overwrite33":
            positions = [next(i for i, s in enumerate(lines) if token in s)
                         for token in ("0x80000058 0x022190d7 v", "0x800000a0 0x022030d7 v",
                                       "0x800000a4 0x0815607b lsu.w v")]
            check(positions == sorted(positions), f"{root}: wrong overwrite order")
    return report


def audit(root):
    check((root / "exit-code").read_text().strip() == "0", f"{root} run failed")
    reports = {name: verify_rows(root / name) for name in GROUPS}
    summary = compare(*(reports[name] for name in GROUPS))
    check(summary == load(root / "comparison.json"), f"{root}: unmatched comparison")
    by_group = {name: {r["case"]: r for r in report["results"]} for name, report in reports.items()}
    results = []
    for kind in ("controls", "visible", "hidden"):
        names = summary[kind]
        observed = [by_group["h01-r4"][name] for name in names]
        activated = sum(r["vd"] != r["dut_vd"] for r in observed)
        different = [by_group["clean-r4"][name]["output_sha256"] !=
                     by_group["h01-r4"][name]["output_sha256"] for name in names]
        results.append([len(names), activated, sum(different)] +
                       [sum(by_group[group][name]["index_alarm"] for name in names)
                        for group in ("h01", "mask-only", "h01-r4")])
        check(all(r["changed_lanes"] == 32 * diff for r, diff in zip(observed, different)),
              f"{root}: changed lane count")
    direct = summarize(root / "direct")
    check(direct == load(root / "direct/comparison.json"), "changed waveform")
    verify_rows(root / "direct/h01")
    thresholds = []
    post_endprg = []
    baseline = load(root / "direct" / "clean-r4" / "report.json")["results"][0]
    for interval, folder in ((5000, "pmu-5000"), (50000, "direct"), (100000, "pmu-100000")):
        for group in ("clean-r4", "h01-r4"):
            diagnostic = root / folder / "post-endprg.json"
            if diagnostic.exists() and group == "clean-r4":
                result = classify(root / folder / group)
                check(interval == 5000 and result["false_alarm"] and result == load(diagnostic),
                      "unexpected clean timeout")
                post_endprg.append(result)
                r = load(root / folder / group / "report.json")
            else:
                r = verify_rows(root / folder / group)
            check(r["watchdog"] == interval and r["library_sha256"] == reports[group]["library_sha256"],
                  "watchdog configuration changed")
            row, = r["results"]
            check(row["kernel_sha256"] == baseline["kernel_sha256"] and
                  row["input_sha256"] == baseline["input_sha256"], "unmatched consumer")
            if group == "clean-r4":
                if not diagnostic.exists():
                    check(row["hang"] is None and row["output_sha256"] == baseline["output_sha256"],
                          "control failed at threshold")
            else:
                alarm, hang = row["alarm_time"], row["hang"]["time"]
                check(alarm == direct["h01-r4"]["alarm"], "watchdog altered diagnosis")
                thresholds.append([interval, alarm, hang, hang - alarm])
    producer = direct["h01-r4"]
    timing = [producer[k] for k in ("issue", "writeback", "alarm", "consumer", "window_end")]
    return dict(backend=reports["h01"]["backend"], seed=reports["h01"]["seed"],
                cases=results, comparisons=summary["fixed_checks"], thresholds=thresholds,
                timing=timing, clean_store_issue=direct["clean-r4"]["consumer_issue"],
                post_endprg=post_endprg)


def table(data):
    backend = TITLES[data["backend"]]
    for label, values in zip(("对照", "读低位别名", "未使用或覆盖"), data["cases"]):
        yield " & ".join([backend, label] + list(map(str, values))) + r" \\"


def pmu_table(rows):
    def fmt(value):
        return "---" if value is None else f"{value:,}".replace(",", r"\,")
    for row in rows:
        times = [fmt(row[k]) for k in ("interval", "endprg", "pmu_alarm", "kernel_done")]
        yield " & ".join(times + ["提前中止" if row["false_alarm"] else "输出正确"]) + r" \\"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--chapter", type=Path, help="check generated rows against the thesis source")
    parser.add_argument("--watchdog-runs", type=Path, nargs="+", help="check separate clean PMU controls")
    args = parser.parse_args()
    results = defaultdict(dict)
    for path in args.runs:
        run = audit(path)
        key, seed = run["backend"], run["seed"]
        check(seed not in results[key], "duplicate seed")
        results[key][seed] = run
        print(json.dumps(run, ensure_ascii=False))
    lines = []
    for key in TITLES:
        if key not in results:
            continue
        primary = results[key][10086]
        for seed, run in results[key].items():
            check(dict(run, seed=10086) == primary, f"{key}/{seed} changed under seed")
        lines.extend(table(primary))
    if args.watchdog_runs:
        rows = [watchdog_audit(path) for path in args.watchdog_runs]
        check(all(row == rows[0] for row in rows), "PMU threshold outcomes changed under seed")
        lines.extend(pmu_table(rows[0]))
    for line in lines:
        print(line)
        if args.chapter:
            check(args.chapter.read_text().count(line) == 1, f"chapter row missing: {line}")


if __name__ == "__main__":
    main()
