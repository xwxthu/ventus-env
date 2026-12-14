#!/usr/bin/env bash
# Run the upstream helper and source-level tests against the isolated sources.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(realpath "${1:?Usage: selfcheck.sh /path/to/variants}")
cd "$root/source"
for stage in 1 2; do
    testbase="tests/ventus_extra_stage${stage}"
    python3 "${testbase}_static.py"
    c++ -std=c++17 -O2 -Iriscv "${testbase}_semantics.cc" -o "$root/stage$stage"
    "$root/stage$stage"
    echo "Spike stage $stage arithmetic and validation tests passed"
done
python3 -m unittest discover -s "$here" -v
