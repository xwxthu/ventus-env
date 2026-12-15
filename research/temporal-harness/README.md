# Sequential and combinational evidence experiment

This is a closed-menu diagnosis study on four generated Ventus modules. It extends the ScalarALU study with other modules and with sequential behavior. No free-form changes are run. R12 emitted the same local RTL for these experiments before the host-side R13 checker change. Use Python 3.12, Icarus Verilog, Yosys, and the adjacent gvm-harness client.

## Frozen design, 15 December 2026

For each module select 12 nonoverlapping, reversible binary substitutions. The alternatives include plausible mistakes and simple operator reversals. This intentionally small fault population is not sampled from real bug frequencies. All 48 single mutants must change a public output. During calibration the original ImmGen sequence missed the sign bit of a selected extension. The final sequence appends an explicit negative extension. RRPriorityEncoder's duplicated arithmetic expression needs a span ending before the semicolon. The calibration failed at this lookup and is retained separately. No model response was observed before calibration ended.

Compile the clean circuit, all single mutants and all unordered pairs of edits. A repair toggling the same site restores the original. A repair toggling any other site gives a two-edit circuit. Keep code, observations and menu consistent using byte positions checked by round trip. Supply the entire input sequence and only the following stated evidence in each fresh context.

* last gives the terminal sample even when masked.
* first gives the first failing output sample.
* ports gives up to two preceding samples, the failing sample and one succeeding sample, clipped to the trace.
* local adds sampled internal signals and, if present, state before and after the edge, on the same samples.
* state applies to sequential circuits. It anchors the same size window at the earlier of a state and output discrepancy and includes independently computed reference state. The effect combines a changed anchor and a reference state observation.

Use two separately shuffled menus for each mutant, matching menus across conditions in a repetition. Randomize all 432 requests once. Both repetitions serve as sensitivity tests, not independent defects. No model retries after an answer. Truncated or malformed rankings count as zero. Only unavailable responses with transient HTTP status may be retried. Send no archive paths, correct implementation, holdout tests, task key or hidden labels. Record the documented mapping for the date, response model, service fingerprint, usage, UTC timestamps and request hashes.

Primary outcome is a correct first edit. Secondary outcomes are any exact edit among three, first edit passing visible replay among three then judged by exact behavior, and held-out passes. Assess paired differences per site, keeping both orderings together. Compare to source order and the exact expectation of uniformly sampling without replacement under the same replay budget. Also report terminal masking and delay from state to output. Compare first with last, ports with first, local with ports and state with local on the sequential subset. Avoid choosing a best condition post hoc.

For combinational modules Yosys proves a two-state all-input miter against the original module, including all outputs. For sequential modules first reset, then check equality of outputs and next states for each combination of reachable reference state and all inputs (including reset). The only reset edits set an unconditional literal. The initial post-reset state is also checked on traces. The reachable states are all five legal unary counts and all eight last-grant indices. Equality on these states is inductive for these state encodings. A different encoding might be observationally equivalent. No claim of exhaustive cold-start X handling is made. A separately written Python port model checks the original on the public and held-out sequences and the transition table. The observation at t is taken before the rising edge, the next state after the edge. No register is forced during public or held-out sequences. Direct state assignment is confined to transition checking.

## Commands

From this directory, choose empty output directories. The archived responses are sufficient for analyze. Collect sends billable requests only on a newly prepared run and uses the owner-only file required by the shared client.

```sh
python3 bench.py "$RTL" "$DATA"
python3 study.py freeze "$DATA" "$STUDY" --pricing "$PRICING_HTML"
python3 study.py collect "$DATA" "$STUDY"
python3 study.py analyze "$DATA" "$STUDY" --csv "$RESULT"
```
