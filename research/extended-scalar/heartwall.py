#!/usr/bin/env python3
"""Replay heartwall_1 with controls and two interventions on the checker input."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import json
import multiprocessing
import os
from pathlib import Path
import resource
import sys

from build import BUILD, HERE, REPO, REF, sha, command
from check import MODES, LIBS, PREFIX, regression

CASE = "heartwall_1"
ORIGINAL = BUILD.parent / "runs/heartwall-20261215"
CPUS = {"nocache": [*range(60, 64), *range(188, 192)], "withcache": [*range(124, 128), *range(252, 256)]}


def launch(out, cache, version):
    label = f"{version}-{cache}"
    wd = out / label
    wd.mkdir()
    directed = out.parent / "directed" / version / cache
    backend = "gvm-" + MODES[cache]
    source = ORIGINAL / backend / "pairs.csv"
    with source.open() as stream:
        targets = [(int(x["sm"]), int(x["hw_warp"]), int(x["dispatch"]), int(x["wg"]) % 3)
                   for x in csv.DictReader(stream)]
    assert len(targets) == len({row[:3] for row in targets}) == 408
    assert [sum(row[3] == m for row in targets) for m in range(3)] == [136] * 3
    (wd / "events.inc").write_text("".join("{%d,%d,%d,%d},\n" % x for x in targets))
    cmd = json.loads((directed / "link.log.json").read_text())
    cmd[cmd.index(str(HERE / "observe.cc"))] = HERE / "heartwall.cc"
    cmd.insert(1, f"-I{wd}")
    lib = wd / f"libVentusGVM-{cache}.so"
    cmd[-1] = lib
    command(wd, "link", cmd)
    assert ("libVdut.a(gvm.o)" in (wd / "link.map").read_text()) == (version == "r12")
    (wd / "libVentusGVM.so").symlink_to(lib.name)
    log = out / "logs" / label
    log.mkdir(parents=True, exist_ok=True)
    env = dict(VENTUS_BACKEND=backend, VENTUS_GVM_DRAIN="1", VENTUS_GVM_DISASM_CACHE="1", VENTUS_GVM_STORE="1",
               VENTUS_VERILATOR_SEED="10086", HEARTWALL_TRACE=str(wd / "trace.txt"),
               VENTUS_GVM_COVERAGE=str(log / f"{CASE}.jsonl"),
               LD_LIBRARY_PATH=os.pathsep.join((str(wd), str(REF / "lib"), os.environ["LD_LIBRARY_PATH"])))
    files = [source, wd / "events.inc", HERE / "heartwall.cc", Path(__file__).resolve(), *LIBS,
             *(Path(x) for x in cmd if Path(x).is_absolute())]
    plan = dict(affinity=sorted(os.sched_getaffinity(0)), settings=env, hashes={str(p):sha(p) for p in files})
    (wd / "inputs.json").write_text(json.dumps(plan, indent=2) + "\n")
    index = cases.TEST_CASE_INDEX_BY_NAME[CASE]
    cfg = runner.BackendRunConfig(env_backend=backend, name=label, checklist={index}, repeat=1)
    job = runner.TestJob(cfg, index, cases.TEST_CASES[index], 1, 1, 4.0)
    status = runner._run_single_rep(job, dict(os.environ, **env), dict(os.environ))
    (wd / "status.json").write_text(json.dumps(status))
    print(label, status, flush=True)
    assert status == (0, "ok")


def pair(job):
    out, cache = job
    os.sched_setaffinity(0, CPUS[cache])
    for version in ("r12", "r13"):
        launch(out, cache, version)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    out = parser.parse_args().root.resolve() / "heartwall"
    assert PREFIX.samefile(os.environ["VENTUS_INSTALL_PREFIX"])
    out.mkdir()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    _, cases, _ = regression.load_runner(out)
    runner = sys.modules["ventus_regression_test.runner"]
    runner._active_pids = {}
    with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context("fork")) as pool:
        list(pool.map(pair, [(out, cache) for cache in MODES]))
