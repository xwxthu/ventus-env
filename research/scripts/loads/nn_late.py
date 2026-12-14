#!/usr/bin/env python3
"""Replay the first slot overlap in nn_64k using a test-only VReg wrapper.

Run once per --flip control, in independent output directories. --verify
rechecks a previously captured log and result without any simulated execution.
"""
import argparse
import json
import os
from pathlib import Path
import re
import resource
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from regression import load_runner, parse
sys.path.insert(0, str(HERE.parents[1] / "core/store"))
from relink import digest, one
from run import execute


def launch(out, overlay, ref, flip, initial=False):
    out.mkdir()
    _, cases, _ = load_runner(out)
    runner = sys.modules["ventus_regression_test.runner"]
    runner._active_pids = {}
    prefix = Path(os.environ["VENTUS_INSTALL_PREFIX"])
    obj = one((overlay.parent / "gpgpu/sim-verilator/build/libVentusGVM").glob("*release*"))
    inc = Path(one(re.findall(r"^VERILATOR_ROOT\s*=\s*(.*)$", (obj / "Vdut.mk").read_text(), re.M))) / "include"
    objects = [obj / n for n in ("ventus_rtlsim.o", "libVdut.a", "libverilated.a")]
    lib = out / "libVentusGVM-withcache.so"
    command = ["c++", "-O2", "-std=c++20", "-shared", "-fPIC", "-fvisibility=hidden", "-Wl,-z,defs",
               f"-I{obj}", f"-I{inc}", f"-I{inc}/vltstd", HERE / "nn_late.cc",
               "-Wl,--wrap=c_GvmDutVRegWriteback", *objects, "-lspdlog", "-lfmt", "-pthread", "-lpthread",
               "-lz", "-latomic", "-llz4", f"-L{ref/'lib'}", "-lgvmref", "-o", lib]
    if initial:
        command[1:1] = [HERE / "initial.cc", "-Wl,--wrap=c_GvmDutCta2Warp",
                        "-Wl,--wrap=c_GvmDutWarpVRegInit"]
    execute(command, out, os.environ, "link.log")
    (out / "libVentusGVM.so").symlink_to(lib.name)
    files = [*objects, lib, ref / "lib/libgvmref.so", prefix / "lib/libgvm_driver.so", Path(__file__), HERE / "nn_late.cc"]
    if initial:
        files.append(HERE / "initial.cc")
    (out / "config.json").write_text(json.dumps(dict(flip=flip, seed=10086, link=list(map(str, command)),
        hashes={str(p.resolve()): digest(p) for p in files}), indent=2))
    backend = "gvm-with-cache"
    idx = cases.TEST_CASE_INDEX_BY_NAME["nn_64k"]
    cfg = runner.BackendRunConfig(backend, backend, {idx}, 1)
    job = runner.TestJob(cfg, idx, cases.TEST_CASES[idx], 1, 1, 1.0)
    (out / "logs" / backend).mkdir(parents=True)
    env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join((str(out), str(ref / "lib"), os.environ["LD_LIBRARY_PATH"])),
               VENTUS_BACKEND=backend, VENTUS_VERILATOR_SEED="10086", VENTUS_GVM_DRAIN="1", VENTUS_GVM_STORE="1",
               VENTUS_GVM_DISASM_CACHE="1", VENTUS_GVM_COVERAGE=str(out / "metrics.jsonl"))
    env.pop("NN_LATE_FLIP", None)
    if flip:
        env["NN_LATE_FLIP"] = "1"
    rc, tag = runner._run_single_rep(job, env, dict(os.environ))
    (out / "runner.json").write_text(json.dumps(dict(rc=rc, tag=tag)))


def audit(out):
    flip = int(json.loads((out / "config.json").read_text())["flip"])
    assert json.loads((out / "runner.json").read_text()) == dict(rc=0, tag="ok")
    path = out / "logs/gvm-with-cache/nn_64k.log"
    data = parse(path)
    assert data["rc"] == "0" and data["result"] == "ok"
    marker = "GVM late VReg: sm_id=0 hw_warp=0 old_wg=8 old_warp=0 id=223 pc=0x80000164 new_wg=5 new_warp=1"
    target = f"NN_LATE site=0/0/223 v=33 lane=11 before=00000000 after=0000000{flip}"
    with path.open(errors="replace") as log:
        hits = [(i, line.strip()) for i, line in enumerate(log, 1)
                if marker in line or "NN_LATE" in line or "GVM ERROR" in line]
    assert len(hits) == 2 + flip, hits[:4]
    assert marker in hits[0][1] and target in hits[1][1], hits
    assert data["alarms"] == ({"ERROR[VREG]": 1} if flip else {})
    if flip:
        error = hits[-1][1]
        assert "software_wg_id 8, software_warp_id 0, dispatch_id 223, pc 0x80000164" in error, error
        assert "vreg_idx 33, vec_element_idx 11, DUT value: 0x00000001, REF value: 0x00000000" in error
    s = json.loads((out / "metrics.jsonl").read_text())
    t = s["totals"]
    assert s["drain_completed"] == s["drain_started"] == s["endprg"] > 0
    assert s["late_vreg_received"] == s["late_vreg_expected"] >= s["overlap_reuses"] > 0
    assert not any(t[k] for k in ("unknown", "pending", "unretired"))
    assert t["failed"] == s["vreg_failed_lanes"] == flip
    return dict(flip=flip, signals=hits, compared=t["compared"], failed=t["failed"],
                reuses=s["overlap_reuses"], late=s["late_vreg_received"], sha256=data["sha256"])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires asserts")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--overlay", type=Path)
    p.add_argument("--ref", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--flip", action="store_true")
    p.add_argument("--initial", action="store_true", help="Capture CTA-to-warp mapping and v33 lane 0")
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    out = args.out.resolve()
    if not args.verify:
        launch(out, args.overlay.resolve(), args.ref.resolve(), args.flip, args.initial)
    print(json.dumps(audit(out), indent=2))
