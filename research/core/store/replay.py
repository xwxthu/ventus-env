#!/usr/bin/env python3
"""Replay a complete run.py --force suite on a later Core with terminal drain and cache enabled."""
import argparse
import json
import os
from pathlib import Path
import resource
import shutil

from run import execute, loaded, inspect
from relink import digest, relink


def check(condition, context):
    if not condition:
        raise ValueError(context)


def replay(source, out, overlay, prefix, ref, cache):
    original = json.loads((source/"summary.json").read_text())
    check(original["ok"] and len(original["results"]) == 16, source)
    out.mkdir(parents=True)
    backend = original["backend"]
    name = "libVentusGVM-" + ("nocache" if backend == "gvm-no-cache" else "withcache") + ".so"
    relink(overlay, ref, backend, out/"instrumented")
    models = [overlay/"lib"/name, out/"instrumented/lib"/name]
    required = [prefix/"lib/libventus_driver.so", prefix/"lib/libgvm_driver.so", ref/"lib/libgvmref.so"]
    objects = [source/"loader",source/"summary.json",Path(__file__),*models,*required]
    report = dict(source=str(source), backend=backend, seed=original["seed"], cache=cache,
                  digests={str(p):digest(p) for p in objects}, results={})
    env = {k:v for k,v in os.environ.items() if not k.startswith(("VENTUS_","GVM_","STORE_TEST_","LD_"))}
    env.update(VENTUS_INSTALL_PREFIX=str(prefix), VENTUS_VERILATOR_SEED=str(original["seed"]),
               VENTUS_BACKEND=backend, VENTUS_SPIKE_LOG="0", TMPDIR=str(out),
               VENTUS_GVM_DRAIN="1", VENTUS_GVM_DISASM_CACHE=str(int(cache)))
    for label, base in original["results"].items():
        wd = out/label
        wd.mkdir()
        for file in ("input.bin","kernel.riscv"):
            shutil.copyfile(source/label/file, wd/file)
        forced, fault = base["instrumented"], base["fault"]
        model = models[int(forced)]
        runtime = dict(env, LD_LIBRARY_PATH=os.pathsep.join(str(p) for p in (model.parent,ref/"lib",prefix/"lib")),
                       VENTUS_GVM_STORE=str(int(base["store_enabled"])), VENTUS_GVM_COVERAGE=str(wd/"metrics.jsonl"))
        if fault:
            runtime["STORE_TEST_FAULT"] = fault
        execute([source/"loader","80000010"],wd,runtime,"sim.log")
        loaded(wd,[*required,model])
        result = inspect(wd,backend,base["program"],forced,base["store_enabled"],fault)
        check(result["ok"], wd)
        for key in ("requests","kernel_sha256","result_sha256","changed_from_clean"):
            check(result[key] == base[key], (wd, key))
        counts = json.loads((wd/"metrics.jsonl").read_text())
        t = counts["totals"]
        check(counts["drain_enabled"] and counts["drain_completed"] == counts["endprg"] == 1, wd)
        check(counts["disasm_cache"] == cache and counts["disasm_hits"] + counts["disasm_scans"] == t["retired"], wd)
        check(t["tracked"] == t["retired"] and t["compared"] == t["pics"] and not counts["drain_pending"], wd)
        report["results"][label] = dict(totals=t, result=result, metrics_sha256=digest(wd/"metrics.jsonl"))
        print(backend, label, t["retired"], t["compared"], t["failed"], flush=True)
    (out/"report.json").write_text(json.dumps(report,indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source","out","overlay","prefix","ref"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--cache", action="store_true")
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_CORE, (0,0))
    replay(*(p.resolve() for p in (args.source,args.out,args.overlay,args.prefix,args.ref)),args.cache)
