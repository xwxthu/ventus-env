#!/usr/bin/env bash
# Build isolated RTL and GVM simulators from a pinned checkout and trusted experiment patches.
set -euo pipefail
cd "$(dirname "$0")/../.."
root=$PWD
out=${1:?Usage: variant.sh /absolute/new/dir [trusted.patch ...]}
shift
[[ "$out" == /* ]] || exit 2
mkdir "$out"
record_build_status() {
  local status=$?
  printf "%s\n" "$status" > "$out/exit-code"
  date -Is > "$out/finished"
}
trap record_build_status EXIT
# EXIT alone can see a successful last command when a signal interrupted make.
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
exec >"$out/build.log" 2>&1
date -Is >"$out/started"
jobs=${JOBS:-16}
modes=${MODES:-nocache}
targets=${TARGETS:-both}
[[ -n "${modes// /}" ]] || exit 2
[[ "$targets" =~ ^(both|gvm|rtl)$ ]] || exit 2
printf 'jobs=%s modes=%s targets=%s\n' "$jobs" "$modes" "$targets" >"$out/config"
gpgpu_rev=$(git -C gpgpu rev-parse --verify "${GPGPU_REV:-HEAD}^{commit}")
spike_rev=$(git -C spike rev-parse --verify "${SPIKE_REV:-HEAD}^{commit}")
mapfile -t nested < <(git -C gpgpu ls-tree -r HEAD | awk '$1 == "160000" {print $4}')
git -C gpgpu diff --quiet "$gpgpu_rev" HEAD -- .gitmodules "${nested[@]}" || { echo "Nested module revisions differ"; exit 2; }
echo "$gpgpu_rev" >"$out/source.rev"
git -C gpgpu submodule status --recursive >"$out/modules.txt"
if grep -Eq '^[-+U]' "$out/modules.txt"; then echo "Submodules not pinned"; exit 2; fi
export snapshot="$out/gpgpu"
mkdir "$snapshot" "$out/spike"
echo "$spike_rev" >"$out/spike.rev"
git -C spike archive "$spike_rev" gvmref/gvmref_interface.h | tar -C "$out/spike" -xf -
git -C gpgpu archive "$gpgpu_rev" | tar -C "$snapshot" -xf -
# Expand the path variables in each submodule shell.
# shellcheck disable=SC2016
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
    nocache) sim="sim-verilator-nocache" ;;
    withcache) sim="sim-verilator" ;;
    *) echo "Unknown mode $mode"; exit 2 ;;
  esac
  opts=(-j"$jobs" RELEASE=1 GVM_TRACE=1 PREFIX="$out/overlay" GVM_REF_DIR="$root/install/lib")
  if [[ $targets != gvm ]]; then make -C "$sim" "${opts[@]}" install; fi
  if [[ $targets != rtl ]]; then make -C "$sim" -f gvm.mk "${opts[@]}" install; fi
done
(cd "$out" && sha256sum overlay/lib/*.so) >"$out/libraries.sha256"
