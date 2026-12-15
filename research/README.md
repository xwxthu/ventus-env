# GVM research on Ventus

## R15 and module experiments

| Question | Study |
| --- | --- |
| Which scalar register writes were incorrectly treated as x0? | [Destination checks](extended-scalar/README.md) and [paired application timings](paired-cost/README.md) |
| Is an integer failure in the checker or datapath? | [Whole-machine controls](mul-high/README.md), [multiply pipeline and formal checks](mul-proof/README.md), [divider interventions](div-transition/README.md) |
| Which retirement produced the first reported error? | [Event matching and grouped diagnostics](retire-slice/README.md) |
| When does changing the observation window help? | [Four modules](temporal-harness/README.md) and [real multiply cases](temporal-harness/mul/README.md) |
| Which edit agrees with the observed transitions? | [Replay and model comparison](temporal-harness/adaptive.md) and [offline selector](temporal-harness/selector/README.md) |
| How can two plausible edits be distinguished? | [Test selection, port choices and independent equivalence](query-transfer/README.md) |

The [module review script](review.sh) expects the authorized experiment snapshot supplied separately. From the environment repository, run `bash research/review.sh /absolute/path/to/experiments` with the three unpacked archives for temporal, query-transfer and mul-proof. Keep `fork/ventus-env` and `experiments` under the same project directory, as the archive's adapters locate this checkout by relative path. Verification uses stored responses, does not contact a model and does not require a token. The selector and its tests also work independently of this snapshot.

## Core and application baselines

For the warp lifetime and dirty eviction study, start with [the independent RTL interventions](lifetime/README.md). R9 retains the identity of delayed writes. R10 postpones warp termination. R11 and R12 each modify R10 separately. The pinned hardware implements R12. The archived R11 patch is an experimental control. See [the Core experiments](core/README.md) and [the Harness protocol](gvm-harness/EXPERIMENTS.md) for the other comparisons.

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

## Reproducing the investigations

The starting point uses GPGPU a17507d and Spike 44b121e. Select a compatible checker and simulator pair for each study. Later experiments use the same R5 generated models with relinked controllers and Spike d264ace. Do not substitute the latest design when replaying a historical case.

| Question | Reproduction entry |
| --- | --- |
| What happens when a warp ends before its last writeback? | [Store requests, drain, active lanes and paired timing](core/README.md) |
| Can an extended destination silently alias another register? | [Historical FPU change and full destination sweep](history/README.md) |
| Why did the narrow load alarms and delayed vector results occur? | [R8 and R9 regression audits, controls and isolated RTL change](scripts/loads/README.md) |
| When do path order, barrier generations and atomic orders matter? | [Divergence, synchronization and single-word updates](semantics/README.md) |
| Which matrix instructions reach hardware and how are fragments checked? | [Decoder and arithmetic](wmma/README.md), [online checks](wmma/ONLINE.md), [fragment replay](wmma/FRAGMENTS.md) |

Raw waveforms, complete logs, model output and paper sources live in the separate experiment archive. The matrix study includes a few derived tables. Its links to text extracts from simulator and debugger logs refer to the local archive only.

[Retirement latency](core/frontier/README.md) compares three program-order policies on the same R9 hardware and binary. [ScalarALU experiments](gvm-harness/EXPERIMENTS.md) separate direct proposals, budgeted selection, independent reference checks and domain-specific equivalence. Run the offline checks without an API key.

The [branch stack study](core/stack/README.md) exercises the generated stack and its memory under different path orders. It includes a capacity control and one-bit input changes.
