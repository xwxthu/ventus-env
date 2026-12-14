#!/usr/bin/env bash
# Extend a successful reproduce-all.sh output with native writeback checks
# and two C++ in-memory timing variants. Use a fresh output directory.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=$(realpath "${1:?usage: reproduce-fragments.sh /base/ventus-env /replay /new/directory cpu}")
prior=$(realpath "${2:?missing reproduce-all output}")
out=$(realpath -m "${3:?missing output directory}")
cpu=${4:?select one CPU in the current affinity set}
test "$(<"$prior/exit-code")" = 0
(cd "$prior" && sha256sum --check "$here/evidence/replay.sha256")
mkdir "$out"
exec > "$out/run.log" 2>&1
trap 'rc=$?; echo "$rc" > "$out/exit-code"; date -Is > "$out/finished"' EXIT
set -x
ulimit -c 0
date -Is > "$out/started"
python3 -B -m unittest discover -s "$here" -v
bash "$here/link-fragments.sh" "$base" "$prior/matrix/variants" "$out/overlay"
args=("$base/install" "$prior/wide" "$out/overlay" "$out/programs" --jobs "${JOBS:-5}")
python3 -B "$here/fragments.py" "${args[@]}"
python3 -B "$here/fragments.py" "${args[@]}" --verify
cmp "$out/programs/results.csv" "$here/evidence/fragments.csv"
bash "$here/profile-variants.sh" "$out/programs" "$out/timing" "$cpu"
bash "$here/profile-variants.sh" "$out/programs" "$out/timing" "$cpu" --verify
