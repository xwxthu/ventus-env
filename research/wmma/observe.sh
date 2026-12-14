#!/usr/bin/env bash
# Count optional FP repair calls for the exact VFTTA probe under stock GVM.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
prefix=$(realpath "${1:?Usage: observe.sh /prefix /run}")
run=$(realpath "${2:?missing run}")
mkdir "$run/fixup"
for mode in gvm-no-cache gvm-with-cache; do
    case_dir="$run/vftta.vv/exact/$mode"
    out="$run/fixup/$mode"
    mkdir "$out"
    cp -L "$case_dir"/{kernel.riscv,input.bin} "$out/"
    entry=$(awk '/<probe>:/ { print $1 }' "$case_dir/../../kernel.dump")
    (cd "$out"
     VENTUS_BACKEND="$mode" VENTUS_VERILATOR_SEED=10086 VENTUS_SPIKE_LOG=0 LD_LIBRARY_PATH="$prefix/lib" \
       timeout 50 gdb -nx -batch -x "$here/fixup.gdb" --args "$run/loader" "$entry" > fixup.log 2>&1
     cmp result.bin "$case_dir/result.bin"
     echo "$mode"
     grep -E 'exited normally|^1 +breakpoint|^FIXUP_CALLS=' fixup.log)
done
