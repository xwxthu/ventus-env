#!/usr/bin/env bash
# Replay frozen observations and scoring. The optional --rtl switch recompiles every circuit.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
d=$(realpath "$1")
a=$(realpath "$2")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export PYTHONDONTWRITEBYTECODE=1
python3 "$here/study.py" analyze "$d/screen2" "$d/paired" --csv "$work/results.csv"
python3 "$here/transition.py" "$d/screen2" "$d/transition" --verify --csv "$work/transition.csv"
python3 "$here/report.py" "$d/screen2" "$work/results.csv" "$work/transition.csv" > "$work/summary.json"
python3 "$here/adaptive.py" analyze "$d/transition" "$d/adaptive" --csv "$work/adaptive.csv"
python3 "$here/followup.py" "$d/transition" "$d/adaptive" "$work/adaptive.csv" --csv "$work/followup.csv"
for f in results.csv transition.csv summary.json adaptive.csv followup.csv; do
    cmp "$work/$f" "$a/$f"
done
if [ "${3:-}" = --rtl ]; then
    mkdir "$work/rtl"
    for m in ImmGen ShiftRightJam ShiftBoard RRPriorityEncoder; do
        cp "$d/screen2/$m/original.sv" "$work/rtl/$m.sv"
    done
    python3 "$here/bench.py" "$work/rtl" "$work/screen2"
    python3 "$here/transition.py" "$work/screen2" "$work/transition" --csv "$work/rebuilt.csv"
    cmp "$a/transition.csv" "$work/rebuilt.csv"
    (cd "$work"; find screen2 transition -type f ! -name proof.log ! -name tools.json -print0) |
        while IFS= read -r -d '' f; do cmp "$work/$f" "$d/$f"; done
fi
echo "Paired study and one-step experiments verified offline."
