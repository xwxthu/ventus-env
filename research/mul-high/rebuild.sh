#!/usr/bin/env bash
# Assemble fresh Scala, Verilator and C++ objects. Keep both control and checker libraries isolated.
set -eo pipefail
cd "$(dirname "$0")/../.."
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
set -u
out=${1:?output log directory}
prefix=${2:?absolute path prefix for four fresh build directories}
export GPGPU_REV=4ad3237 SPIKE_REV=d264ace
mkdir -p "$out"
pids=()
for cache in withcache nocache; do
    for target in gvm rtl; do
        name="$cache-$target"
        case "$name" in
            withcache-gvm) cpu=128-157; tag=gvm ;;
            nocache-gvm) cpu=192-221; tag=nocache-gvm ;;
            withcache-rtl) cpu=158-187; tag=rtl ;;
            nocache-rtl) cpu=222-251; tag=nocache-rtl ;;
        esac
        build="$prefix-$tag-20261215"
        [[ ! -e $build ]] || { echo "Output exists $build" >&2; exit 1; }
        (
            rc=0
            MODES=$cache TARGETS=$target JOBS=28 taskset -c "$cpu" nice -n 8 bash research/scripts/variant.sh "$build" \
              >"$out/$name.build.log" 2>&1 || rc=$?
            echo "$rc" >"$out/$name.build.exit"
            exit "$rc"
        ) &
        pids+=("$!")
    done
done
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=$?; done
exit "$rc"
