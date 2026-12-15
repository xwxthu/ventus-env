#!/usr/bin/env bash
# Replay the whole-machine measurements using the archived, isolated libraries.
set -eo pipefail
out=$(realpath -m "${1:?Usage: bash replay.sh /absolute/new/out directed or matrix}")
mode=${2:?Choose directed or matrix}
[[ $mode == directed || $mode == matrix ]] || exit 2
mkdir "$out"
cd "$(dirname "$0")/../.."
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
set -u
here="$PWD/research/mul-high"

record_step() {
    local name=$1 rc=0
    shift
    "$@" >"$out/$name.log" 2>&1 || rc=$?
    echo "$rc" >"$out/$name.exit"
    if ((rc)); then tail -15 "$out/$name.log" >&2; fi
    return "$rc"
}

record_step spike-check python3 -B "$here/audit_spike.py" "$out"
if [[ $mode == directed ]]; then
    for revision in r13 table r15; do
        record_step "$revision-suite" bash "$here/suite.sh" "$out" "$revision"
    done
    record_step audit-r15 python3 -B "$here/audit_directed.py" "$out"
    record_step pairs-r15 python3 -B "$here/audit_pairs.py" "$out"
    for revision in r13 r15; do
        record_step "$revision-mixed" python3 -B "$here/mixed.py" "$out" "$revision"
    done
    record_step r15-prefix python3 -B "$here/prefix.py" "$out/r15-prefix"
    cat "$out/arithmetic-r15.json" "$out"/{r13,r15}-mixed/summary.json "$out/r15-prefix/summary.json"
else
    builds=$(realpath ../../experiments/build-logs)
    for tag in rtl nocache-rtl gvm nocache-gvm; do
        build="$builds/core-R15-$tag-20261215"
        [[ -f $build/exit-code && $(<"$build/exit-code") == 0 ]] || exit 2
        (cd "$build" && sha256sum --quiet --check libraries.sha256)
    done
    record_step matrix bash "$here/regression.sh" "$out/matrix" &
    job=$!
    rc=0
    record_step sample python3 -B "$here/sample.py" "$out/matrix" || rc=$?
    wait "$job" || rc=$?
    if ((rc)); then exit "$rc"; fi
    record_step audit-regression python3 -B "$here/audit_regression.py" "$out/matrix"
    cat "$out/audit-regression.log"
fi
