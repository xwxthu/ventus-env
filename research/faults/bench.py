#!/usr/bin/env python3
"""Ventus single-fault controls, directed probes and evaluator. See README.md."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile

from private.oracle import CASES, CATALOG, PRIVATE, check_vectors, probes

ROOT = Path(__file__).resolve().parent
ENV = next((p for p in ROOT.parents if (p / "gpgpu").is_dir()), ROOT.parents[1] / "fork/ventus-env")
BACKENDS = ("spike", "rtl-no-cache", "rtl-with-cache", "gvm-no-cache", "gvm-with-cache")


def check(env):
    """Use pinned blobs in a temporary repository, even if the checkout is dirty."""
    def blob(name):
        spec = CATALOG["gpgpu_commit"] + ":" + name
        return subprocess.check_output(["git", "-C", env / "gpgpu", "show", spec])

    for case_id, case in CASES.items():
        check_vectors(case_id)
        held = probes(case_id, "holdout")
        group = "SCALAR_SINGLE_CMP_INSNS" if case["kind"] == "XREG" else "VREG_INSNS"
        for sim in ("sim-verilator", "sim-verilator-nocache"):
            table = blob(f"{sim}/gvm_care_insns.cpp").decode()
            block = table.split("#define " + group + " ", 1)[1].split("#define", 1)[0]
            fields = re.findall(r"\{(0x[\da-f]+),\s*(0x[\da-f]+),", block)
            for p in probes(case_id, "pair") + held:
                if not any(int(p.insn, 16) & int(m, 16) == int(v, 16) for m, v in fields):
                    raise ValueError(f"{case_id}/{p.name}: missing from {sim} {group}")
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            src = Path(tmp) / case["source"]
            src.parent.mkdir(parents=True)
            original = blob(case["source"])
            src.write_bytes(original)
            for opts in (["--check"], [], ["--reverse"]):
                subprocess.run(["git", "apply", *opts, PRIVATE / case["patch"]], cwd=tmp, check=True)
                a, b = original.splitlines(), src.read_bytes().splitlines()
                diff = [i + 1 for i, (x, y) in enumerate(zip(a, b)) if x != y]
                if len(a) != len(b) or diff != ([] if opts else [case["line"]]):
                    raise ValueError(f"{case_id}: unexpected modified lines {diff}")
            if original != src.read_bytes():
                raise ValueError(f"{case_id}: patch failed to round-trip")
        print(f"{case_id}: pair, {len(held)} holdouts, comparison masks and patch round-trip OK")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_kernel(case_id, probe, prefix, work, env):
    """Use Ventus assembly and check the actual PC and encoding in the ELF."""
    guest = ROOT / "kernels"
    tools = prefix / "bin"
    linker = prefix / "lib/ldscripts/ventus/elf32lriscv.ld"
    compile_cmd = [tools / "clang", "-target", "riscv32", "-mcpu=ventus-gpgpu",
                   *probe.flags, guest / "start.S", guest / (case_id + ".S"),
                   "-nostdlib", "-Wl,-T," + str(linker), "-o", "kernel.riscv"]
    disasm_cmd = [tools / "llvm-objdump", "-d", "--mattr=+v,+zfinx", "kernel.riscv"]
    with (work / "build.log").open("a") as log, (work / "kernel.dump").open("w") as dump:
        for cmd, stdout in ((compile_cmd, log), (disasm_cmd, dump)):
            print(json.dumps(list(map(str, cmd))), file=log, flush=True)
            subprocess.run(cmd, cwd=work, env=env, check=True, stderr=log, stdout=stdout)
    listing = (work / "kernel.dump").read_text()
    target = re.findall(r"^([\da-f]+):\s*((?:[\da-f]{2}\s+){4})" +
                        re.escape(probe.mnemonic) + r"\s", listing, re.M)
    if len(target) != 1 or int.from_bytes(bytes.fromhex(target[0][1]), "little") != int(probe.insn, 16):
        raise ValueError(f"{case_id}: unexpected kernel encoding, inspect {work / 'kernel.dump'}")
    entry = re.search(r"^([\da-f]+) <probe>:", listing, re.M)
    if not entry or "80000000 <_start>:" not in listing:
        raise ValueError("missing startup or probe symbol")
    return entry.group(1), "0x" + target[0][0]


def gvm_evidence(case_id, probe, pc, log, injected):
    """A successful exit can still contain mismatches. Check location and operands."""
    case = CASES[case_id]
    site = f"pc: {pc}, insn: {probe.insn}"
    retired = [s for s in log if "GVM retire:" in s and site in s]
    errors = [s for s in log if re.search(r"GVM (ERROR|WARN|INTERNAL error)", s)]
    dut = f"0x{probe.mutant[probe.index]:08x}"
    ref = f"0x{probe.reference[probe.index]:08x}"
    if case["kind"] == "XREG":
        field = (f"DUT reg_idx: {case['rd']}, REF reg_idx: {case['rd']}, "
                 f"DUT rd: {dut}, REF rd: {ref}")
    else:
        field = (f"vreg_idx {case['rd']}, vec_element_idx {probe.index}, "
                 f"DUT value: {dut}, REF value: {ref}")
    match = (probe.activates and len(errors) == 1 and f"GVM ERROR[{case['kind']}]" in errors[0]
             and f"pc {pc}, insn {probe.insn}," in errors[0] and field in errors[0])
    return {"retire_count": len(retired), "diagnostic_count": len(errors),
            "first_diagnostic": errors[0] if errors else None, "signature_match": match,
            "ok": len(retired) == 1 and (match if injected else not errors)}


def execute(args, directory, env, entry, pc, probe):
    (directory / "input.bin").write_bytes(struct.pack("<32I", *probe.words))
    injected = args.expect == "injected" and probe.activates
    coverage = directory / "metrics.jsonl"
    env = dict(env, VENTUS_GVM_COVERAGE=str(coverage))
    with (directory / "sim.log").open("wb") as log:
        try:
            rc = subprocess.run([directory.parent / "loader", entry], cwd=directory, env=env,
                                timeout=args.timeout, stdout=log, stderr=log).returncode
        except subprocess.TimeoutExpired:
            return {"ok": False, "timeout": True}
    actual = directory / "result.bin"
    data = actual.read_bytes() if actual.is_file() else b""
    target = probe.words + (probe.mutant if injected else probe.reference)
    diff = None
    if len(data) == 256:
        diff = [{"index": i, "observed": f"0x{x:08x}", "expected": f"0x{y:08x}"}
                for i, (x, y) in enumerate(zip(struct.unpack("<64I", data), target)) if x != y]
    result = {"exit_code": rc, "ok": rc == 0 and diff == [], "data_bytes": len(data),
              "unexpected_words": diff, "input_sha256": digest(directory / "input.bin"),
              "result_sha256": digest(actual) if actual.exists() else None}
    if args.backend.startswith("gvm-"):
        lines = (directory / "sim.log").read_text(errors="replace").splitlines()
        evidence = gvm_evidence(args.case, probe, pc, lines, injected)
        result.update(gvm=evidence, coverage_file=coverage.name if coverage.exists() else None)
        result["ok"] &= evidence["ok"]
    return result


def libraries(args, prefix):
    lib = prefix / "lib"
    kind = args.backend.split("-")[0]
    drivers = {"spike": "libspike_driver.so", "rtl": "librtlsim_driver.so", "gvm": "libgvm_driver.so"}
    required = [lib / "libventus_driver.so", lib / drivers[kind]]
    if kind == "spike":
        if args.expect == "injected" or args.overlay:
            raise ValueError("Spike uses the clean expectation and the original prefix")
        return [*required, lib / "libspike_main.so"], str(lib)
    if kind == "gvm":
        required.append(lib / "libgvmref.so")
    variant = "nocache" if args.backend.endswith("-no-cache") else "withcache"
    soname = f"libVentus{kind.upper()}-{variant}.so"
    if args.overlay:
        overlay = args.overlay.resolve() / "lib"
        if any((overlay / p.name).exists() for p in required):
            raise ValueError("--overlay must contain only RTL/GVM variants, no drivers or REF")
        return [*required, overlay / soname], os.pathsep.join(map(str, [overlay, lib]))
    return [*required, lib / soname], str(lib)


def run(args):
    check_vectors(args.case)
    prefix, out = args.prefix.resolve(), args.out.resolve()
    required, library_path = libraries(args, prefix)
    fingerprints = {p.name: digest(p) for p in required}
    out.mkdir(parents=True, exist_ok=False)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VENTUS_", "GVM_"))}
    env.update(VENTUS_INSTALL_PREFIX=str(prefix), LD_LIBRARY_PATH=library_path,
               VENTUS_BACKEND=args.backend, VENTUS_SPIKE_LOG="0", VENTUS_VERILATOR_SEED=str(args.seed),
               TMPDIR=str(out))
    cmd = ["c++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-I", prefix / "include",
           ROOT / "loader.cc", "-L", prefix / "lib", "-lventus_driver", "-o", "loader"]
    with (out / "build.log").open("w") as log:
        print(json.dumps(list(map(str, cmd))), file=log, flush=True)
        subprocess.run(cmd, cwd=out, env=env, check=True, stdout=log, stderr=log)
    report = {"version": 1, "case": args.case, "expect": args.expect, "backend": args.backend,
              "suite": args.suite, "seed": args.seed, "prefix": str(prefix),
              "overlay": str(args.overlay.resolve()) if args.overlay else None,
              "library_sha256": fingerprints, "ok": True}
    tests = probes(args.case, args.suite)
    pair = args.suite == "pair"
    if pair:
        entry, pc = build_kernel(args.case, tests[0], prefix, out, env)
        report.update(pc=pc, insn=tests[0].insn, kernel_sha256=digest(out / "kernel.riscv"))
    for p in tests:
        directory = out / p.name
        directory.mkdir()
        if pair:
            shutil.copyfile(out / "kernel.riscv", directory / "kernel.riscv")
        else:
            entry, pc = build_kernel(args.case, p, prefix, directory, env)
        result = execute(args, directory, env, entry, pc, p)
        if not pair:
            result.update(pc=pc, insn=p.insn, kernel_sha256=digest(directory / "kernel.riscv"))
        report[p.name] = result
        report["ok"] &= result["ok"]
    (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    status = "PASS" if report["ok"] else "FAIL"
    print(f"{args.case} {args.backend} {args.expect} {args.suite} {status} {out / 'result.json'}")
    return 0 if report["ok"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    verify = actions.add_parser("check", help="check patches and stimuli without a simulator")
    verify.add_argument("--env", type=Path, default=ENV, help="Ventus repository containing gpgpu/")
    simulate = actions.add_parser("run", help="run probes on an already built prefix")
    simulate.add_argument("case", choices=CASES)
    simulate.add_argument("--prefix", type=Path, default=ENV / "install")
    simulate.add_argument("--overlay", type=Path, help="variant.sh overlay with lib/ containing simulator")
    simulate.add_argument("--backend", choices=BACKENDS, required=True)
    simulate.add_argument("--suite", choices=("pair", "holdout"), default="pair")
    simulate.add_argument("--expect", choices=("clean", "injected"), default="clean")
    simulate.add_argument("--out", type=Path, required=True, help="new output directory")
    simulate.add_argument("--seed", type=int, default=10086)
    simulate.add_argument("--timeout", type=int, default=60, help="wall seconds per input")
    args = parser.parse_args()
    if args.action == "check":
        check(args.env)
        return 0
    if not 1 <= args.seed <= 2147483647 or args.timeout <= 0:
        parser.error("seed must be 1..2147483647 and timeout must be positive")
    return run(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"bench: {error}")
