# Reconvergence stack occupancy and output monitoring

Use an R5 hardware build containing both generated models. From the Ventus environment root, set `models` to the archived GPGPU directory that contains sim-verilator and sim-verilator-nocache. The experiment checks both file pairs for binary identity before running a single copy with Icarus Verilog.

```bash
lab=research/core/stack
out="$(mktemp -d)/run"
python3 -B "$lab/stack.py" --models "$models" --out "$out"
python3 -B "$lab/stack.py" --out "$out" --verify
```

The generated stack and its memory are unmodified. Each divergence pushes a parent record then a deferred path. One matching join starts the second subtree with the parent record still live. Another matching join restores the parent. A nonmatching address must leave the stack intact. The shadow model in testbench.sv uses the intended actions and masks. At every event it compares the empty and jump flags, the valid stack pointers, and both fields of a taken jump. Python reconstructs the trace from the intended operations and cross-checks every diagnostic.

Three tree families cover 1 through 32 active lanes with two permutations. Under smaller-first scheduling the additional capacity for n lanes, D(n), is zero at n=1 and n otherwise. The tight family always executes one lane first. The balanced family halves the population. The random family samples a nonempty first path of at most half the lanes. These are abstract structured trees supplied to the real stack module, not programs executed by the full processor. The two deliberately larger-first controls at 17 and 18 lanes illustrate what changes when the scheduling premise is removed.

Faults 1, 2 and 3 each change one bit of respectively the deferred address, deferred mask or parent mask at one push, only on the DUT side. The program includes every push of one tight 32-lane tree. Error bits 1, 2, 4, 8, 16, 32, 64 indicate empty flag, jump, next PC, mask, capacity, write pointer and read pointer respectively. Read pointers and data have no semantic meaning on an empty stack. After an over-capacity event the original stimuli continue in open loop, so later symptoms are not counted as independent failures.
