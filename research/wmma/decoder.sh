#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(realpath "${1:?Usage: decoder.sh /path/to/variants}")
cd "$root/source/build"
c++ -std=c++17 -O2 -I. -I.. -I../riscv -I../fesvr -I../softfloat -I../disasm -I../gvmref \
    "$here/decoder.cc" -L"$root/stock" -lspike_main -ldl -o "$root/decoder"
for mode in stock fixed; do
  (cd "$root/$mode"
   LD_LIBRARY_PATH="$root/$mode" ../decoder > decode.log
   echo "$mode"
   cat decode.log)
done
cmp "$root"/{stock,fixed}/compressed.tsv
grep -qx misrouted=0 "$root/fixed/decode.log"
sha256sum "$root"/{stock,fixed}/compressed.tsv
