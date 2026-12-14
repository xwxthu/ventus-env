#!/usr/bin/env bash
# No API calls. Build in two fresh directories or verify a previous archive.
set -euo pipefail
if [[ $# != 5 || ($1 != run && $1 != verify) ]]; then
  echo "Usage: bash queries.sh {run|verify} ALU SEARCH ACTIVE CONFIRM" >&2
  exit 2
fi
h=$(cd "$(dirname "$0")" && pwd -P)
a=$(realpath "$2")
s=$(realpath "$3")
t=$(realpath -m "$4")
c=$(realpath -m "$5")
verify=()
if [[ $1 = run ]]; then
  [[ ! -e "$t" && ! -e "$c" && "$t" != "$c" ]] || { echo 'Choose two new output directories' >&2; exit 2; }
  mkdir -m700 "$t" "$c"
  cp "$h/protocols/active.md" "$t/protocol.md"
  cp "$h/protocols/refine.md" "$t/refine.md"
  cp "$h/protocols/confirm.md" "$c/protocol.md"
else
  cmp "$h/protocols/active.md" "$t/protocol.md"
  cmp "$h/protocols/refine.md" "$t/refine.md"
  cmp "$h/protocols/confirm.md" "$c/protocol.md"
  verify=(--verify)
fi
query_stage() {
  local stage=$1
  shift
  echo "Stage $stage"
  python3 -B "$h/$stage.py" "$@" "${verify[@]}"
}
query_stage active_sample "$a" "$s" "$t"
query_stage active "$t" "$t/active"
query_stage active_score "$a" "$t" "$t/active" "$t/check"
query_stage partitions "$t" "$t/refine"
query_stage partitions_audit "$t" "$t/active" "$t/check" "$t/refine" "$t/limit"
query_stage confirm_sample "$a" "$s" "$t" "$c"
query_stage confirm "$c" "$c/active"
query_stage confirm_score "$a" "$c" "$c/active" "$c/check"
query_stage ports "$c/active" "$c/check" "$c/ports"
