#!/usr/bin/env python3
"""Run a complete Ventus GPU with both normal and optionally forced SW inputs.

Use a completed research/scripts/variant.sh GVM overlay and matching Spike prefix.
The test-only force variant reuses generated Verilator objects, without rebuilding RTL.
"""
import argparse
import json
import os
from pathlib import Path
import re
import resource
import shutil
import struct
import subprocess

from relink import digest, relink

HERE = Path(__file__).resolve().parent
WORDS = (0x12345678, 0xABCDEF01, *range(2, 32))
GUARD = 0xD15EA5ED
# PC, SW word, relative byte address, data, is_shared.
REQUESTS = (
    (0x8000001C, 0x08652023, 128, WORDS[0], 0),
    (0x80000020, 0x007E2623, 12, WORDS[1], 1),
    (0x80000028, 0x09D52423, 136, WORDS[1], 0),
    (0x8000002C, 0x08652623, 140, WORDS[0], 0),
)


def requests(program, base, fault):
    for index, (pc, insn, offset, data, shared) in enumerate(REQUESTS):
        if program in ("no-sw", "narrow"):
            break
        if program == "overwrite" and index == 3:
            insn, offset = REQUESTS[0][1:3]
        mask = 15
        if index == 0:
            if fault == "address":
                offset += 4
            if fault == "data":
                data ^= 1
            if fault == "mask":
                mask = 3
        yield dict(
            id=(pc - 0x80000000) // 4 + 1,
            pc=pc,
            inst=insn,
            address=(0x70000000 if shared else base) + offset,
            data=data,
            mask=mask,
            write=1,
            only_lane0=1,
            shared=shared,
        )


def expected(program, fault):
    # Independent buffer oracle. Shared memory reaches host-visible word 34 via LW.
    words = list(WORDS) + [GUARD] * 32
    if program == "narrow":
        words[32:34] = [0xD15E5678, 0xD15EA501]
    elif program != "no-sw":
        words[32] = {"address": GUARD, "mask": 0xD15E5678, "data": 0x12345679, None: WORDS[0]}[fault]
        if fault == "address":
            words[33] = WORDS[0]
        words[34] = WORDS[1]
        words[32 if program == "overwrite" else 35] = WORDS[0]
    return struct.pack("<64I", *words)


def execute(cmd, directory, env, log, timeout=90):
    with (directory / log).open("wb") as output:
        subprocess.run(
            cmd, cwd=directory, env=env, check=True, stdout=output, stderr=subprocess.STDOUT, timeout=timeout
        )


def build(prefix, out, env):
    execute(
        [
            "c++",
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-O2",
            "-I",
            prefix / "include",
            HERE / "loader.cc",
            "-L",
            prefix / "lib",
            "-lventus_driver",
            "-ldl",
            "-o",
            "loader",
        ],
        out,
        env,
        "build-loader.log",
    )
    for program, flags in (
        ("standard", []),
        ("no-sw", ["-DNO_SW"]),
        ("narrow", ["-DNARROW"]),
        ("overwrite", ["-DOVERWRITE"]),
    ):
        elf = program + ".riscv"
        execute(
            [
                prefix / "bin/clang",
                "-target",
                "riscv32",
                "-mcpu=ventus-gpgpu",
                "-nostdlib",
                *flags,
                HERE / "kernel.S",
                "-Wl,-T," + str(prefix / "lib/ldscripts/ventus/elf32lriscv.ld"),
                "-o",
                elf,
            ],
            out,
            env,
            "build-" + program + ".log",
        )
        execute([prefix / "bin/llvm-objdump", "-d", "--mattr=+v,+zfinx", elf], out, env, program + ".dump")
        listing = (out / (program + ".dump")).read_text()
        fields = re.findall(r"^([0-9a-f]+):\s*((?:[0-9a-f]{2}\s+){4})s[whb]\s", listing, re.M)
        sites = [(int(pc, 16), int.from_bytes(bytes.fromhex(op), "little")) for pc, op in fields]
        planned = [(r["pc"], r["inst"]) for r in requests(program, 0, None)]
        if program == "narrow":
            planned = [(0x8000001C, 0x08651023), (0x80000020, 0x08750223)]
        if sites != planned or "80000010 <probe>:" not in listing or "80000000 <_start>:" not in listing:
            raise RuntimeError(f"Unexpected program layout in {program}.dump")


def loaded(directory, expected_libs):
    resolved = Path((directory / "store-symbol.txt").read_text().strip()).resolve()
    expected = next(p for p in expected_libs if p.name == "libgvmref.so").resolve()
    if resolved != expected:
        raise RuntimeError(f"gvmref_get_last_store resolved to {resolved}")
    paths = [
        Path(line).resolve()
        for line in (directory / "loaded.txt").read_text().splitlines()
        if Path(line).is_absolute()
    ]
    names = {p.resolve().name for p in expected_libs}
    observed = sorted(p for p in paths if p.name in names or p.name.startswith("libVentusGVM"))
    if observed != sorted(p.resolve() for p in expected_libs):
        raise RuntimeError(f"Unexpected loaded object paths {observed}")
    return [str(p) for p in observed]


def inspect(directory, backend, program, forced, enabled, fault):
    row = json.loads((directory / "metrics.jsonl").read_text())
    log = (directory / "sim.log").read_text(errors="replace")
    diagnostics = [s for s in log.splitlines() if re.search(r"GVM (ERROR|WARN|INTERNAL error)", s)]
    base = int((directory / "args.txt").read_text(), 16)
    plan = list(requests(program, base, fault))
    selected = len(plan) if enabled else 0
    failed = int(enabled and fault is not None)
    wanted = dict(
        event="finish",
        backend=backend,
        store_enabled=enabled,
        store_selected=selected,
        store_compared=selected,
        store_pending=0,
        store_failed=failed,
        store_protocol_errors=0,
        pc_mismatches=0,
    )
    checks = {
        "coverage": all(row.get(k) == v for k, v in wanted.items()) and row["totals"]["failed"] == failed
    }
    op = row["by_opcode"].get("35", {})
    tracked = 2 if program == "narrow" else len(plan)
    checks["opcode"] = (
        op.get("tracked", 0),
        op.get("compared", 0),
        op.get("failed", 0),
        op.get("skipped", 0),
    ) == (tracked, selected, failed, tracked - selected)
    checks["diagnostics"] = len(diagnostics) == failed
    if failed:
        item = plan[0]
        signature = [
            "GVM ERROR[STORE]",
            "dispatch_id=8 pc=0x8000001c insn=0x08652023",
            f"DUT address={item['address']:#010x} mask={item['mask']:#x} data={item['data']:#010x}",
            f"REF address={base + 128:#010x} mask=0xf data=0x12345678 writes=1 bytes=4",
        ]
        checks["diagnostics"] &= any(all(s in line for s in signature) for line in diagnostics)
    checks["force_count"] = log.count("STORE_FORCE ") == int(fault is not None)
    records = [
        dict((k, int(v, 0)) for k, v in re.findall(r"(\w+)=([0-9xa-f]+)", line))
        for line in log.splitlines()
        if "STORE_REQUEST " in line
    ]
    if forced:
        checks["requests"] = len(records) == len(plan) and all(
            all(actual.get(k) == v for k, v in target.items()) for actual, target in zip(records, plan)
        )
    actual = (directory / "result.bin").read_bytes()
    reference = expected(program, None)
    target = expected(program, fault)
    (directory / "reference.bin").write_bytes(reference)
    (directory / "expected.bin").write_bytes(target)
    checks["memory"] = actual == target
    changed = [i for i in range(64) if actual[i * 4 : i * 4 + 4] != reference[i * 4 : i * 4 + 4]]
    return dict(
        ok=all(checks.values()),
        checks=checks,
        diagnostics=diagnostics,
        requests=records,
        changed_from_clean=changed,
        kernel_sha256=digest(directory / "kernel.riscv"),
        result_sha256=digest(directory / "result.bin"),
        coverage={k: row.get(k) for k in wanted},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, required=True, help="Ventus toolchain and driver install")
    parser.add_argument("--ref", type=Path, required=True, help="Spike prefix with gvmref_get_last_store")
    parser.add_argument("--overlay", type=Path, required=True, help="GVM overlay from variant.sh")
    parser.add_argument("--backend", choices=["gvm-no-cache", "gvm-with-cache"], required=True)
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    parser.add_argument(
        "--force", action="store_true", help="Also relink an isolated model for fault controls"
    )
    parser.add_argument("--seed", type=int, default=10086)
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    prefix, ref, overlay, out = (p.resolve() for p in (args.prefix, args.ref, args.overlay, args.out))
    out.mkdir(parents=True)
    variant = "nocache" if args.backend == "gvm-no-cache" else "withcache"
    model = f"libVentusGVM-{variant}.so"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VENTUS_", "GVM_", "STORE_TEST_", "LD_"))}
    env.update(
        VENTUS_INSTALL_PREFIX=str(prefix),
        VENTUS_VERILATOR_SEED=str(args.seed),
        VENTUS_SPIKE_LOG="0",
        VENTUS_BACKEND=args.backend,
        TMPDIR=str(out),
        LD_LIBRARY_PATH=str(prefix / "lib"),
    )
    required = [prefix / "lib/libventus_driver.so", prefix / "lib/libgvm_driver.so", ref / "lib/libgvmref.so"]
    libs = [*required, overlay / "lib" / model]
    symbols = subprocess.check_output(["nm", "-D", "--defined-only", required[-1]], text=True)
    if not re.search(r"\bT gvmref_get_last_store$", symbols, re.M):
        raise RuntimeError("Spike prefix lacks gvmref_get_last_store")
    build(prefix, out, env)
    cases = [
        ("clean", "standard", False, True, None),
        ("disabled", "standard", False, False, None),
        ("negative", "no-sw", False, True, None),
        ("narrow", "narrow", False, True, None),
    ]
    if args.force:
        relink(overlay, ref, args.backend, out / "instrumented")
        libs.append(out / "instrumented/lib" / model)
        cases += [
            ("observed", "standard", True, True, None),
            ("observed-no-sw", "no-sw", True, True, None),
            ("observed-narrow", "narrow", True, True, None),
        ]
        for fault in ("data", "address", "mask"):
            cases += [
                (fault, "standard", True, True, fault),
                (fault + "-off", "standard", True, False, fault),
            ]
        cases += [
            ("overwrite", "overwrite", True, True, "data"),
            ("overwrite-off", "overwrite", True, False, "data"),
            ("overwrite-clean", "overwrite", False, True, None),
        ]
    sources = [HERE / name for name in ("run.py", "relink.py", "loader.cc", "kernel.S", "force.cc")]
    report = dict(
        backend=args.backend,
        seed=args.seed,
        results={},
        sources={p.name: digest(p) for p in sources},
        objects={str(p.resolve()): digest(p) for p in libs},
    )
    for name, program, forced, enabled, fault in cases:
        d = out / name
        d.mkdir()
        shutil.copyfile(out / (program + ".riscv"), d / "kernel.riscv")
        (d / "input.bin").write_bytes(struct.pack("<32I", *WORDS))
        chosen = out / "instrumented" if forced else overlay
        runtime = dict(
            env,
            LD_LIBRARY_PATH=os.pathsep.join(str(root / "lib") for root in (chosen, ref, prefix)),
            VENTUS_GVM_STORE=str(int(enabled)),
            VENTUS_GVM_COVERAGE=str(d / "metrics.jsonl"),
        )
        if fault:
            runtime["STORE_TEST_FAULT"] = fault
        try:
            execute([out / "loader", "80000010"], d, runtime, "sim.log")
            objects = loaded(d, [*required, chosen / "lib" / model])
            result = inspect(d, args.backend, program, forced, enabled, fault)
            result["loaded"] = objects
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            result = dict(ok=False, error=str(exc))
        result.update(program=program, fault=fault, instrumented=forced, store_enabled=enabled)
        report["results"][name] = result
        print(
            "PASS" if result["ok"] else "FAIL",
            name,
            result.get("error", ""),
            [k for k, v in result.get("checks", {}).items() if not v],
            flush=True,
        )
        report["ok"] = all(value["ok"] for value in report["results"].values())
        (out / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    return int(not report["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
