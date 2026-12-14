#!/usr/bin/env bash
# Recreate every comparison in a new output root. No source or installation changes.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
env_root=$(realpath "${1:?Usage: reproduce.sh /path/to/ventus-env /full/install/prefix /new/output}")
prefix=$(realpath "${2:?missing install prefix}")
out=$(realpath -m "${3:?missing output directory}")
mkdir -p "$(dirname "$out")"
mkdir "$out"
ulimit -c 0
exec > "$out/commands.log" 2>&1
trap 'rc=$?; printf "%s\n" "$rc" > "$out/exit-code"' EXIT
set -x
date -Is
c++ --version
bash "$here/rebuild.sh" "$env_root" "$out/variants"
bash "$here/selfcheck.sh" "$out/variants" > "$out/selfcheck.log" 2>&1
bash "$here/decoder.sh" "$out/variants" > "$out/decoder.log" 2>&1
python3 "$here/scan.py" --env "$env_root" --prefix "$prefix" --out "$out/scan"
python3 "$here/experiment.py" --env "$env_root" --prefix "$prefix" --variants "$out/variants" --out "$out/full"
date -Is
