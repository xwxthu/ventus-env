#!/usr/bin/env bash
# Reuse the original generated DUT archives. Recompile only the two enqueue
# blocks per backend in a separate directory, then tap the existing DPI data.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(realpath "${1:?usage: link-monitor.sh /base/ventus-env /new/directory}")
out=$(realpath -m "${2:?missing output directory}")
mkdir "$out"
trap 'rc=$?; echo "$rc" > "$out/exit-code"' EXIT
exec > "$out/build.log" 2>&1
set -x
lib="$root/install/lib"
mkdir "$out/lib"
cd "$out"
g++ --version
flags=(-O2 -fvisibility=hidden -fPIC -std=c++20 -DENABLE_GVM=1 -DVENTUS_RTL_MODEL_THREADS=8)
sha256sum "$here"/{link-monitor.sh,instrument.py,monitor.cc} "$lib"/libgvmref.so > inputs.sha256
for mode in nocache withcache; do
    mkdir "$out/$mode"
    cd "$out/$mode"
    if [[ $mode == nocache ]]; then
        build="$root/gpgpu/sim-verilator-nocache/build/libVentusGVM/release"
    else
        build="$root/gpgpu/sim-verilator/build/libVentusGVM/gvm-release-nonsavable-trace-t8"
    fi
    cmp "$build/libVentusGVM.so" "$lib/libVentusGVM-$mode.so"
    sha256sum "$build"/{libVdut.a,libverilated.a,ventus_rtlsim.o,Vdut__Dpi.h,Vdut.mk} \
        "$lib/libVentusGVM-$mode.so" >> "$out/inputs.sha256"
    vroot=$(sed -n 's/^VERILATOR_ROOT = //p' "$build/Vdut.mk")
    test -d "$vroot/include"
    python3 "$here/instrument.py" "$build" "$PWD"
    objs=()
    while read -r file; do
        sha256sum "$build/$file" >> "$out/inputs.sha256"
        obj="${file%.cpp}.o"
        g++ "${flags[@]}" -I"$build" -I"$vroot/include" -I"$vroot/include/vltstd" \
            -DVERILATOR=1 -DVM_COVERAGE=0 -DVM_SC=0 -DVM_TIMING=0 -DVM_TRACE=1 -DVM_TRACE_FST=1 \
            -DVM_TRACE_VCD=0 -DVM_TRACE_SAIF=0 -DVM_VPI=0 -faligned-new -fcf-protection=none \
            -Os -c -o "$obj" "$file" &
        objs+=("$obj")
    done < files.txt
    wait
    g++ "${flags[@]}" -Wall -Wextra -Werror -c "$here/monitor.cc" -o monitor.o
    g++ "${flags[@]}" -lc -shared -o "$out/lib/libVentusGVM-$mode.so" \
        -Wl,-Map=link.map -Wl,--wrap=c_GvmDutVRegWriteback -Wl,--wrap=c_GvmDutInsnDispatch \
        "$build/ventus_rtlsim.o" monitor.o "${objs[@]}" "$build/libVdut.a" "$build/libverilated.a" \
        -lspdlog -lfmt -pthread -lpthread -lz -latomic -llz4 -lgvmref -L"$lib" \
        -Wl,--enable-new-dtags -Wl,-rpath,'$ORIGIN' -Wl,-z,defs
    for obj in "${objs[@]}"; do
        if grep -Fq "libVdut.a($obj)" link.map; then exit 3; fi
    done
    grep -F '__wrap_c_GvmDutVRegWriteback' link.map
    grep -F '__wrap_c_GvmDutInsnDispatch' link.map
done
cd "$out"
sha256sum lib/*.so > libraries.sha256
