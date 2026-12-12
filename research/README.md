# GVM research on Ventus

Use the pinned recursive submodules on the personal `gvm-thesis` branch. Run from the repository root in a clean shell. Each output path must be new. Keep raw logs and model credentials outside the source tree.

```bash
git submodule update --init --recursive
artifacts="$(mktemp -d)"
bash research/scripts/build.sh "$artifacts/build"
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
python3 research/scripts/regression.py "$artifacts/baseline" --jobs 32
python3 research/scripts/regression.py "$artifacts/baseline" --analyze
python3 -m unittest discover -s research/scripts
```

The matrix uses the existing runner, process limits, test inputs and checklist definitions. Each of the two RTL backends is paired with its GVM counterpart. Use Linux with Python 3.12 and fork multiprocessing. Add `--dry-run` to inspect the planned logs without launching any tests. The archive records library hashes, source revisions, machine configuration, command options and raw logs. `runner-exit` records the original return code. The additional `exit-code` also flags missing, incomplete, failed and GVM-error runs. Warnings are recorded separately. An absence of messages alone does not establish checker activity. Times and peak RSS include the upstream compilation phase except for `execute_s`. A single run validates functionality only.

To test a trusted experiment patch without changing any tracked source, use `JOBS=16 MODES="nocache withcache" bash research/scripts/variant.sh "$artifacts/variant" /absolute/path/to/experiment.patch`. This archives committed GPGPU sources and pinned dependencies, applies the patches in order and installs only simulator libraries into a separate overlay. It requires the built reference library in `install/lib`. Never supply unreviewed model output to the build.

The [reference-index probe](ref-index/) exercises the checker with real Spike and synthesized DPI events. The [fault corpus](faults/) instead changes Chisel. `scripts/probes.py` runs the corpus with separate per-case directories and compares the observed output hashes across selected backends. For example, after building the overlays, run the following.

```bash
python3 research/scripts/probes.py "$artifacts/clean"
python3 research/scripts/probes.py "$artifacts/injected" --expect injected \
    --overlay "$artifacts/{case}-build/overlay" --backend spike rtl-no-cache gvm-no-cache
```

The [Harness pilot](gvm-harness/) separates source windows and replay evidence from local scoring. Use `TARGETS=gvm` or `TARGETS=rtl` for a single type of variant, and `MODES="nocache withcache"` to build both cache policies. For a two-library GVM-only overlay, `scripts/regression.py --overlay "$artifacts/variant/overlay" --coverage "$artifacts/observed"` writes a separate JSONL per GVM job. The default Verilator random seed is 10086 plus the zero-based repetition index.
