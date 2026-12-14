#!/usr/bin/env bash
# Compile a pinned GVM simulator with or without the historical FPU width regression.
set -euo pipefail
if (( $# != 3 )); then
    echo "usage: $0 NEW_BUILD_DIR {h01|h01-r4|clean-r4} {nocache|withcache}" >&2
    exit 2
fi
out=$(realpath -m "$1")
kind="$2"
mode="$3"
case "$kind" in
    h01) source_rev=a17507dc69e269981e7ec8cc32fd44f64e880c03 ;;
    h01-r4|clean-r4) source_rev=b405cd76326773eee3b434907a26cfd306cdee80 ;;
    *) exit 2 ;;
esac
case "$mode" in
    nocache) sim="sim-verilator-nocache" ;;
    withcache) sim="sim-verilator" ;;
    *) exit 2 ;;
esac
ref=44b121e9f068ef8a2ddb50447d6ad2debdcc9948
jobs=${JOBS:-12}
mkdir "$out"
finish_build() {
    local result=$?
    printf "%s\n" "$result" > "$out/exit-code"
    date -Is > "$out/finished"
}
trap finish_build EXIT
exec >"$out/build.log" 2>&1
cd "$(dirname "$0")/../../.."
root=$PWD
date -Is > "$out/started"
printf 'jobs=%s modes=%s targets=gvm kind=%s\n' "$jobs" "$mode" "$kind" > "$out/config"
git -C gpgpu rev-parse "$source_rev" > "$out/source.rev"
git -C spike rev-parse "$ref" > "$out/spike.rev"
# The top-level and nested submodule checkouts must match those at the pinned revision.
git -C gpgpu diff --quiet "$source_rev" HEAD -- dependencies .gitmodules
git -C gpgpu submodule status --recursive > "$out/modules.txt"
if grep -Eq '^[-+U]' "$out/modules.txt"; then echo "Submodules not pinned"; exit 2; fi
export snapshot="$out/gpgpu"
mkdir "$snapshot" "$out/spike"
git -C spike archive "$ref" gvmref/gvmref_interface.h | tar -C "$out/spike" -xf -
git -C gpgpu archive "$source_rev" | tar -C "$snapshot" -xf -
# Expand displaypath in each submodule, after git sets it.
# shellcheck disable=SC2016
git -C gpgpu submodule foreach --quiet --recursive 'mkdir -p "$snapshot/$displaypath" && git archive HEAD | tar -xf - -C "$snapshot/$displaypath"'
if [[ "$kind" != clean-r4 ]]; then
    cp research/history/H01.patch "$out/1.patch"
    (cd "$snapshot" && git apply --whitespace=nowarn "$out/1.patch")
fi
sha256sum "$snapshot/ventus/src/pipeline/execution.scala" "$root/install/lib/libgvmref.so" > "$out/inputs.sha256"
make -C "$snapshot/$sim" -f gvm.mk -j"$jobs" VLIB_NPROC_CPU="$jobs" RELEASE=1 GVM_TRACE=1 PREFIX="$out/overlay" \
    GVM_REF_DIR="$root/install/lib" install
(cd "$out" && sha256sum overlay/lib/*.so) > "$out/libraries.sha256"
