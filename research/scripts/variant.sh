#!/usr/bin/env bash
# Build isolated RTL and GVM simulators from a pinned checkout and trusted experiment patches.
set -euo pipefail
cd "$(dirname "$0")/../.."
root=$PWD
out=${1:?Usage: variant.sh /absolute/new/dir [trusted.patch ...]}
shift
[[ "$out" == /* ]] || exit 2
mkdir "$out"
trap 'rc=$?; printf "%s\n" "$rc" > "$out/exit-code"; date -Is > "$out/finished"' EXIT
exec >"$out/build.log" 2>&1
date -Is >"$out/started"
jobs=${JOBS:-16}
modes=${MODES:-nocache}
targets=${TARGETS:-both}
[[ "$targets" =~ ^(both|gvm|rtl)$ ]] || exit 2
printf 'jobs=%s modes=%s targets=%s\n' "$jobs" "$modes" "$targets" >"$out/config"
git -C gpgpu rev-parse HEAD >"$out/source.rev"
git -C gpgpu submodule status --recursive >"$out/modules.txt"
if grep -Eq '^[-+U]' "$out/modules.txt"; then echo "Submodules not pinned"; exit 2; fi
export snapshot="$out/gpgpu"
mkdir "$snapshot" "$out/spike"
git -C spike rev-parse HEAD >"$out/spike.rev"
git -C spike archive HEAD gvmref/gvmref_interface.h | tar -C "$out/spike" -xf -
git -C gpgpu archive HEAD | tar -C "$snapshot" -xf -
git -C gpgpu submodule foreach --quiet --recursive 'mkdir -p "$snapshot/$displaypath" && git archive HEAD | tar -xf - -C "$snapshot/$displaypath"'
i=0
for patch in "$@"; do
  i=$((i+1))
  cp "$patch" "$out/$i.patch"
  (cd "$snapshot" && git apply --whitespace=nowarn "$out/$i.patch")
done
cd "$snapshot"
for mode in $modes; do
  case "$mode" in
    nocache) sim=sim-verilator-nocache ;;
    withcache) sim=sim-verilator ;;
    *) echo "Unknown mode $mode"; exit 2 ;;
  esac
  opts=(-j"$jobs" RELEASE=1 GVM_TRACE=1 PREFIX="$out/overlay" GVM_REF_DIR="$root/install/lib")
  if [[ $targets != gvm ]]; then make -C "$sim" "${opts[@]}" install; fi
  if [[ $targets != rtl ]]; then make -C "$sim" -f gvm.mk "${opts[@]}" install; fi
done
(cd "$out" && sha256sum overlay/lib/*.so) >"$out/libraries.sha256"
