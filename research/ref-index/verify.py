"""Check real Spike commit indices and both GVM cores using synthetic DUT DPI events."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env", type=Path, required=True, help="Ventus checkout containing spike/ and install/"
    )
    parser.add_argument("--core", type=Path, required=True, help="Patched gpgpu checkout")
    parser.add_argument("--output", type=Path, required=True, help="New directory for logs")
    parser.add_argument(
        "--before", action="store_true", help="Expect the old checker to miss the index fault"
    )
    args = parser.parse_args()
    root = args.env.resolve()
    prefix = root / "install"
    core = args.core.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True)
    env = dict(os.environ, VENTUS_SPIKE_LOG="0", LD_LIBRARY_PATH=str(prefix / "lib"))
    env.pop("VENTUS_GVM_COVERAGE", None)
    compile_flags = ["g++", "-std=c++20", "-O0", "-UNDEBUG", "-I" + str(root / "spike/gvmref")]
    link_flags = ["-L" + str(prefix / "lib"), "-lgvmref", "-lfmt", "-lspdlog", "-pthread"]
    with tempfile.TemporaryDirectory(prefix="ref-index-") as scratch:

        def run(cmd, log, extra=None):
            with (output / log).open("w") as file:
                subprocess.run(
                    cmd,
                    check=True,
                    cwd=scratch,
                    timeout=120,
                    stdout=file,
                    stderr=subprocess.STDOUT,
                    env={**env, **(extra or {})},
                )

        run(
            [
                prefix / "bin/clang",
                "--target=riscv32",
                "-mcpu=ventus-gpgpu",
                "-nostdlib",
                "-Wl,-T," + str(HERE / "index.ld"),
                "-o",
                "index.elf",
                HERE / "index.S",
            ],
            "clang.log",
        )
        run(compile_flags + [HERE / "check_ref.cpp", "-o", "ref"] + link_flags, "ref-build.log")
        run(["./ref"], "ref.log")
        for backend in ("sim-verilator", "sim-verilator-nocache"):
            src = core / backend
            run(
                compile_flags
                + [
                    "-DSPDLOG_COMPILED_LIB",
                    "-DENABLE_GVM=1",
                    "-I" + str(src),
                    HERE / "check_core.cpp",
                    src / "gvm.cpp",
                    src / "gvm_dpic.cpp",
                    src / "gvm_care_insns.cpp",
                    src / "gvm_global_var.cpp",
                    core / "sim-verilator/gvm_coverage.cpp",
                    "-o",
                    "core",
                ]
                + link_flags,
                backend + "-build.log",
            )
            for case in ("normal", "inject"):
                name = backend + "-" + case
                path = output / (name + ".jsonl")
                run(["./core", case], name + ".log", {"VENTUS_GVM_COVERAGE": str(path)})
                report = json.loads(path.read_text())
                metrics = report["totals"]
                n_fail = int(case == "inject" and not args.before)
                assert metrics["tracked"] == metrics["retired"] == metrics["compared"] == 7
                assert metrics["passed"] == 7 - n_fail and metrics["failed"] == n_fail
                assert report["ref_executed"] == 9 and report["pc_mismatches"] == 0
                log = (output / (name + ".log")).read_text()
                assert log.count("GVM ERROR") == n_fail
                if n_fail:
                    assert (
                        "dispatch_id 3, pc 0x80000010" in log and "DUT reg_idx: 1, REF reg_idx: 33" in log
                    )
                print(name, "passed", metrics["passed"], "failed", metrics["failed"])


if __name__ == "__main__":
    main()
