#!/usr/bin/env bash
# Start each full 21-case configuration as soon as its isolated build succeeds.
set -eo pipefail
cd "$(dirname "$0")/../.."
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
set -u
exp=$(realpath ../../experiments)
out=${1:?empty output directory for the full R15 regression}
mkdir "$out"
check_build() {
    local build=$1
    while [[ ! -f $build/exit-code ]]; do sleep 5; done
    [[ $(<"$build/exit-code") == 0 ]] && (cd "$build" && sha256sum --quiet --check libraries.sha256)
}
pids=()
for cache in withcache nocache; do
    prefix=
    if [[ $cache == nocache ]]; then prefix=nocache-; fi
    for target in gvm rtl; do
        build="$exp/build-logs/core-R15-$prefix$target-20261215"
        label=$cache-$target
        (
            rc=0
            if check_build "$build"; then
                python3 -B research/lifetime/run.py "$cache" "$target" --jobs "${JOBS:-56}" \
                  --build "$build" --reference "$exp/build-logs/ref-R5-20261212-194737/install" \
                  --out "$out" >"$out/$label.log" 2>&1 || rc=$?
            else
                rc=2
            fi
            echo "$rc" >"$out/$label.exit"
            exit "$rc"
        ) &
        pids+=("$!")
    done
done
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=$?; done
exit "$rc"
