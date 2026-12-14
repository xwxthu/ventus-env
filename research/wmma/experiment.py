#!/usr/bin/env python3
"""Reproducible matrix checks against the assembler, Spike and RTL."""
import argparse
from collections import Counter
import csv
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

from oracle import Tile, vector

ROOT = Path(__file__).resolve().parent
LAYOUTS = list(itertools.product(("row", "col"), repeat=2))
TYPES = (("f16", "f32"), ("f16", "f16"), ("bf16", "f32"), ("tf32", "f32"))
MODERN = [Tile(ab, cd, a, b) for (ab, cd), (a, b) in itertools.product(TYPES, LAYOUTS)]
LEGACY = Tile("f32", "f32", "row", "row")
CONTROLS = ("rvc", "bad-type", "bad-combination", "partial-warp")
MODELS = ("rtl-no-cache", "rtl-with-cache", "gvm-no-cache", "gvm-with-cache")


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for buf in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(buf)
    return h.hexdigest()


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n")


def command(cwd, env, cmd, filename, *, check=True, timeout=30):
    with (cwd / "commands.jsonl").open("a") as trace:
        print(json.dumps({"argv": list(map(str, cmd)), "log": filename,
                          "backend": env.get("VENTUS_BACKEND"),
                          "library_path": env.get("LD_LIBRARY_PATH"),
                          "timeout_seconds": timeout}), file=trace)
    with (cwd / filename).open("wb") as output:
        try:
            return subprocess.run(cmd, env=env, cwd=cwd, stdout=output, stderr=output,
                                  check=check, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            if check:
                raise
            return 124


def build(args, env, key, flags):
    wd = args.out / key
    wd.mkdir()
    src = "rvc.S" if key == "rvc" else "matrix.S"
    linker = args.prefix / "lib/ldscripts/ventus/elf32lriscv.ld"
    command(wd, env, [args.prefix / "bin/clang", "-target", "riscv32", "-mcpu=ventus-gpgpu",
                      *flags, ROOT / "start.S", ROOT / src, "-nostdlib", "-Wl,-T," + str(linker),
                      "-o", "kernel.riscv"], "compile.log")
    command(wd, env, [args.prefix / "bin/llvm-objdump", "-d", "--mattr=+v,+zfinx", "kernel.riscv"],
            "kernel.dump")
    dump = (wd / "kernel.dump").read_text()
    entry = re.search(r"^([0-9a-f]+) <probe>:", dump, re.M).group(1)
    pc = re.search(r"^([0-9a-f]+) <matrix_op>:", dump, re.M).group(1)
    line = next(row for row in dump.splitlines() if row.startswith(pc + ":"))
    word = int.from_bytes(bytes.fromhex(line.split(":")[1].strip()[:11]), "little")
    return wd, entry, pc, word


def run_one(args, env, compiled, model, stimulus, data, expected):
    wd, entry, pc, word = compiled
    here = wd / stimulus / model
    here.mkdir(parents=True)
    (here / "kernel.riscv").symlink_to("../../kernel.riscv")
    raw = struct.pack("<192I", *data)
    (here / "input.bin").write_bytes(raw)
    (here / "expected.bin").write_bytes(struct.pack("<64I", *expected))
    run_env = dict(env)
    if model == "direct":
        cmd = [args.out / "direct", f"{word:08x}"]
        result = here / "direct.bin"
    else:
        backend = "spike" if model in ("stock", "fixed") else model
        run_env["VENTUS_BACKEND"] = backend
        if backend == "spike":
            run_env["LD_LIBRARY_PATH"] = os.pathsep.join(
                [str(args.variants / model), str(args.prefix / "lib")])
        cmd, result = [args.out / "loader", entry], here / "result.bin"
    rc = command(here, run_env, cmd, "sim.log", check=False, timeout=10)
    log = (here / "sim.log").read_text(errors="replace")
    blob = result.read_bytes() if result.exists() else b""
    gvm = [s for s in log.splitlines() if "GVM ERROR[" in s]
    record = dict(case=wd.name, stimulus=stimulus, model=model, pc="0x" + pc,
                  insn=f"0x{word:08x}", rc=rc, mismatches=None, first=None,
                  gvm_errors=len(gvm), gvm_retired=any("GVM retire:" in line and f"pc: 0x{pc}, insn: 0x{word:08x}" in line
                                  for line in log.splitlines()),
                  tail16=None, cause=None)
    if model in ("stock", "fixed"):
        loaded = (here / "libraries.txt").read_text()
        required = args.variants / model / "libspike_main.so"
        if str(required) not in loaded.splitlines():
            raise RuntimeError(f"{required} was not loaded")
    if "UNDEFINED INSTRUCTION" in log and "0x" + pc in log:
        record["status"] = "undefined_rtl"
    elif rc != 0:
        record["status"] = "timeout" if rc == 124 else "process_error"
    elif len(blob) != (256 if model == "direct" else 1024) or (model != "direct" and blob[:768] != raw):
        record["status"] = "buffer_error"
    else:
        actual = struct.unpack("<64I", blob[-256:])
        if actual[0] == 0x74726170:
            status = "trap" if actual[2] == int(pc, 16) else "unexpected_trap"
            if wd.name == "warm-rvc" and actual[2] == int(pc, 16) + 2:
                status = "split_instruction"
            record.update(status=status,
                          cause=actual[1], first=f"tval=0x{actual[3]:08x}")
        else:
            diffs = [(i, value, ref) for i, (value, ref) in enumerate(zip(actual, expected)) if value != ref]
            record.update(status="mismatch" if diffs else "match", mismatches=len(diffs))
            if diffs:
                i, value, ref = diffs[0]
                record["first"] = f"word[{i}]={value:08x} expected={ref:08x}"
            if wd.name == "vftta.vv":
                record["tail16"] = f"{actual[16]:08x}..{actual[31]:08x}"
    save(here / "record.json", record)
    return record


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ("env", "prefix", "variants", "out"):
        p.add_argument("--" + flag, type=lambda s: Path(s).resolve(), required=True)
    p.add_argument("--no-rtl", action="store_true")
    args = p.parse_args()
    out = args.out
    out.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VENTUS_", "GVM_"))}
    env.update(VENTUS_VERILATOR_SEED="10086", VENTUS_SPIKE_LOG="0", TMPDIR=str(out),
               VENTUS_INSTALL_PREFIX=str(args.prefix), LD_LIBRARY_PATH=str(args.prefix / "lib"))
    files = [args.variants / mode / "libspike_main.so" for mode in ("stock", "fixed")]
    files += [args.prefix / "lib" / f for f in ("libventus_driver.so", "libspike_driver.so")]
    if not args.no_rtl:
        files += [args.prefix / "lib" / f"libVentus{backend}-{cache}.so"
                  for backend in ("GVM", "RTL") for cache in ("nocache", "withcache")]
    save(out / "manifest.json", {
        "argv": sys.argv, "seed": 10086, "sha256": {str(f): sha(f) for f in files},
        "sources": {k: subprocess.check_output(["git", "-C", args.env / k, "rev-parse", "HEAD"],
                                                text=True).strip()
                    for k in ("spike", "gpgpu", "gpgpu/dependencies/fpuv2", "llvm", "driver")}})
    command(out, env, ["c++", "-std=c++17", "-O2", "-I", args.prefix / "include", ROOT / "loader.cc",
                       "-L", args.prefix / "lib", "-lventus_driver", "-o", "loader"], "loader.log")
    command(out, env, ["c++", "-std=c++17", "-O2", "-ffp-contract=off", "-I", args.env / "spike/riscv",
                       ROOT / "direct.cc", "-o", "direct"], "direct.log")
    records = []
    rtl = () if args.no_rtl else MODELS
    for t in [LEGACY, *MODERN]:
        compiled = build(args, env, t.name, ["-DLEGACY"] if t.legacy else ["-DOP=" + t.name])
        if compiled[3] != t.opcode:
            raise ValueError(f"unexpected opcode for {t.name}")
        for stimulus in (("exact", "boundary", "cancel", "small") if t.legacy else ("exact", "boundary")):
            data, ref, hw = vector(t, stimulus)
            models = ["stock", "fixed"]
            if not t.legacy:
                models.append("direct")
            if t.legacy or (t == MODERN[0] and stimulus == "exact"):
                models.extend(rtl)
            for model in models:
                expected = hw if model in MODELS and t.legacy else ref
                records.append(run_one(args, env, compiled, model, stimulus, data, expected))
    warm_tile = Tile("f16", "f16", "row", "col")
    compiled = build(args, env, "warm-rvc", ["-DOP=" + warm_tile.name, "-DWARM_RVC"])
    data, ref, _ = vector(warm_tile, "exact")
    for model in ("stock", "fixed"):
        records.append(run_one(args, env, compiled, model, "exact", data, ref))
    for name, flags in zip(CONTROLS, ([], ["-DINVALID=0x3062340a"], ["-DINVALID=0x2062240a"],
                                      ["-DOP=" + MODERN[1].name, "-DPARTIAL"])):
        compiled = build(args, env, name, flags)
        for model in ("stock", "fixed"):
            records.append(run_one(args, env, compiled, model, "control", [0] * 192,
                                   [9] + [0xd15ea5ed] * 63))
    with (out / "results.csv").open("w") as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    counts = Counter((r["model"], r["status"]) for r in records)
    summary = {"/".join(key): val for key, val in sorted(counts.items())}
    save(out / "summary.json", summary)
    print(summary)
    # Keep regressions strict for the patched simulator and the isolated reference.
    for row in records:
        if row["case"] == LEGACY.name:
            if row["status"] != "match":
                return 1
            if row["model"].startswith("gvm-"):
                if not row["gvm_retired"] or row["gvm_errors"] != int(row["stimulus"] == "cancel"):
                    return 1
        elif row["case"] in CONTROLS[1:]:
            if row["status"] != "trap" or row["cause"] != 2:
                return 1
        elif row["model"] in ("fixed", "direct") or row["case"] == "rvc":
            if row["status"] != "match":
                return 1
        elif row["status"] in ("process_error", "timeout", "unexpected_trap", "buffer_error"):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
