#!/usr/bin/env python3
"""Enumerate every 8-bit vfadd.vv destination using one warp and three paired GVM libraries."""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import struct
from types import SimpleNamespace

from cases import Case, WORDS, SENTINEL
from compare import check
from run import ROOT, analyze, build, digest, launch, libraries

ARMS = ("clean-r4", "mask-only", "h01-r4")
PC = "0x80000058"
INPUT = struct.pack("<32I", *WORDS)


class Probe(Case):
    @property
    def scratch(self):
        # Keep the two arithmetic operands and address live across the bad write.
        return tuple(alt if self.low == reg else reg for reg, alt in ((2, 4), (3, 5), (10, 11)))

    @property
    def insn(self):
        src, addend, _ = self.scratch
        return 0x02001057 | (src << 20) | (addend << 15) | (self.low << 7)


def assemble(probe, directory, prefix, env):
    src, addend, ptr = probe.scratch
    check(len({src, addend, ptr, probe.low}) == 4, "register allocation collision")
    source = (ROOT / "probe.S").read_text()
    for old, value in zip((2, 3, 10), probe.scratch):
        source = re.sub(rf"\bv{old}\b", f"v{value}", source)
    (directory / "probe.S").write_text(source)
    linker = prefix / "lib/ldscripts/ventus/elf32lriscv.ld"
    build([prefix / "bin/clang", "-target", "riscv32", "-mcpu=ventus-gpgpu", *probe.flags,
           ROOT / "start.S", "probe.S", "-nostdlib", "-Wl,-T," + str(linker), "-o", "kernel.riscv"],
          directory, env)
    with (directory / "kernel.dump").open("w") as stream:
        build([prefix / "bin/llvm-objdump", "-d", "--mattr=+v,+zfinx", "kernel.riscv"],
              directory, env, stream)


def inspect(probe, directory):
    listing = (directory / "kernel.dump").read_text()
    code = {int(addr, 16): int.from_bytes(bytes.fromhex(word), "little")
            for addr, word in re.findall(r"^([0-9a-f]+):\s*((?:[0-9a-f]{2}\s+){4})", listing, re.M)}
    check("80000034 <probe>:" in listing and "80000058 <subject>:" in listing, "wrong entry")
    check(code[0x80000054] == 0x200b | (probe.prefix << 20), "wrong prefix")
    check(code[0x80000058] == probe.insn, "wrong producer")
    check(code[0x800000a0] == 0x0800607b | (probe.low << 20) | (probe.scratch[2] << 15),
          "wrong store register")
    check(((code[0x80000054] >> 20) << 5) | ((code[0x80000058] >> 7) & 31) == probe.vd,
          "destination differs from code")


def verify(probe, directory, mode, seed, required):
    original = mode == "clean-r4"
    triggered = not original and probe.vd > 31
    alarm = triggered and mode == "h01-r4"
    check((directory / "exit-code").read_text().strip() == "0", f"{directory}: simulator failure")
    mapped = set((directory / "libraries.txt").read_text().splitlines())
    check(all(str(p.resolve()) in mapped for p in required), "wrong library")
    lines = (directory / "sim.log").read_text(errors="replace").splitlines()
    check(any(f"Verilator seed: {seed} (from VENTUS_VERILATOR_SEED)" in line for line in lines),
          "wrong seed")
    diag = analyze(lines, probe, PC)
    check(diag["mask_ok"] and diag["data_ok"] and diag["retired"] == diag["writes"] == 1,
          "missing, repeated or incorrect writeback")
    check(diag["dut_vd"] == (probe.low if triggered else probe.vd), "wrong register")
    check(diag["errors"] == int(alarm) and diag["index_alarm"] == alarm, "unexpected diagnostic")
    metrics = json.loads((directory / "metrics.jsonl").read_text())
    counts = metrics["totals"]
    check(metrics["event"] == "finish" and metrics["fp_repair_calls"] == 0 and
          counts["failed"] == int(alarm) and counts["passed"] + counts["failed"] == counts["compared"]
          and counts["compared"] > 0, "unexpected coverage")
    output = (directory / "result.bin").read_bytes()
    expected = SENTINEL if original and probe.vd > 31 else probe.writeback()
    check(output[:128] == INPUT and struct.unpack("<32I", output[128:]) == expected, "wrong output")
    return dict(vd=probe.vd, low=probe.low, high=probe.prefix, mode=mode, dut_vd=diag["dut_vd"],
                alarm=diag["index_alarm"], time=diag["alarm_time"], compared=counts["compared"],
                elf=digest(directory / "kernel.riscv"), output=digest(directory / "result.bin"))


def sweep(root, manifest, replay):
    prefix = Path(manifest["prefix"])
    backend = manifest["backend"]
    seed = manifest["seed"]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VENTUS_", "GVM_"))}
    env.update(VENTUS_INSTALL_PREFIX=str(prefix), LD_LIBRARY_PATH=str(prefix / "lib"),
               VENTUS_BACKEND=backend, VENTUS_SPIKE_LOG="0", VENTUS_VERILATOR_SEED=str(seed),
               TMPDIR=str(root))
    libs = {}
    for group, overlay in manifest["overlays"].items():
        files, search = libraries(SimpleNamespace(overlay=Path(overlay), backend=backend, prefix=prefix))
        libs[group] = (files, search)
    hashes = {str(f): digest(f) for files, _ in libs.values() for f in files}
    if replay:
        check(hashes == manifest["library_sha256"], "libraries changed")
    else:
        manifest["library_sha256"] = hashes
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        build(["c++", "-std=c++17", "-O2", "-I", prefix / "include", ROOT / "loader.cc",
               "-L", prefix / "lib", "-lventus_driver", "-o", "loader"], root, env)

    rows = []
    for vd in manifest["destinations"]:
        probe = Probe(vd)
        work = root / f"v{vd:03d}"
        if not replay:
            work.mkdir()
            assemble(probe, work, prefix, env)
            (work / "input.bin").write_bytes(INPUT)
            (work / "loader").symlink_to("../loader")
        inspect(probe, work)
        check((work / "input.bin").read_bytes() == INPUT, "different input")
        for group in ARMS:
            sample = work / group
            files, search = libs[group]
            if not replay:
                sample.mkdir()
                for name in ("kernel.riscv", "input.bin"):
                    (sample / name).symlink_to("../" + name)
                rc = launch(sample, "80000034", dict(env, LD_LIBRARY_PATH=search), 45)
                (sample / "exit-code").write_text(str(rc) + "\n")
            rows.append(verify(probe, sample, group, seed, files))
        control, off, on = rows[-3:]
        check(len({r["elf"] for r in rows[-3:]}) == 1 and
              len({r["compared"] for r in rows[-3:]}) == 1, "unmatched probe")
        check(off["output"] == on["output"] and (control["output"] != on["output"]) == (vd >= 32),
              "unexpected difference")
        if not replay and (vd + 1) % 16 == 0:
            print(f"through v{vd}", flush=True)
    data = dict(programs=len(manifest["destinations"]), runs=len(rows))
    for group in ARMS:
        cohort = [row for row in rows if row["mode"] == group]
        data[group] = dict(misrouted=sum(r["vd"] != r["dut_vd"] for r in cohort),
                           alarms=sum(r["alarm"] for r in cohort),
                           comparisons=sum(r["compared"] for r in cohort))
    if not replay:
        with (root / "results.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        (root / "summary.json").write_text(json.dumps(data, indent=2) + "\n")
    else:
        check(json.loads((root / "summary.json").read_text()) == data, "summary changed")
        with (root / "results.csv").open() as stream:
            check(list(csv.DictReader(stream)) == [{k: "" if v is None else str(v) for k, v in r.items()}
                                                   for r in rows], "table changed")
    print(json.dumps(data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--paired-run", type=Path)
    group.add_argument("--audit", action="store_true")
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    root = args.out.resolve()
    if args.audit:
        sweep(root, json.loads((root / "manifest.json").read_text()), True)
        return
    pair = args.paired_run.resolve()
    check((pair / "exit-code").read_text().strip() == "0", "incomplete parent run")
    reports = {k: json.loads((pair / k / "report.json").read_text()) for k in ARMS}
    ref = reports["clean-r4"]
    manifest = dict(parent=str(pair), prefix=ref["prefix"], seed=ref["seed"], backend=ref["backend"],
                    overlays={k: r["overlay"] for k, r in reports.items()},
                    sources={p: digest(ROOT / p) for p in ("sweep.py", "run.py", "compare.py", "cases.py",
                                                             "loader.cc", "probe.S", "start.S")},
                    destinations=[0, 2, 3, 10, 31, 32, 34, 35, 42, 255] if args.pilot else list(range(256)))
    root.mkdir()
    (root / "exit-code").write_text("1\n")
    sweep(root, manifest, False)
    (root / "exit-code").write_text("0\n")


if __name__ == "__main__":
    main()
