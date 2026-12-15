# Candidate disagreement across four combinational modules

This standalone experiment uses the Ventus-generated implementations of **Classify**, **RoundingUnit**, **FCMP**, and **Arbiter2_UInt32**. It evaluates candidate selection and rejection under a controlled edit grammar. It neither generates fixes with language models nor requires network services. Generated RTL and run artifacts are provided separately by the person running the experiment.

## Inputs

Use Python 3.12, Icarus Verilog 12, Yosys 0.33 and Z3 4.8.12 on PATH. There are no third-party Python packages. Provide one directory containing the four .sv files named after the modules. The byte hashes, port layouts and boundary vectors are pinned in [contracts.py](contracts.py). Different generator output may require changing the lexical rules and validating a new experiment. Use Python without optimization so all data consistency checks stay enabled.

Two protocol files record the initial study and the follow-up drawn from unused fault pairs. The programs copy and hash these documents for provenance. The fixed seeds, budgets and per-class quotas reside in the scripts. The first run and the follow-up both use new output directories. An existing run is read-only after its stages have completed.

```sh
# Set RTL, PLAN, FOLLOWUP and OUT. OUT must be a fresh directory name.
python3 -B design.py "$RTL" "$PLAN" "$OUT"
python3 -B query.py "$OUT"
python3 -B judge.py "$OUT" --jobs 12
python3 -B followup.py "$OUT" "$FOLLOWUP"
python3 -B query.py "$OUT/extra"
python3 -B review.py "$OUT"
python3 -B judge.py "$OUT/extra" --jobs 12
python3 -B audit.py "$OUT"
python3 -B summary.py "$OUT" "$OUT/scores"
python3 -B examples.py "$OUT" > "$OUT/scores/examples.json"
```

Each phase writes a hash manifest and snapshots of its Python drivers. The SAT witness order can depend on the tool version. Compare task tables with the same versions, ignoring wall times.

## Design

* [hardware.py](hardware.py) enumerates single token changes and builds HDL testbenches. [design.py](design.py) selects activated single faults and independently activated double faults. A full answer at one failing point filters all one-edit changes to the faulty file. [followup.py](followup.py) draws disjoint double-fault pairs from the calibration sweep.
* [query.py](query.py) compares uniform samples, arbitrary SAT disagreement, minimax partitioning, a primary-output projection, and escalation to all ports when no primary disagreement remains. The selection routines see candidate outputs and one answer per chosen input. Cached simulations and solver calls can be shared across strategies. The cost columns count logical requests for each strategy separately.
* [review.py](review.py) challenges the first survivor after full-output consensus. It enumerates edits of that survivor consistent with all past observations and probes points separating the survivor from as many neighbors as possible. One variant gives each lexical position equal initial weight. A contradiction rejects consensus. Neighbors are never proposed as replacements.
* [judge.py](judge.py) compares each distinct first-screen survivor with the original RTL using Yosys SAT and Z3 over Yosys SMT2. The solvers share an HDL frontend. Each SAT witness also runs in Icarus. This is combinational two-state equivalence restricted to the declared inputs and observable outputs. The selector never sees these verdicts.
* [audit.py](audit.py) checks stage hashes and replays strategy decisions and evidence without invoking HDL tools. [summary.py](summary.py) creates a task table and stratified aggregates. [examples.py](examples.py) decodes selected trajectories, operands and counterexamples. Use an explicit task ID to inspect one case.

Source edits are identified by one-based line number, zero-based column, category, old text and new text. The simulator packs inputs in the order shown in the contract, most significant field first. Full outputs concatenate additional fields followed by primary fields. JSON integers can exceed 64 bits. Use Python to preserve exact values. The screen's `keep` indices refer to its edit list. Each later query index refers to the resulting compact list of first-screen survivors.
