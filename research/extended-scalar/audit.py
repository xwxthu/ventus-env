#!/usr/bin/env python3
"""Independently reconcile R13 logs, scalar RTL writebacks, and per-case R12 records."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from functools import lru_cache
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from build import BUILD, REPO, HERE, REF, sha
from loaded import GROUPS
sys.path.insert(0, str(REPO / "research/scripts"))
import audit_matrix
from loads.endprg import CYCLES

R12 = BUILD.parent / "runs/core-r10-20261214/r12"
FILTER = (r"^sm +[0-9]+ warp +[0-9]+ 0x[[:xdigit:]]+ 0x[[:xdigit:]]+ (lsu.r )?x *[0-9]+ +"
          r"|GVM retire: .* LW([[:space:]]|$)")
WRITE = re.compile(rb"^sm +(\d+) warp +(\d+) (0x[\da-fA-F]+) (0x[\da-fA-F]+) x *(\d+) +([\da-fA-F]+)")
REQUEST = re.compile(rb"^sm +(\d+) warp +(\d+) (0x[\da-fA-F]+) (0x[\da-fA-F]+) lsu.r x *(\d+) +op ")
RETIRED = re.compile(rb"GVM retire: sm_id: (\d+), hardware_warp_id: (\d+), .*?, pc: (0x[\da-fA-F]+), insn: (0x[\da-fA-F]+) LW\b")


def scalar_table(directory):
    source = (REPO / "gpgpu" / directory / "gvm_care_insns.cpp").read_text()
    section = source.split("#define SCALAR_SINGLE_CMP_INSNS", 1)[1].split("#define", 1)[0]
    return tuple((int(mask, 16), int(word, 16)) for mask, word in re.findall(r"\{(0x\w+), (0x\w+),", section))


TABLE = scalar_table("sim-verilator")
assert TABLE == scalar_table("sim-verilator-nocache") and TABLE


@lru_cache(None)
def selected(insn):
    return any(insn & mask == target for mask, target in TABLE)


def writes(path, counters):
    # The RTL trace contains no dispatch ID. Check dynamic multiplicities
    # grouped by (SM, HW warp, PC, word), never infer equality of payloads.
    zero, nonzero, extended, requests, retirements = (Counter() for _ in range(5))
    sites = Counter()
    first = {}
    with subprocess.Popen(["grep", "-anE", FILTER, str(path)], stdout=subprocess.PIPE,
                          env=dict(os.environ, LC_ALL="C")) as process:
        for raw in process.stdout:
            index, line = raw.split(b":", 1)
            if match := WRITE.match(line):
                insn = int(match[4], 16)
                if not selected(insn):
                    continue
                dest = int(match[5])
                assert dest & 31 == (insn >> 7) & 31, (path, index, line)
                op = str(insn & 127)
                if dest:
                    nonzero[op] += 1
                else:
                    zero[op] += 1
                if dest and dest % 32 == 0:
                    extended[match.groups()[:4]] += 1
                    sites[(match[3].decode(), match[4].decode(), dest)] += 1
                    first.setdefault("writeback", int(index))
            elif match := REQUEST.match(line):
                if int(match[5]) and int(match[5]) % 32 == 0:
                    requests[match.groups()[:4]] += 1
                    first.setdefault("request", int(index))
            elif match := RETIRED.search(line):
                if (int(match[4], 16) >> 7) & 31 == 0:
                    retirements[match.groups()] += 1
                    first.setdefault("retire", int(index))
        assert process.wait() == 0, path
    assert extended == requests == retirements, (path, extended, requests, retirements)
    for op, bucket in counters["by_opcode"].items():
        assert zero[op] == bucket["skipped_x0"], (path, op, zero[op], bucket)
    assert sum(zero.values()) == counters["totals"]["skipped_x0"], path
    loads = counters["by_opcode"].get("3", {})
    assert zero["3"] == 0 and nonzero["3"] == loads.get("tracked", 0) == loads.get("compared", 0), path
    return dict(true_zero=sum(zero.values()), true_zero_by_opcode=dict(zero), scalar_nonzero=sum(nonzero.values()),
                loads=nonzero["3"], extended=sum(extended.values()), first_lines=first,
                sites=[dict(pc=pc, word=word, dest=dest, count=count)
                       for (pc, word, dest), count in sorted(sites.items())])


def group(root, build, name, mode, samples):
    base = root / name
    original = R12 / name
    cache, observer = name.split("-")
    for file in (base / "exit-code", base / "runner-exit", root / f"{name}.exit"):
        assert file.read_text().strip() == "0", file
    plan = json.loads((base / "plan.json").read_text())
    inputs = json.loads((base / "inputs.json").read_text())
    assert plan["reference"] == str(REF) and plan["coverage"] and plan["seed"] == 10086
    assert plan["settings"] == {f"VENTUS_GVM_{key}": "1" for key in ("STORE", "DRAIN", "DISASM_CACHE")}
    assert (base / "finished").is_file() and len(set(plan["logs"])) == 21
    assert plan["logs"] == json.loads((original / "plan.json").read_text())["logs"]
    manifest = dict(inputs["hashes"])
    if observer == "gvm":
        assert plan["overlay"] == str(build / "overlay")
        manifest.update(json.loads((build / cache / "inputs.json").read_text()))
        lib = build / "overlay/lib" / f"libVentusGVM-{cache}.so"
        expected = [lib, REF / "lib/libgvmref.so"]
        link_map = (build / cache / "link.map").read_text()
        assert "libVdut.a(gvm.o)" not in link_map and f"LOAD {build / cache / 'gvm.o'}" in link_map
        subprocess.run(["sha256sum", "--quiet", "-c", base / "overlay.sha256"], cwd=lib.parent, check=True)
    else:
        lib = Path(inputs["build"]) / "overlay/lib" / f"libVentusRTL-{cache}.so"
        expected = [lib]
        assert inputs["build"] == json.loads((original / "inputs.json").read_text())["build"]
    for filename, expected_sha in manifest.items():
        assert sha(Path(filename)) == expected_sha, filename
    for key, desc in (("reference", "reference"), ("prefix", "libraries")):
        subprocess.run(["sha256sum", "--quiet", "-c", base / f"{desc}.sha256"], cwd=Path(plan[key]) / "lib", check=True)
    if samples is not None:
        assert samples[name]
        for entry in samples[name]:
            assert Path(entry["log"]).parent.name == mode
            with (base / entry["log"]).open("rb") as stream:
                assert f"REP_CWD: {entry['cwd']}\n".encode() in stream.read(65536)
            assert entry["loaded"] == {str(p):sha(p) for p in expected}
    records = json.loads((base / "records.json").read_text())
    previous = json.loads((original / "records.json").read_text())
    assert [r["log"] for r in records] == plan["logs"] == [r["log"] for r in previous]
    return [(base, rec, original, old) for rec, old in zip(records, previous)]


def check(job):
    base, rec, original, old = job
    path = base / "logs" / rec["log"]
    row = audit_matrix.check_row((base, rec, True))
    assert row["host_ok"] and not row["alarms"] and not row.get("missing"), path
    with path.open("rb") as fp:
        assert b"[INFO] Verilator seed: 10086" in fp.read(65536)
        fp.seek(max(0, path.stat().st_size - (4 << 20)))
        row["cycles"] = int(CYCLES.findall(fp.read())[-1])
    if "event" not in row:
        return row
    current = json.loads(path.with_suffix(".jsonl").read_text())
    previous_path = (original / "logs" / old["log"]).with_suffix(".jsonl")
    assert sha(previous_path) == old["coverage_sha256"], previous_path
    previous = json.loads(previous_path.read_text())
    row["rtl"] = writes(path, current)
    # Derive the expected change from the new RTL writeback trace. Compare
    # every counter and every opcode, ignoring only process identifiers.
    extra = row["rtl"]["extended"]
    row["added_checks"] = current["totals"]["compared"] - previous["totals"]["compared"]
    assert extra == row["added_checks"], path
    previous.pop("pid")
    current.pop("pid")
    if extra:
        for bucket in (previous["totals"], previous["by_opcode"]["3"]):
            for key in ("pics", "compared", "passed"):
                bucket[key] += extra
            for key in ("skipped", "skipped_x0"):
                bucket[key] -= extra
    assert previous == current, (path, [key for key in previous if previous[key] != current[key]])
    return row


def audit(root, build, jobs):
    samples = None
    if (root / "loaded.json").exists():
        provenance = json.loads((root / "loaded.json").read_text())
        assert provenance["source"] == sha(HERE / "loaded.py")
        samples = provenance["samples"]
    tasks = [task for name, mode in zip(GROUPS, audit_matrix.MODES)
             for task in group(root, build, name, mode, samples)]
    assert len(tasks) == 84
    with ProcessPoolExecutor(jobs) as pool:
        rows = list(pool.map(check, tasks))
    previous = json.loads((R12 / "summary.json").read_text())
    assert [r["log"] for r in rows] == [r["log"] for r in previous["rows"]]
    for row, old in zip(rows, previous["rows"]):
        assert row["issued"] == old["issued"] and row["cycles"] == old["gated_cycles"], row["log"]
    gvm = [r for r in rows if "event" in r]
    assert len(gvm) == 42
    totals = {key:sum(r[key] for r in gvm) for key in audit_matrix.SUMS}
    observation = {key:sum(r["rtl"][key] for r in gvm) for key in ("true_zero", "scalar_nonzero", "loads", "extended")}
    changes = {r["log"]:r["rtl"]["sites"] for r in gvm if r["added_checks"]}
    return dict(revision="r13", source=(build / "source.rev").read_text().strip(), archive=str(root),
                reference=str(R12), host_ok=sum(r["host_ok"] for r in rows), n=len(rows), gvm=len(gvm),
                loaded_samples={name:len(entries) for name,entries in (samples or {}).items()},
                exports=Counter(r["event"] for r in gvm), alarms={}, issues={}, totals=totals, rtl=observation,
                previous_totals=previous["totals"], changes=changes, identical_active_cycles=len(rows), rows=rows)


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    report = audit(root, args.build.resolve(), args.jobs)
    columns = ("log", "host_ok", "issued", "cycles", "tracked", "pics", "compared", "failed", "pending",
               "loads", "loads_compared", "added_checks", "skipped_x0", "event", "sha256")
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(report["rows"])
    output = {"summary.json":json.dumps(report, indent=2) + "\n", "matrix.csv":buffer.getvalue()}
    for name, text in output.items():
        if args.verify:
            assert (root / name).read_text() == text
        else:
            with (root / name).open("x") as fp:
                fp.write(text)
    print(json.dumps({k:v for k,v in report.items() if k != "rows"}, indent=2))


if __name__ == "__main__":
    main()
