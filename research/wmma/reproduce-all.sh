#!/usr/bin/env bash
# Rebuild both controls and regenerate the native and online results from an
# independent run directory. The pinned Ventus build is read only.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(realpath "${1:?usage: reproduce-all.sh /base/ventus-env /new/directory}")
out=$(realpath -m "${2:?missing output directory}")
jobs=${JOBS:-3}
mkdir "$out"
exec > "$out/replay.log" 2>&1
trap 'rc=$?; echo "$rc" > "$out/exit-code"; date -Is > "$out/finished"' EXIT
set -x
date -Is > "$out/started"
ulimit -c 0
bash "$here/reproduce.sh" "$root" "$root/install" "$out/matrix"
python3 "$here/wide.py" "$root/install" "$out/matrix/variants" "$out/wide" --jobs "$jobs"
python3 "$here/audit_wide.py" "$out/wide" > "$out/wide-audit.json"
cmp "$out/wide/results.csv" "$here/evidence/wide.csv"
python3 "$here/tiles.py" "$out/matrix/full" "$root/install" "$out/tiles" --jobs "$jobs"
bash "$here/link-monitor.sh" "$root" "$out/overlay"
python3 "$here/monitor.py" "$root/install" "$out/tiles" "$out/overlay" "$out/online" --jobs "$jobs"
python3 "$here/audit.py" "$out/matrix" "$out/tiles" "$out/overlay" "$out/online" "$out/report"
cmp "$out/report/matrix-rows.tex" "$here/evidence/matrix-rows.tex"
cmp "$out/online/results.csv" "$here/evidence/online.csv"
