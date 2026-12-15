# RV32 and vector mixed-signedness multiplier checks

The test bench connects generated InstrDecodeV2 slot 0 to the actual 32-lane vMULv2, ArrayMultiplier, compressor tree and scalar/vector output queues. It supplies operand vectors directly in register order at in1 and in2. It does not instantiate the operand collector, issue logic, register file, memory or retirement. The instruction and destination metadata are testbench tags. The masks are independent input stimuli.

The independent integer reference follows [RV32M](https://docs.riscv.org/reference/isa/v20260120/unpriv/m-st-ext.html) and the [single-width vector multiply instructions](https://docs.riscv.org/reference/isa/v20260120/unpriv/v-st-ext.html) at 32 bits. For mixed-sign high products the signed source is rs1 for scalar, vs2 for vector. The other source is unsigned. The vector-scalar form broadcasts the scalar. Low multiply is checked modulo 2^32. For internal diagnostics the current implementation zero-extends both inputs for low multiply.

## Reproduction

Python 3.12, Verilator 5.050 with a C++ compiler and Yosys 0.33 were used. Run each version in a new directory. The generated .sv inputs and test records are kept separately. Use a path outside the archive for WORK. Keep Python assertions enabled.

```sh
python3 -B build.py "$RTL" "$OUT" "$WORK"
python3 -B witness.py "$OUT" "$WORK/VTest"
python3 -B run.py "$OUT" "$WORK/VTest"
python3 -B prove.py "$OUT"
python3 -B score.py "$OUT" "$SUMMARY"
```

For a paired archive containing R13 and R14 subdirectories under each root, verify.py checks input hashes, testbench and proof generation, sampled values, handshakes, scoreboards and summaries. With --rtl it also recompiles both designs and compares the driven and sampled waves and the proof verdicts. Host timing and memory statistics after the last Verilator sample are ignored.

```sh
python3 -B verify.py "$ARCHIVE_ROOT" "$SUMMARY_ROOT" --rtl
```

## Interpretation

* Cycle 0 is synchronous reset. Signals are sampled before each rising edge. In the unstalled path a request accepted in cycle 1 has the complete product in cycle 2, the selected result in cycle 3, and an output queue transfer in cycle 4.
* The directed diagnostic examples have their own files and are excluded from the aggregate score. Edge, burst and random each contain 256 requests of each of 12 mode/operation pairs. An accepted request contributes one transaction and as many checked elements as there are active lanes. Output stall cycles never contribute duplicate transactions.
* build.py defines the log field order in FIELDS. Inputs use reset, valid, scalar ready, vector ready, tag, instruction, mask and two packed source vectors in that order. The last five fields and all output fields use hexadecimal, lane 0 at the least significant end. The scalar result uses lane 0. score.py checks internal products on lane 0, all active vector results and scalar results.
* prove.py checks the generated ArrayMultiplier register updates from arbitrary current state over one edge. Only the 66-bit product calculation is cut and replaced by a free value. The local always-block temporary is changed from automatic logic to a reg assigned unconditionally before use for Yosys compatibility. The compile-disabled initialization section is omitted. The miter tests extension, hold and transfer conditions, metadata including all masks, and bit selection for operation codes 0x14 through 0x17. A separate low_on_hsu property tests the competing hypothesis that 0x17 always selects the low word. These proofs do not establish multiplier-tree arithmetic or decoder correctness. The complete unmodified RTL is exercised separately in Verilator.
