#!/usr/bin/env bash
# Relink only processor.cc against a clean, already built Spike.
# Uses no install step and never writes into the source checkout.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(realpath "${1:?Usage: rebuild.sh /path/to/ventus-env /new/output}")
out=$(realpath -m "${2:?missing output}")
rev=44b121e9f068ef8a2ddb50447d6ad2debdcc9948
build="$repo/spike/build"
# Both builds extract the same upstream source, even after the submodule
# advances to the fix. The existing archive contributes no processor.o.
git -C "$repo/spike" cat-file -e "$rev^{commit}"
if ! git -C "$repo/spike" diff --quiet "$rev" -- riscv spike_main fesvr softfloat disasm fdt \
    ':(exclude)riscv/processor.cc'; then
    echo "Unrelated Spike implementation changes found. Use a matching baseline build tree." >&2
    exit 2
fi
mkdir "$out"
mkdir "$out/source" "$out/stock" "$out/fixed"
exec >"$out/rebuild.log" 2>&1
set -x
git -C "$repo/spike" rev-parse HEAD > "$out/build-checkout.rev"
printf '%s\n' "$rev" > "$out/baseline.rev"
git -C "$repo/spike" archive "$rev" | tar -xf - -C "$out/source"
cd "$out/source"
git init -q
git apply --check "$here/spike-mma.patch"
mkdir build
cp "$build"/{config.h,insn_list.h} build/
libs=("$build"/lib{riscv,disasm,softfloat,fesvr,fdt}.a)
sha256sum build/*.h "$build/spike_device.o" "${libs[@]}" "$here/spike-mma.patch" >"$out/inputs.sha256"
for name in stock fixed; do
    if [[ "$name" == fixed ]]; then git apply "$here/spike-mma.patch"; fi
    (
      cd build
      c++ -std=c++17 -O2 -g -fPIC -I. -I.. -I../fesvr -I../riscv -I../disasm -I../customext \
          -I../fdt -I../softfloat -I../spike_main -I../spike_dasm -I../gvmref \
          -c ../riscv/processor.cc -o "$out/$name/processor.o"
      c++ -shared -Wl,--export-dynamic -Wl,-Map,"$out/$name/link.map" -o "$out/$name/libspike_main.so" \
          "$build/spike_device.o" "$out/$name/processor.o" "${libs[@]}" "${libs[@]}" -lpthread
      if grep -Fq 'libriscv.a(processor.o)' "$out/$name/link.map"; then
        echo "Unexpected baseline processor.o extracted from archive" >&2
        exit 1
      fi
      sha256sum "$out/$name/libspike_main.so" >> "$out/outputs.sha256"
    )
done
