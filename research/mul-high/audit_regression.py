#!/usr/bin/env python3
"""Verify four R15 build snapshots and compare the 84 raw runs with R13."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
import io
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "extended-scalar"))
from audit import audit_matrix, writes, CYCLES
from audit_spike import VERSION as SPIKE
from build import BUILD, REF, REPO, sha
from loaded import GROUPS

REFERENCE = BUILD.parent / "runs/scalar-r13-20261215"
R13 = "2f5896c0f3bf131791889fded7b135d5e1cc23f4"
R15 = "4ad3237f87636f332ec21710b4e636cd6689b842"
CHANGED = ("ventus/src/pipeline/Multiplier.scala", "ventus/src/pipeline/IntDivMod.scala",
           "sim-verilator/gvm_care_insns.cpp", "sim-verilator-nocache/gvm_care_insns.cpp")
CODES = ("mul", "mulh", "mulhsu", "mulhu", "div", "divu", "rem", "remu")
VCODES = dict(zip((0x25,0x27,0x26,0x24,0x21,0x20,0x23,0x22), CODES))
WORD = re.compile(rb"GVM retire: .*?, insn: 0x([0-9a-fA-F]{8})\b")


def exports(lib):
    symbols = subprocess.check_output(["nm","-D","--defined-only",lib], text=True)
    return sorted(name for name in (line.split()[-1] for line in symbols.splitlines()) if name.startswith("ventus_rtlsim_"))


def check_group(root, group, mode):
    base = root / group
    old = REFERENCE / group
    cache, target = group.split("-")
    tag = "nocache-" if cache == "nocache" else ""
    build = BUILD / f"core-R15-{tag}{target}-20261215"
    lib = build / "overlay/lib" / f"libVentus{target.upper()}-{cache}.so"
    prev_lib = (BUILD / ("scalar-r13-20261215" if target=="gvm" else f"core-R12-{tag}rtl-20261214")
                / "overlay/lib" / lib.name)
    simulated = exports(lib)
    assert simulated and simulated == exports(prev_lib), lib
    assert (build / "source.rev").read_text().strip() == R15
    assert (build / "spike.rev").read_text().strip() == SPIKE
    header = "gvmref/gvmref_interface.h"
    assert (build / "spike" / header).read_bytes() == (REF.parent / "spike" / header).read_bytes()
    assert (build / "modules.txt").read_text().strip()
    for label in (build / "exit-code", base/"exit-code", base/"runner-exit", root/f"{group}.exit"):
        assert label.read_text().strip() == "0", label
    subprocess.run(["sha256sum", "--quiet", "-c", "libraries.sha256"], cwd=build, check=True)
    for rel in CHANGED:
        source = subprocess.check_output(["git", "show", f"{R15}:{rel}"], cwd=REPO/"gpgpu")
        assert source == (build / "gpgpu" / rel).read_bytes(), (build,rel)
    impl = "sim-verilator-nocache" if cache == "nocache" else "sim-verilator"
    generated = build / "gpgpu" / impl / "build/generated" / target
    hardware = [generated / "dut.v"] if target=="rtl" else [
        generated / "verilog-out" / fn for fn in ("IntDivMod.sv","ArrayMultiplier.sv")]
    assert all(p.stat().st_size>0 for p in hardware)
    current = json.loads((base / "inputs.json").read_text())
    assert current["variant"] == group and current["build"] == str(build)
    for file, digest in current["hashes"].items():
        assert sha(Path(file)) == digest, file
    plan = json.loads((base/"plan.json").read_text())
    previous = json.loads((old/"plan.json").read_text())
    assert plan["logs"] == previous["logs"] and len(set(plan["logs"])) == 21
    assert all(Path(name).parent.name == mode for name in plan["logs"])
    assert plan["coverage"] and plan["settings"] == previous["settings"]
    assert plan["seed"] == previous["seed"] == 10086 and plan["reference"] == str(REF)
    assert (base / "finished").is_file()
    for key, file in (("reference","reference"), ("prefix","libraries")):
        subprocess.run(["sha256sum","--quiet","-c",base/f"{file}.sha256"],cwd=Path(plan[key])/"lib",check=True)
    observed = json.loads((root/f"{group}.loaded.json").read_text())
    assert Path(observed["log"]).parent.name == mode
    with (base/observed["log"]).open("rb") as stream:
        assert f"REP_CWD: {observed['cwd']}\n".encode() in stream.read(65536)
    required = [lib] if target == "rtl" else [lib, REF/"lib/libgvmref.so"]
    assert observed["loaded"] == {str(p):sha(p) for p in required}
    records = json.loads((base / "records.json").read_text())
    original = json.loads((old / "records.json").read_text())
    assert plan["logs"] == [r["log"] for r in records] == [r["log"] for r in original]
    info = dict(library=str(lib), sha256=sha(lib), exports=simulated,
                rtl={str(p):sha(p) for p in hardware}, sample=observed["log"])
    return info, [(base,r,old,o) for r,o in zip(records,original)]


def arithmetic(path):
    # Count the actual retirement trace using instruction bits, independently
    # of the checker's textual disassembly and comparison tables.
    counts = Counter()
    with path.open("rb",buffering=1<<20) as stream:
        for line in stream:
            if b"GVM retire:" not in line:
                continue
            m = WORD.search(line)
            assert m, (path,line[:250])
            word = int(m[1],16)
            if word & 0xfe00007f == 0x02000033:
                counts[CODES[(word >> 12) & 7]] += 1
            elif word & 127 == 0x57 and (word >> 12) & 7 in (2,6) and word >> 26 in VCODES:
                counts["v"+VCODES[word >> 26]+(".vv" if (word >> 12)&7 == 2 else ".vx")] += 1
    return counts


def check_one(job):
    base, rec, old, original = job
    path = base / "logs" / rec["log"]
    result = audit_matrix.check_row((base,rec,True))
    assert result["host_ok"] and not result["alarms"] and not result.get("missing"), path
    with path.open("rb") as stream:
        assert b"[INFO] Verilator seed: 10086" in stream.read(65536)
        stream.seek(max(0,path.stat().st_size-(4<<20)))
        result["cycles"] = int(CYCLES.findall(stream.read())[-1])
    if "event" not in result:
        return result
    current = json.loads(path.with_suffix(".jsonl").read_text())
    previous_path = (old / "logs" / rec["log"]).with_suffix(".jsonl")
    assert sha(previous_path) == original["coverage_sha256"]
    previous = json.loads(previous_path.read_text())
    result["rtl"] = writes(path,current)
    result["arithmetic"] = arithmetic(path)
    old_log = old / "logs" / rec["log"]
    assert sha(old_log) == original["sha256"]
    result["old_arithmetic"] = arithmetic(old_log)
    current.pop("pid")
    previous.pop("pid")
    result["changed"] = [k for k in sorted(set(previous)|set(current)) if previous.get(k)!=current.get(k)]
    return result


def audit(root, workers):
    tasks = []
    builds = {}
    for group,mode in zip(GROUPS, audit_matrix.MODES):
        builds[group], group_jobs = check_group(root,group,mode)
        tasks.extend(group_jobs)
    assert len(tasks) == 84
    with ProcessPoolExecutor(workers) as pool:
        rows = list(pool.map(check_one,tasks))
    reference = json.loads((REFERENCE/"summary.json").read_text())
    assert reference["source"] == R13 and len(reference["rows"]) == len(rows)
    differences = {}
    for row,prior in zip(rows,reference["rows"]):
        assert row["log"] == prior["log"]
        for key in ("issued","cycles"):
            row[f"old_{key}"] = prior[key]
            if row[key] != prior[key]:
                differences.setdefault(row["log"],{})[key] = [prior[key],row[key]]
        if row.get("changed"):
            differences.setdefault(row["log"],{})["counters"] = row["changed"]
        if row.get("arithmetic") != row.get("old_arithmetic"):
            differences.setdefault(row["log"],{})["arithmetic"] = [row["old_arithmetic"], row["arithmetic"]]
    gvm = [r for r in rows if "event" in r]
    assert len(gvm)==42
    totals = {key:sum(r[key] for r in gvm) for key in audit_matrix.SUMS}
    hardware = {key:sum(r["rtl"][key] for r in gvm) for key in ("true_zero","scalar_nonzero","loads","extended")}
    opcodes = sum((r["arithmetic"] for r in gvm),Counter())
    prior_opcodes = sum((r["old_arithmetic"] for r in gvm),Counter())
    return dict(revision=R15, reference=R13, archive=str(root), builds=builds, host_ok=sum(r["host_ok"] for r in rows),
                cases=84, gvm=len(gvm), exports=Counter(r["event"] for r in gvm), totals=totals, errors={}, rtl=hardware,
                arithmetic=opcodes, old_arithmetic=prior_opcodes, changed=differences, rows=rows)


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("matrix",type=Path)
    parser.add_argument("--verify",action="store_true")
    parser.add_argument("--jobs",type=int,default=8)
    args = parser.parse_args()
    root = args.matrix.resolve()
    data = audit(root,args.jobs)
    buffer = io.StringIO()
    fields = ("log","host_ok","issued","cycles","old_issued","old_cycles","tracked","compared","failed",
              "pending","unretired","unknown","loads_compared","vreg_compared_lanes","event","sha256")
    writer = csv.DictWriter(buffer,fieldnames=fields,extrasaction="ignore",lineterminator="\n")
    writer.writeheader()
    writer.writerows(data["rows"])
    for name,value in (("summary.json",json.dumps(data,indent=2)+"\n"),("matrix.csv",buffer.getvalue())):
        if args.verify:
            assert value == (root/name).read_text(), name
        else:
            with (root/name).open("x") as stream:
                stream.write(value)
    print(json.dumps({k:v for k,v in data.items() if k not in ("rows","builds")},indent=2))


if __name__ == "__main__":
    main()
