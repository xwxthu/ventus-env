#!/usr/bin/env bash
# Build the pinned toolchain and simulators without inheriting another Ventus installation.
# Use a distinct log directory for each attempt; an existing directory is never overwritten.
set -euo pipefail
cd "$(dirname "$0")/../.."
out=${1:?Usage: build.sh /absolute/path/to/new/log/dir [build-list]}
[[ "$out" == /* ]] || { echo 'Log directory must be absolute' >&2; exit 2; }
mkdir "$out"
trap 'rc=$?; printf "%s\n" "$rc" > "$out/exit-code"; date -Is > "$out/finished"' EXIT
exec >"$out/build.log" 2>&1
date -Is > "$out/started"
git rev-parse HEAD >"$out/source.rev"
git submodule status --recursive >"$out/modules.txt"
unset LLVM_DIR SYSTEMC_DIR SYSTEMC_INSTALL_DIR CYCLESIM_DIR GPGPU_DIR POCL_DIR DRIVER_DIR SBTSIM_DIR SPIKE_DIR OCL_ICD_DIR OPENCL_CTS_DIR RODINIA_DIR
export VENTUS_INSTALL_PREFIX="$PWD/install"
export BUILD_TYPE=Release
{
  uname -sm
  nproc
  for v in git cmake ninja cc c++ verilator firtool java; do
    echo "== $v =="
    "$v" --version 2>&1 | sed -n '1,3p'
  done
} >"$out/toolchain.txt"
printf '%q ' bash build-ventus.sh >"$out/command.sh"
if [[ -n ${2:-} ]]; then printf '%q ' --build "$2" >>"$out/command.sh"; fi
echo >>"$out/command.sh"
if [[ -n ${2:-} ]]; then
  bash build-ventus.sh --build "$2"
else
  bash build-ventus.sh
fi
