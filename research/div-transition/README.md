# Independent divider replay

Use the original generated IntDivMod.sv, Python 3.12, Verilator 5.050 and Icarus 12. Supply fresh destinations. The producer holds the operands at the acceptance edge, waits for each response, and withholds ready for one to five cycles on every fourth transaction. No new operand is presented while the divider is busy. The testbench checks that valid and data stay stable until transfer. A software reference computes the absolute-value quotient with exact integers, applies the sign, then calculates the remainder by subtraction. Division by zero and signed overflow follow the RISC-V unprivileged ISA, M chapter.

```sh
python3 experiment.py "$RUN" --rtl "$RTL/IntDivMod.sv" --csv "$OUT.csv" > "$OUT.json"
python3 four_state.py "$RUN" "$IV" --csv "$OUT-iv.csv" > "$OUT-iv.json"
python3 interventions.py "$RUN/IntDivMod.sv" "$ROOT/patches" "$ROOT/reports" > "$ROOT/summary.json"
```

For read-only assessment omit --rtl on experiment.py and supply --verify on the other commands, writing reports to a fresh destination. The two-state run uses the unmodified generated hardware. Icarus requires lowering block-local automatic variables. The translator handles the two initialized declarations explicitly, checks that no initializer remains and preserves blocking assignments before use. Compare the two trajectories from transaction 1 onward and retain the initial post-reset response separately. Accepting an unknown as zero would mask that first difference.

The private RTL variations change the width of the addition, the width of the stored countdown and the special remainder selector in isolation. Both cast widths are explicit so that the assignment context does not inadvertently change the adder. The production circuit is separately generated from Chisel and tested with the same inputs. The experiment measures accepted responses and holds the source payload stable when idle. It does not verify arbitrary concurrent traffic. The two-state diagnostic scripts never execute proposed model code.

Each row in cycles.txt has a zero-based request index followed by clock index, reset, input valid, input ready, output valid, output ready, state, count, zeroQReg, overflowReg, a, d, q, r. Read the last four fields as hexadecimal and only sample q and r when valid. The first twenty requests have per-cycle traces. result.txt holds every response (index, latency, quotient, remainder). stimuli.txt holds operands, signed mode and number of stall cycles. Diagnostic model calls are separate from testing. Use diagnose.py summarize with archived replies to reproduce those records without contacting a model provider.
