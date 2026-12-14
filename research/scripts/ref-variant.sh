#!/usr/bin/env bash
# Rebuild reference libraries from a fixed Spike commit plus zero or more reviewed patches.
set -euo pipefail
cd "$(dirname "$0")/../.."
out=${1:?Usage: ref-variant.sh /absolute/new/dir [relative-or-absolute.patch ...]}
shift
[[ "$out" == /* ]] || exit 2
mkdir "$out"
trap 'rc=$?; printf "%s\n" "$rc" > "$out/exit-code"; date -Is > "$out/finished"' EXIT
exec >"$out/build.log" 2>&1
date -Is > "$out/started"
rev=${REF_REV:-HEAD}
git -C spike rev-parse "$rev" >"$out/source.rev"
mkdir "$out/spike"
git -C spike archive "$rev" | tar -C "$out/spike" -xf -
i=0
for patch in "$@"; do
  i=$((i+1))
  cp "$patch" "$out/$i.patch"
  (cd "$out/spike" && git apply --whitespace=nowarn "$out/$i.patch")
done
export VENTUS_INSTALL_PREFIX="$out/install"
export SPIKE_DIR="$out/spike"
bash build-ventus.sh --build spike
(cd "$out" && sha256sum install/lib/{libgvmref.so,libspike_main.so}) >"$out/libraries.sha256"
