#!/usr/bin/env bash
# Reuse the decoder-corrected processor.o. Recompile only the observed
# instruction implementation in the isolated output directory.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(realpath "${1:?usage: link-fragments.sh /base/ventus-env /replay/matrix/variants /new/output}")
variants=$(realpath "${2:?missing Spike variants}")
out=$(realpath -m "${3:?missing output directory}")
mkdir "$out"
exec > "$out/build.log" 2>&1
trap 'rc=$?; echo "$rc" > "$out/exit-code"' EXIT
set -x
build="$root/spike/build"
src="$variants/source"
cd "$src"
sha256sum --check "$variants/inputs.sha256"
sha256sum --check "$variants/outputs.sha256"
git -C "$root/spike" show "$(cat "$variants/baseline.rev"):riscv/ventus_custom.cc" | cmp - riscv/ventus_custom.cc
sha256sum "$here"/{link-fragments.sh,fragments.hpp,replay.cc} "$variants/fixed/processor.o" \
    "$src/riscv/ventus_custom.cc" "$src/riscv/ventus_mma.h" > "$out/inputs.sha256"
# Read the exact lvalue returned by VU.elt after the regular assignment.
python3 - "$out" <<'PY'
from pathlib import Path
import difflib
import sys
old = Path("riscv/ventus_custom.cc").read_text()
before = """  for (int reg = 0; reg < carrier_regs; ++reg) {
    for (reg_t lane = 0; lane < VENTUS_CUSTOM_LANES; ++lane)
      p->VU.elt<uint32_t>(-1, rd_base + reg, lane, true) =
          regs[rd_base + uint32_t(reg)][lane];
  }"""
after = """  mma_probe::Log capture(insn.bits());
  for (int reg = 0; reg < carrier_regs; ++reg) {
    for (reg_t lane = 0; lane < VENTUS_CUSTOM_LANES; ++lane) {
      auto& dst = p->VU.elt<uint32_t>(-1, rd_base + reg, lane, true);
      dst = regs[rd_base + uint32_t(reg)][lane];
      capture.write(rd_base + reg, lane, dst);
    }
  }"""
if old.count(before) != 1:
    raise ValueError("unexpected MMA writeback")
new = '#include "fragments.hpp"\n' + old.replace(before, after)
out = Path(sys.argv[1])
(out / "ventus_custom.cc").write_text(new)
(out / "observer.patch").write_text("".join(difflib.unified_diff(
    old.splitlines(True), new.splitlines(True), "a/riscv/ventus_custom.cc", "b/riscv/ventus_custom.cc")))
PY
cd "$src/build"
c++ --version
c++ -std=c++17 -O2 -g -fPIC -I. -I.. -I../fesvr -I../riscv -I../disasm -I../customext \
    -I../fdt -I../softfloat -I../spike_main -I../spike_dasm -I../gvmref -I"$here" \
    -c "$out/ventus_custom.cc" -o "$out/ventus_custom.o"
libs=("$build"/lib{riscv,disasm,softfloat,fesvr,fdt}.a)
cd "$out"
c++ -shared -Wl,--export-dynamic -Wl,-Map,link.map -o libspike_main.so \
    "$build/spike_device.o" "$variants/fixed/processor.o" ventus_custom.o "${libs[@]}" "${libs[@]}" -lpthread
if grep -Eq 'libriscv.a\((processor|ventus_custom)\.o\)' link.map; then exit 1; fi
c++ -std=c++17 -O2 -Wall -Wextra -Werror "$here/replay.cc" -o replay
sha256sum libspike_main.so replay > outputs.sha256
