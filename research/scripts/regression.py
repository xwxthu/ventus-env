#!/usr/bin/env python3
"""Archive the upstream four-mode matrix and independently count GVM events."""
import argparse
import collections
import csv
import datetime
import hashlib
import importlib.util
import json
import multiprocessing
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
MATRIX = ("rtl-no-cache:rtl-no-cache;gvm-no-cache:rtl-no-cache;"
          "rtl-with-cache:rtl-with-cache;gvm-with-cache:rtl-with-cache")
ALARM = re.compile(rb"GVM (ERROR\[[^\]]+\]|INTERNAL error|WARN\[[^\]]+\])", re.I)
DURATION = re.compile(r"(?:(\d+)h )?(?:(\d+)m )?(\d+(?:\.\d+)?)s")


def seconds(text):
    match = DURATION.fullmatch(text)
    if match:
        return round(sum(float(v or 0)*scale for v, scale in zip(match.groups(), (3600, 60, 1))), 3)


def parse(path):
    digest, alarms = hashlib.sha256(), collections.Counter()
    summary, first, offset, start, retire = {}, {}, 0, False, 0
    with path.open("rb") as stream:
        for line in stream:
            digest.update(line)
            if b"GVM " in line:
                retire += int(b"GVM retire:" in line)
                event = ALARM.search(line)
                if event:
                    code = event[1].decode(errors="replace")
                    alarms[code] += 1
                    first.setdefault("warning" if code.startswith("WARN") else "error",
                                     (offset, line.strip()[:1024].decode(errors="replace")))
            if start:
                key, _, value = line.decode(errors="replace").strip().partition(": ")
                if value:
                    summary[key] = value
            if b"=== Regression Run Summary ===" in line:
                start = True
            offset += len(line)
    rss = re.search(r"(\d+) KiB", summary.get("peak_rss", ""))
    result, rc = summary.get("result", "incomplete"), summary.get("return_code", "")
    if not rc or not rss or not summary.get("cpu_time_total"):
        result = "incomplete"
    return dict(sha256=digest.hexdigest(), result=result, rc=rc,
                total_s=seconds(summary.get("total_wall", "")),
                execute_s=seconds(summary.get("execute_wall", "")),
                cpu_s=seconds(summary.get("cpu_time_total", "")), peak_kib=int(rss[1]) if rss else None,
                retire_log_lines=retire, alarms=dict(alarms), first=first,
                gvm_error="error" in first, gvm_warning="warning" in first)


def analyze(out):
    plan = json.loads((out / "plan.json").read_text())
    expected = plan["logs"]
    rows, counts = [], collections.defaultdict(collections.Counter)
    for name in expected:
        path = out / "logs" / name
        stats = counts[name.split("/")[0]]
        stats["planned"] += 1
        if not path.exists():
            stats["missing"] += 1
            rows.append(dict(log=name, result="missing"))
            continue
        row = parse(path)
        if plan.get("coverage") and name.split("/")[0].endswith("-gvm"):
            coverage = path.with_suffix(".jsonl")
            row["coverage_instances"] = 0
            if coverage.is_file():
                try:
                    samples = [json.loads(line) for line in coverage.read_text().splitlines()]
                    if samples and all(x.get("schema") == "ventus.gvm.coverage" for x in samples):
                        row["coverage_instances"] = len(samples)
                        row["coverage_sha256"] = hashlib.sha256(coverage.read_bytes()).hexdigest()
                except (ValueError, AttributeError):
                    pass
            stats["without_coverage"] += int(not row["coverage_instances"])
        stats[row["result"]] += 1
        stats["logs_with_error"] += row["gvm_error"]
        stats["logs_with_warning"] += row["gvm_warning"]
        stats["ok_with_error"] += int(row["result"] == "ok" and row["gvm_error"])
        rows.append(dict(log=name, **row))
    (out / "records.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2)+"\n")
    (out / "counts.json").write_text(json.dumps(counts, indent=2)+"\n")
    with (out / "records.csv").open("w", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v) if isinstance(v, dict) else v for k, v in row.items()})
    return int(any(r["result"] != "ok" or r["rc"] != "0" or r["gvm_error"] or r.get("coverage_instances") == 0 for r in rows))


def load_runner(out):
    # Keep upstream scheduling and timeouts. Redirect LOG_DIR before any worker can
    # remove old logs. The Linux fork start method inherits these module attributes.
    spec = importlib.util.spec_from_file_location("entry", ROOT / "regression-test.py")
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    main = entry.load_main()
    mods = [sys.modules[entry.PACKAGE_NAME+"."+mod] for mod in ("cases", "cli", "runner")]
    for mod in mods:
        mod.LOG_DIR = out / "logs"
    return main, mods[0], sys.modules[entry.PACKAGE_NAME+".options"]


def now():
    return datetime.datetime.now().astimezone().isoformat()


def launch(out, args):
    if multiprocessing.get_start_method() != "fork":
        raise SystemExit("Linux fork multiprocessing is required for isolated worker logs.")
    main, cases, options = load_runner(out)
    runner = sys.modules["ventus_regression_test.runner"]
    execute = runner._run_single_rep
    def isolated(job, env, compile_env):
        env.pop("VENTUS_GVM_COVERAGE", None)
        env["VENTUS_VERILATOR_SEED"] = str(args.seed + job.run_idx - 1)
        if args.coverage and job.backend.env_backend.startswith("gvm-"):
            path = runner._run_log_path(job.backend.name, job.testcase.name, job.run_idx, job.total_reps)
            env["VENTUS_GVM_COVERAGE"] = str(path.with_suffix(".jsonl"))
        return execute(job, env, compile_env)
    runner._run_single_rep = isolated
    logs = []
    for mode in MATRIX.split(";"):
        backend = options.normalize_backend(mode.split(":")[0])
        for idx in cases.selected_case_indices_for_backend(backend.env_backend, range(len(cases.TEST_CASES))):
            for i in range(1, args.repeat+1):
                suffix = f".run{i}" if args.repeat > 1 else ""
                logs.append(f"{backend.log_name}/{cases.TEST_CASES[idx].name}{suffix}.log")
    params = ["--matrix", MATRIX, "--repeat", str(args.repeat), "-j", str(args.jobs),
              "--progress", "ci", "--numactl", args.numa, "--timeout-scale", str(args.timeout_scale)]
    plan = dict(start=now(), args=params, prefix=os.getenv("VENTUS_INSTALL_PREFIX"),
                cpus=sorted(os.sched_getaffinity(0)), load=os.getloadavg(), logs=logs,
                seed=args.seed, coverage=args.coverage, overlay=str(args.overlay.resolve()) if args.overlay else None)
    plan["settings"] = {k: os.environ[k] for k in ("VENTUS_GVM_STORE", "VENTUS_GVM_DRAIN", "VENTUS_GVM_DISASM_CACHE") if k in os.environ}
    plan["reference"] = str(args.reference.resolve()) if args.reference else None
    (out / "plan.json").write_text(json.dumps(plan, indent=2)+"\n")
    if args.dry_run:
        return 0
    if not plan["prefix"] or not (Path(plan["prefix"]) / "lib/libpocl.so").exists():
        raise SystemExit("Load env.sh with a built VENTUS_INSTALL_PREFIX first.")
    for name, cmd in [("head", "git rev-parse HEAD"), ("modules", "git submodule status --recursive"),
                      ("status", "git status --short --ignore-submodules=none"), ("cpu", "lscpu")]:
        (out / (name+".txt")).write_bytes(subprocess.check_output(cmd.split(), cwd=ROOT))
    libs = Path(plan["prefix"]) / "lib"
    with (out / "libraries.sha256").open("w") as fp:
        files = sorted(p.name for p in libs.glob("*.so") if p.name.startswith(("libVentus", "libgvm", "libpocl", "libventus")))
        if files:
            subprocess.run(["sha256sum", *files], cwd=libs, stdout=fp, check=True)
    if args.reference:
        lib = args.reference.resolve()/"lib"
        with (out/"reference.sha256").open("w") as fp:
            subprocess.run(["sha256sum", "libgvmref.so"], cwd=lib, stdout=fp, check=True)
        os.environ["LD_LIBRARY_PATH"] = str(lib)+":"+os.environ.get("LD_LIBRARY_PATH", "")
    if args.overlay:
        overlay = args.overlay.resolve()/"lib"
        names = sorted(p.name for p in overlay.glob("*.so"))
        required = ["libVentusGVM-nocache.so", "libVentusGVM-withcache.so"]
        if names == required + ["libVentusGVM.so"]:
            subprocess.run(["cmp", "-s", names[1], names[2]], cwd=overlay, check=True)
        elif names != required:
            raise ValueError("Unexpected GVM libraries")
        if len(list(overlay.iterdir())) != len(names):
            raise ValueError("Expected exactly the two GVM libraries in the overlay")
        with (out/"overlay.sha256").open("w") as fp:
            subprocess.run(["sha256sum", *names], cwd=overlay, stdout=fp, check=True)
        os.environ["LD_LIBRARY_PATH"] = str(overlay)+":"+os.environ.get("LD_LIBRARY_PATH", "")
    sys.argv = ["regression-test.py", *params]
    with (out / "regression.log").open("w") as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
        rc = main()
    (out / "runner-exit").write_text(f"{rc}\n")
    result = analyze(out)
    (out / "finished").write_text(now()+"\n")
    (out / "exit-code").write_text(f"{rc or result}\n")
    return rc or result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--jobs", type=int, default=32)
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--numa", default="auto", choices=["auto", "off", "require"])
    p.add_argument("--timeout-scale", type=float, default=1.0)
    p.add_argument("--overlay", type=Path)
    p.add_argument("--reference", type=Path, help="Isolated Spike prefix with lib/libgvmref.so")
    p.add_argument("--coverage", action="store_true")
    p.add_argument("--seed", type=int, default=10086)
    p.add_argument("--analyze", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    out = args.out.resolve()
    if args.analyze:
        sys.exit(analyze(out))
    if min(args.repeat, args.jobs, args.timeout_scale) <= 0:
        p.error("Repeat, jobs and timeout scale must be positive")
    out.mkdir()
    sys.exit(launch(out, args))
