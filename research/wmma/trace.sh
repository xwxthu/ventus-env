#!/usr/bin/env bash
# Optional diagnostic. Requires GDB and local tracing of child processes.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
prefix=$(realpath "${1:?Usage: trace.sh /prefix /variants /run}")
variants=$(realpath "${2:?missing variants}")
run=$(realpath "${3:?missing run}")
mkdir "$run/dispatch"
for mode in stock fixed; do
    case_dir="$run/mma.m8n8k16.row.row.f32.f16.f16.f32/exact/$mode"
    out="$run/dispatch/$mode"
    mkdir "$out"
    cp -L "$case_dir"/{kernel.riscv,input.bin} "$out/"
    entry=$(awk '/<probe>:/ { print $1 }' "$case_dir/../../kernel.dump")
    (cd "$out"
     VENTUS_BACKEND=spike VENTUS_SPIKE_LOG=0 LD_LIBRARY_PATH="$variants/$mode:$prefix/lib" \
        timeout 45 gdb -nx -batch -x "$here/trace.gdb" --args "$run/loader" "$entry" > trace.log 2>&1
     grep -E '^#0 |^\$1 = ' trace.log)
done
