#!/usr/bin/env bash
# Execute the arithmetic corpus on the original, table-only or corrected backend pair.
set -eo pipefail
cd "$(dirname "$0")/../.."
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
set -u
exp=$(realpath ../../experiments)
out=${1:?run directory}
mode=${2:?r13, table or r15}
build="$exp/build-logs"
case "$mode" in
    r13) nocache="$build/scalar-r13-20261215/overlay/lib"; withcache=$nocache ;;
    table) nocache="$build/mul-high-20261215/table/lib"; withcache=$nocache ;;
    r15) nocache="$build/core-R15-nocache-gvm-20261215/overlay/lib"; withcache="$build/core-R15-gvm-20261215/overlay/lib" ;;
    *) exit 2 ;;
esac
for script in measure divide edge_div; do
    case "$script" in
        measure) label=$mode ;;
        divide) label=$mode-div ;;
        edge_div) label=$mode-edge ;;
    esac
    [[ ! -e $out/$label && ! -e $out/$label.log ]] || exit 2
    rc=0
    taskset -c 64-95 nice -n 5 python3 -B "research/mul-high/$script.py" "$out/$label" \
        --nocache "$nocache" --withcache "$withcache" --jobs "${JOBS:-3}" >"$out/$label.log" 2>&1 || rc=$?
    echo "$rc" >"$out/$label.exit"
    if ((rc)); then tail -8 "$out/$label.log"; exit "$rc"; fi
done
