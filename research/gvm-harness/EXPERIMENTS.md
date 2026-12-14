# ScalarALU repair and independent evaluation

The first study is frozen before inference. The second study reuses first-round cached responses for the original sites and adds 12 different source lines. The command examples start at the Ventus repository root. Keep experiment data outside the checkout. The selected module comes from the unmodified R5 generated Verilog, using firtool 1.62.0. The controller observer uses GPGPU 11692e6 and Spike d264ace. The front end and dispatch order are scripted. The arithmetic unit, reference stepping and GVM comparisons run on each replay.

## Audit saved runs, offline

Set `a` to the original ALU directory, `j` to the independent assessment directory, and `b` to the second experiment directory. Keep the original code versions available. Python must run without -O. Use Python 3.11+, Icarus Verilog and Yosys with SAT support.

```bash
h=research/gvm-harness
python3 -B -m unittest discover -s "$h"
python3 -B "$h/judge.py" "$a" "$j" --verify
python3 -B "$h/evaluate_search.py" "$a" "$b" "$b/evaluation" --verify
python3 -B "$h/domain.py" "$a" "$b" "$b/domain" --verify
python3 -B "$h/sensitivity.py" "$a" "$b" "$b/copy" --verify
```

To recompute the independent judgments, omit --verify and use fresh output paths. The domain study reads frozen selections, then computes its own results. The additional input study expects a domain subdirectory. Do not rewrite evidence directories. The scripts check program identities, request digests, candidate identities, controls, reference execution, coverage and equivalence results. Verifying reports does not replay remote inference.

## Creating new runs

Use fresh directories for all four outputs. `ref` denotes the separate Spike prefix and `alu` the absolute path to the generated ScalarALU.sv file. The unmodified version must match the generation settings in alu.py. Run `build_events.sh` before calling the Python programs.

```bash
h=research/gvm-harness
bash "$h/build_events.sh" "$observer" "$ref"
python3 -B "$h/alu.py" "$a" "$observer/observe" "$alu"
python3 -B "$h/trial.py" freeze "$a"
```

Only `trial.py infer`, `trial.py review` and `search.py infer` in this workflow make paid calls. Confirm the [published DeepSeek model mapping](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) for the request date and update MAPPING before freezing a new study. Use the owner-only file described in [the client instructions](README.md). Changing any pinned script changes the experiment. Never update a frozen manifest in place. A recorded request to the same alias can receive a different service fingerprint on another day or even within the same day.

```bash
python3 -B "$h/trial.py" infer "$a"
python3 -B "$h/trial.py" review "$a"
python3 -B "$h/judge.py" "$a" "$j"
python3 -B "$h/search.py" setup "$a" "$b"
python3 -B "$h/search.py" freeze "$a" "$b"
python3 -B "$h/search.py" sweep "$a" "$b"
python3 -B "$h/search.py" infer "$a" "$b"
python3 -B "$h/search.py" choose "$a" "$b"
python3 -B "$h/evaluate_search.py" "$a" "$b" "$b/evaluation"
python3 -B "$h/domain.py" "$a" "$b" "$b/domain"
python3 -B "$h/sensitivity.py" "$a" "$b" "$b/copy"
```

The task is a single lexical change to a generated combinational module. A source line match, a syntactically valid edit, GVM replay on ten operations, the two-output test grid and all-input binary equivalence are separate endpoints. Diagnostic samples at three neighboring operations are stable combinational values. No pipeline timing or processor-wide equivalence follows from these tests.

The second trial takes the first survivor in a fixed ordering. A proposal affects the ordering by exact edit match, then matching line. The no-model baseline keeps source order. Screening checks only the visible data output, with or without 64 extra operand pairs on the same ten functions. The budget counts virtual positions in the precomputed list, not model calls or measured elapsed time. Every selected file is frozen before the independent judge runs. Repeated identical designs share a single proof.

The domain audit is exploratory. It proves both outputs against the unmodified design separately for all 32 function codes, using all two-state inputs. Its extra function set covers observed inequivalent candidates only. The extra code-9 copy test in sensitivity.py was chosen after examining these results and cannot be used to improve the earlier blind score. The random-order control computes an expectation without replacement over the complete edit set.

## Independent candidate discrimination

These studies need the first ScalarALU directory with its local GVM observer, and the calibration and twelve new tasks from the search directory above. There are no model calls. Use Python 3.12, Icarus Verilog, Yosys and the same observer runtime. To verify an archive run the following command, replacing the variables with the four experiment directories.

```bash
bash research/gvm-harness/queries.sh verify "$alu" "$search" "$active" "$confirm"
python3 -B -m unittest discover -s research/gvm-harness -v
```

To rerun the simulations and proofs, use `run` with two fresh output paths in the same order. The wrapper copies the three protocols and never overwrites an existing run. Initial verification reconstructs inputs, queries, solver decisions and scores from raw logs. A full rerun starts new simulation and proof processes. An arbitrary SAT witness can change with a different solver build. Compare the terminal sets separately from the paths taken.

1. [Disjoint source lines](protocols/active.md) are sampled by active_sample.py. active.py constructs a miter from the surviving candidates alone. It requests one public data-output value per counterexample and records four-input random controls. Only active_score.py reads the original module for assessment after the decisions are frozen. The screening archives also hold separate fixed-input controls. Their outcomes do not guide SAT selection.
2. [Exploratory refinement](protocols/refine.md) reuses this cohort. partitions.py precomputes candidate data outputs, ranks inputs by largest partition, then sum of squares and input order. partitions_audit.py proves which residual edits differ for any operand pair in a given set of functions. This analysis influenced the subsequent protocol.
3. [Confirmation](protocols/confirm.md) samples unused variants of the same source lines. confirm.py compares arbitrary distinguishing witnesses with the partition heuristic followed by SAT when necessary. The independent confirm_score.py aggregates one-, two-, four-query and natural stopping results. ports.py checks the outputs separately on residual inequivalent designs. Query counts measure calls to the arithmetic specification. Simulation, enumeration, solver cost and wall time must be accounted for independently.
