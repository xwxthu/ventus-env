# Picking a retirement point for a sequence of integer vector writes

This experiment isolates a scheduling choice in the R9 C++ controller. Use the GPGPU commit `65b876e`, Spike `d264ace` and matching R9 objects from [the regression study](../../scripts/loads/README.md). The instrumented version replaces one object at link time in a private directory. Keep the original object directory, Vdut.mk, headers, static archives and compiler available. The source check refuses headers different from the pinned commit. It never replaces the installed simulator.

From the Ventus repository root, set `r9` to the R9 overlay and `ref` to the corresponding Spike prefix. Use a fresh absolute path for `out`. On Linux use Python 3.11+, GNU C++20 and the project toolchain.

```bash
lab=research/core/frontier
out="$(mktemp -d)/run"
python3 -B "$lab/experiment.py" --prefix install --overlay "$r9" --ref "$ref" --out "$out" --jobs 5
python3 -B "$lab/experiment.py" --out "$out" --verify
```

For a separate calibration add `--pilot` to both invocations. `work.S` performs 1, 4, 16 or 64 dependent additions on 32 lanes. The variants issue the additions consecutively, insert a scalar instruction after each one, or precede the chain with a scalar load in place of the constant. The launcher's address is unchanged. Each run checks all 64 input and output words against an independent integer calculation.

| Policy | Behavior |
| --- | --- |
| stock | Unmodified R9, no fault, reference for all retirement identities and anchor timestamps. |
| anchor | Instrumented R9, existing RGIS/PICS. |
| gate | Treat the particular full-mask integer addition as a retirement gate. Check completion and metadata on its physical callback. |
| advance | At the last completed gate, allow immediate reference execution over a contiguous sequence of that addition. Never pass an incomplete gate or barrier. Keep the usual suffix check and compare every result. |

Only the comparison record of lane 11 is flipped, once, at the first, middle or final addition. In the one-addition case those three sites coincide. The device input, circuitry, actual register writes and output are unchanged. The check requires one matching failure at the expected ID and lane. The unperturbed cases include both stock and instrumented anchor, and controls for the other policies. The gate and advance rules apply to the specified program and instruction word only.

`design.json` fixes order and task population before the run. `plan.json` adds library and input digests. `runs.csv` covers every launch. `events.csv` records each observed addition once per unperturbed instrumented launch. Time is the simulator log stamp when GVM processes an event. No barrier, prefix fusion, floating-point repair or step retry is permitted in this straight-line program. The validator checks that the compare stamp equals the later of the retirement and writeback stamps. Peak is the number of dispatched, not-yet-compared target additions after all events at a stamp. It excludes the rest of the ROB. Runs used different worker schedules and are not wall-clock benchmarks.
