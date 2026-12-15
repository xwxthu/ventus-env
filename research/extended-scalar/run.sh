#!/usr/bin/env bash
# Rebuild in new output paths, or verify the archived experiment without modifying it.
set -eo pipefail
[[ $# == 3 ]] || { echo "Usage: bash run.sh {run|verify} BUILD RUN" >&2; exit 2; }
build=$(realpath -m "$2")
run_dir=$(realpath -m "$3")
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$here/../.."
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
set -u
archives=$(realpath ../../experiments/build-logs)
ref="$archives/ref-R5-20261212-194737/install"

archive_step() {
    local label=$1 rc=0
    shift
    "$@" >"$run_dir/$label.log" 2>&1 || rc=$?
    echo "$rc" >"$run_dir/$label.exit"
    if [[ $rc != 0 ]]; then tail -20 "$run_dir/$label.log" >&2; fi
    return "$rc"
}

sample_loaded() {
    local attempt
    for attempt in {1..6}; do
        sleep 30
        if python3 -B "$here/loaded.py" "$run_dir" >"$run_dir/sample-$attempt.json"; then
            mv "$run_dir/sample-$attempt.json" "$run_dir/loaded.json"
            return 0
        fi
    done
    return 1
}

case "$1" in
run)
    [[ ! -e $build && ! -e $run_dir && $build != "$run_dir" ]] || {
        echo "Choose two new directories to preserve prior runs." >&2
        exit 2
    }
    mkdir -p "$build" "$run_dir"
    archive_step units python3 -B gpgpu/sim-verilator/tests/test_gvm_coverage.py -v
    python3 -B "$here/build.py" "$build" >"$build/build.log" 2>&1
    archive_step smoke python3 -B "$here/check.py" smoke "$build" "$run_dir"
    pids=()
    for cache in nocache withcache; do
        prefix=
        if [[ $cache == nocache ]]; then prefix=nocache-; fi
        archive_step "$cache-rtl" python3 -B research/lifetime/run.py "$cache" rtl --jobs 16 \
            --build "$archives/core-R12-${prefix}rtl-20261214" --reference "$ref" --out "$run_dir" &
        pids+=("$!")
        archive_step "$cache-gvm" python3 -B "$here/check.py" "$cache" "$build" "$run_dir" --jobs 56 &
        pids+=("$!")
    done
    archive_step loaded sample_loaded &
    pids+=("$!")
    rc=0
    archive_step directed python3 -B "$here/directed.py" "$build" "$run_dir/directed" --jobs 4 || rc=$?
    if [[ $rc == 0 ]]; then
        archive_step breakdown python3 -B "$here/breakdown.py" "$run_dir/directed" || rc=$?
        archive_step heartwall python3 -B "$here/heartwall.py" "$run_dir" || rc=$?
    fi
    for pid in "${pids[@]}"; do wait "$pid" || rc=$?; done
    if [[ $rc != 0 ]]; then exit "$rc"; fi
    archive_step heartwall.audit python3 -B "$here/audit_heartwall.py" "$run_dir"
    archive_step audit python3 -B "$here/audit.py" "$build" "$run_dir"
    ;;
verify)
    for label in units smoke loaded nocache-rtl nocache-gvm withcache-rtl withcache-gvm \
            directed breakdown heartwall heartwall.audit audit; do
        [[ $(<"$run_dir/$label.exit") == 0 ]] || { echo "Check $label.exit" >&2; exit 1; }
    done
    python3 -B "$here/smoke_verify.py" "$build" "$run_dir"
    python3 -B "$here/directed.py" "$build" "$run_dir/directed" --verify
    python3 -B "$here/breakdown.py" "$run_dir/directed" --verify
    python3 -B "$here/audit_heartwall.py" "$run_dir" --verify
    python3 -B "$here/audit.py" "$build" "$run_dir" --verify
    ;;
*) echo "Expected run or verify" >&2; exit 2 ;;
esac
