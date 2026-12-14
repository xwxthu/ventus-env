#!/usr/bin/env python3
"""Relink read-only wrappers for the complete v33 trace of each nn_64k allocation."""
from pathlib import Path
import argparse
import concurrent.futures
import json
import multiprocessing
import os
import re
import resource
import subprocess
import sys

here = Path(__file__).resolve().parent
exp = here.parents[4] / "experiments"
lab = exp.parent / "fork/ventus-env/research/scripts/loads"
sys.path.insert(0, str(lab))
import endprg

builds = {"original": "core-R9-20261214-1040", "candidate": "core-R9-endprg-20261214-1045"}
params = argparse.Namespace(ref=exp / "build-logs/ref-R5-20261212-194737/install")
jobs = [(key, seed, "nn_64k") for key in builds for seed in (10086, 711337)]


def relink(key, base, out):
    dst = out / key
    (dst / "lib").mkdir(parents=True)
    obj, = (exp / f"build-logs/{base}/gpgpu/sim-verilator/build/libVentusGVM").glob("*release*")
    inc, = re.findall(r"^VERILATOR_ROOT\s*=\s*(.*)$", (obj / "Vdut.mk").read_text(), re.M)
    inc = Path(inc) / "include"
    objects = [obj / n for n in ("ventus_rtlsim.o", "libVdut.a", "libverilated.a")]
    lib = dst / "lib/libVentusGVM-withcache.so"
    wraps = ("Cta2Warp", "WarpVRegInit", "InsnDispatch", "VRegWriteback")
    cmd = ["c++", "-O2", "-std=c++20", "-shared", "-fPIC", "-fvisibility=hidden", "-Wl,-z,defs",
           f"-I{obj}", f"-I{inc}", f"-I{inc}/vltstd", here / "observe.cc",
           *(f"-Wl,--wrap=c_GvmDut{s}" for s in wraps), *objects, "-lspdlog", "-lfmt", "-pthread", "-lpthread",
           "-lz", "-latomic", "-llz4", f"-L{params.ref/'lib'}", "-lgvmref", "-o", lib]
    with (dst / "link.log").open("w") as f:
        subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, check=True)
    (dst / "lib/libVentusGVM.so").symlink_to(lib.name)
    setattr(params, key, dst)
    files = [*objects, lib, obj / "Vdut__Dpi.h", params.ref / "lib/libgvmref.so", Path(endprg.__file__),
             Path(os.environ["VENTUS_INSTALL_PREFIX"]) / "lib/libgvm_driver.so", here / "observe.cc", Path(__file__)]
    return dict(link=list(map(str, cmd)), inputs={str(f): endprg.digest(f) for f in files})


if __name__ == "__main__":
    out = Path(sys.argv[1]).resolve()
    out.mkdir()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    endprg.out = out
    endprg.args = params
    _, endprg.cases, _ = endprg.load_runner(out)
    endprg.runner = sys.modules["ventus_regression_test.runner"]
    endprg.runner._active_pids = {}
    plan = dict(jobs=jobs, command=sys.argv, cpus=sorted(os.sched_getaffinity(0)),
                builds={key: relink(key, build, out) for key, build in builds.items()})
    (out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    with concurrent.futures.ProcessPoolExecutor(max_workers=2, mp_context=multiprocessing.get_context("fork")) as pool:
        list(pool.map(endprg.execute, jobs))
