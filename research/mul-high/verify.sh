#!/usr/bin/env bash
# Validate the original artifacts in place without creating replacement measurements.
set -eo pipefail
cd "$(dirname "$0")/../.."
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
set -u
out=${1:-$(realpath ../../experiments/runs/mul-high-20261215)}
for label in units spike-check table-build pairs-r15 baseline-verify replay-check audit-replay r13 r13-div r13-edge table table-div table-edge r15 r15-div r15-edge \
        r13-mixed r15-mixed r15-prefix r15-build/builds sample matrix audit-regression audit-r15; do
    [[ $(<"$out/$label.exit") == 0 ]] || { echo "Check $out/$label.exit" >&2; exit 1; }
done
grep -q '^OK$' "$out/units.log"
python3 -B research/mul-high/audit_spike.py "$out" --verify
python3 -B research/mul-high/audit_directed.py "$out" --verify
python3 -B research/mul-high/audit_pairs.py "$out" --verify
python3 -B research/mul-high/audit_replay.py "$out" --verify
python3 -B research/mul-high/prefix.py "$out/r15-prefix" --verify
for variant in r13 r15; do
    python3 -B research/mul-high/mixed.py "$out" "$variant" --verify
done
python3 -B research/mul-high/audit_regression.py "$out/matrix" --verify
