#!/usr/bin/env python3
"""Check direct33 dependency propagation on the scoreboard and PMU, independently of final memory."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import subprocess

from compare import check
from run import digest


# These PCs identify an unrolled single-warp kernel. Check machine code in the dump too.
PRODUCER, CONSUMER = 0x80000058, 0x800000A4
SIGNALS = ("io_if_ctrl_pc", "io_if_ctrl_reg_idxw", "io_if_fire", "io_wb_v_fire",
           "io_wb_v_ctrl_reg_idxw", "io_wb_v_ctrl_spike_info_pc", "io_ibuffer_if_ctrl_pc",
           "io_ibuffer_if_ctrl_reg_idx2", "read3", "io_delay")


def extract(lines):
    """Stream fst2vcd output, keeping only wave values for the first warp of each SM."""
    scopes, sig, values = [], defaultdict(dict), {}
    refs, traces = set(), defaultdict(list)
    tick = None

    def sample():
        for scope, mapping in sig.items():
            entry = {name: values.get(ref) for name, ref in mapping.items()}
            traces[scope].append((tick, entry))

    for row in lines:
        if tick is None:
            if row.startswith("$scope "):
                scopes.append(row.split()[2])
            elif row.startswith("$upscope "):
                scopes.pop()
            elif row.startswith("$var ") and scopes and scopes[-1] == "Scoreboard":
                ref, name = row.split()[3:5]
                if name in SIGNALS:
                    sig[".".join(scopes)][name] = ref
                    refs.add(ref)
        if row.startswith("#"):
            if tick is not None:
                sample()
            tick = int(row[1:])
        elif row[0] in "01xXzZ":
            ref = row[1:].strip()
            if ref in refs:
                values[ref] = int(row[0]) if row[0] in "01" else None
        elif row[0] == "b":
            bits, ref = row[1:].split()
            if ref in refs:
                values[ref] = int(bits, 2) if set(bits) <= {"0", "1"} else None
    if tick is not None:
        sample()
    active = [name for name, seq in traces.items()
              if any(r.get("io_if_ctrl_pc") == PRODUCER and r.get("io_if_fire") for t, r in seq)]
    check(len(active) == 1, f"expected exactly one active scoreboard: {active}")
    owner = active[0]
    check(set(sig[owner]) == set(SIGNALS), f"missing signals: {set(SIGNALS) - set(sig[owner])}")
    return owner, traces[owner]


def analyze_wave(seq, stalled):
    issue = [(t, r["io_if_ctrl_reg_idxw"]) for t, r in seq
             if r["io_if_fire"] and r["io_if_ctrl_pc"] == PRODUCER]
    wb = [(t, r["io_wb_v_ctrl_reg_idxw"]) for t, r in seq
          if r["io_wb_v_fire"] and r["io_wb_v_ctrl_spike_info_pc"] == PRODUCER]
    waiting = [(t, r) for t, r in seq if r["io_ibuffer_if_ctrl_pc"] == CONSUMER]
    store = [t for t, r in seq if r["io_if_ctrl_pc"] == CONSUMER and r["io_if_fire"]]
    check(issue and {d for _, d in issue} == {33}, "wrong producer destination")
    check(wb and {d for _, d in wb} == {1 if stalled else 33}, "wrong FPU destination")
    check(waiting and all(r["io_ibuffer_if_ctrl_reg_idx2"] == 33 for _, r in waiting),
          "store not consuming v33")
    check(issue[0][0] < wb[0][0] < waiting[0][0], "unexpected event order")
    if stalled:
        check(not store, "store issued despite a pending read")
        check(waiting[-1][0] == seq[-1][0] and waiting[-1][0] > waiting[0][0], "empty or brief wait")
        tail = [r for t, r in seq if t >= waiting[0][0]]
        check(all(r["io_ibuffer_if_ctrl_pc"] == CONSUMER and r["read3"] == r["io_delay"] == 1
                  for r in tail), "dependency or hold deasserted within window")
    else:
        check(store and all(r["read3"] == 0 for _, r in waiting), "control should issue the store")
    return dict(issue=issue[0][0], issue_vd=issue[0][1], writeback=wb[0][0], wb_vd=wb[0][1],
                consumer=waiting[0][0], read3=waiting[0][1]["read3"],
                consumer_issue=store[0] if store else None, window_end=seq[-1][0])


def summarize(directory):
    out = {}
    reports = {}
    for name in ("clean-r4", "h01", "h01-r4"):
        stalled = name != "clean-r4"
        report = json.loads((directory / name / "report.json").read_text())
        reports[name] = report
        row, = report["results"]
        check(report["ok"] and row["case"] == "direct33" and not row["timeout"], f"{name} incomplete")
        check(report["expect"] == ("stalled" if stalled else "clean"), "wrong expected outcome")
        check(report["comparator"] == ("legacy" if name == "h01" else "fixed"), "wrong comparator")
        root = directory / name / "direct33"
        code = (root / "kernel.dump").read_text()
        check("800000a4: 7b 60 15 08" in code and "800000a0: 0b 20 00 04" in code,
              "unexpected store or prefix")
        trace = root / "waveform.gvm.fst"
        with subprocess.Popen(["fst2vcd", trace], stdout=subprocess.PIPE, text=True) as proc:
            scope, seq = extract(proc.stdout)
            check(proc.wait() == 0, "failed FST conversion")
        item = analyze_wave(seq, stalled)
        check(item["window_end"] >= report["trace_end"] - 10, "short trace")
        item.update(scope=scope, trace_sha256=digest(trace), alarm=row["alarm_time"], watchdog=row["hang"])
        if name == "h01-r4":
            check(item["writeback"] <= item["alarm"] < item["consumer"] < row["hang"]["time"],
                  "diagnostic is not earlier than the stalled consumer")
            item["lead"] = row["hang"]["time"] - item["alarm"]
        out[name] = item
    for key in ("kernel_sha256", "input_sha256", "pc", "insn"):
        check(len({r["results"][0][key] for r in reports.values()}) == 1, f"different {key}")
    for key in ("backend", "seed", "watchdog", "trace_end", "prefix"):
        check(len({r[key] for r in reports.values()}) == 1, f"different {key}")
    for key in ("issue", "writeback", "wb_vd", "consumer", "watchdog"):
        check(out["h01"][key] == out["h01-r4"][key], f"changed {key}")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(summarize(parser.parse_args().directory), indent=2))
