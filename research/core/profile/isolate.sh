#!/usr/bin/env bash
# Rebuild only gvm.cpp against the original simulator archive. Do not use any new RTL.
set -euo pipefail
env_root=$(realpath "${1:?Usage: isolate.sh /path/to/base-ventus-env /new/output}")
out=$(realpath -m "${2:?missing output directory}")
base=a17507dc69e269981e7ec8cc32fd44f64e880c03
spike=44b121e9f068ef8a2ddb50447d6ad2debdcc9948
sim=sim-verilator-nocache
build="$env_root/gpgpu/$sim/build/libVentusGVM/release"
lib="$env_root/install/lib"
mkdir "$out"
exec >"$out/build.log" 2>&1
trap 'rc=$?; echo "$rc" > "$out/exit-code"' EXIT
set -x
cmp "$build/libVentusGVM.so" "$lib/libVentusGVM-nocache.so"
sha256sum "$build"/{ventus_rtlsim.o,gvm.o,libVdut.a,libverilated.a} "$lib"/{libVentusGVM-nocache.so,libgvmref.so} > "$out/inputs.sha256"
ar p "$build/libVdut.a" gvm.o | cmp - "$build/gvm.o"
g++ --version
vroot=$(sed -n 's/^VERILATOR_ROOT = //p' "$build/Vdut.mk")
test -d "$vroot/include"
flags=(-O2 -fvisibility=hidden -fPIC -std=c++20 -DSPDLOG_ACTIVE_LEVEL=SPDLOG_LEVEL_TRACE -DENABLE_GVM=1)
for mode in stock bounds init both; do
  dir="$out/$mode"
  mkdir -p "$dir/"{lib,gpgpu,spike}
  git -C "$env_root/gpgpu" archive "$base" "$sim/gvm.cpp" "$sim/gvm.hpp" "$sim/gvm_structs.hpp" \
      "$sim/gvm_global_var.hpp" "$sim/gvm_macro.h" "$sim/ventus_rtlsim.h" | tar -C "$dir/gpgpu" -xf -
  git -C "$env_root/spike" archive "$spike" gvmref/gvmref_interface.h | tar -C "$dir/spike" -xf -
  cd "$dir"
  src="$dir/gpgpu/$sim/gvm.cpp"
  python3 - "$mode" "$src" <<'PY'
from pathlib import Path
import sys
mode, path = sys.argv[1], Path(sys.argv[2])
code = path.read_text()
if mode in ("init", "both"):
    for old in ("dut_active_warp_t d;", "insn_t d;"):
        assert code.count(old) == 1
        code = code.replace(old, old[:-1]+"{};")
if mode in ("bounds", "both"):
    old = "    ++it;\n    bool retiring = true;"
    assert code.count(old) == 1
    code = code.replace(old, "    if (it != warp.second.insns.end()) ++it;\n    bool retiring = true;")
path.write_text(code)
PY
  if [[ "$mode" != stock ]]; then
    diff -u "$out/stock/gpgpu/$sim/gvm.cpp" "$src" > change.patch || test $? -eq 1
  fi
  g++ -I. -I"$vroot/include" -I"$vroot/include/vltstd" -DVERILATOR=1 -DVM_COVERAGE=0 -DVM_SC=0 \
      -DVM_TIMING=0 -DVM_TRACE=1 -DVM_TRACE_FST=1 -DVM_TRACE_VCD=0 -DVM_TRACE_SAIF=0 -DVM_VPI=0 \
      -faligned-new -fcf-protection=none "${flags[@]}" -Os -ffile-prefix-map="$dir=$env_root" \
      -c -o gvm.o "$src"
  if [[ "$mode" == stock ]]; then cmp "$build/gvm.o" gvm.o; fi
  cp "$build/libVdut.a" libVdut.a
  ar rD libVdut.a gvm.o
  if [[ "$mode" == stock ]]; then cmp "$build/libVdut.a" libVdut.a; fi
  g++ "${flags[@]}" -lc -shared -o lib/libVentusGVM-nocache.so \
      "$build/ventus_rtlsim.o" libVdut.a "$build/libverilated.a" \
      -lspdlog -lfmt -pthread -lpthread -lz -latomic -llz4 \
      -lgvmref -L"$lib" -Wl,--enable-new-dtags -Wl,-rpath,'$ORIGIN'
  if [[ "$mode" == stock ]]; then cmp "$lib/libVentusGVM-nocache.so" lib/libVentusGVM-nocache.so; fi
  sha256sum gvm.o libVdut.a lib/libVentusGVM-nocache.so > outputs.sha256
done
