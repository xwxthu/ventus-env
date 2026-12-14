#!/usr/bin/env bash
# Recompile the C++ units that include gvm_coverage.hpp or gvm_structs.hpp.
# The generated RTL, DPI interfaces, model parameters and REF ABI must match R5.
set -euo pipefail
cd "$(dirname "$0")/../.."
repo=$PWD
original=$(realpath "${1:?Usage: relink.sh /path/to/core-R5 /path/to/ref-R5/install /new/output}")
ref=$(realpath "${2:?missing Spike installation}")
out=$(realpath -m "${3:?missing new output directory}")
mkdir "$out"
trap 'rc=$?; echo "$rc" > "$out/exit-code"; date -Is > "$out/finished"' EXIT
exec >"$out/build.log" 2>&1
set -x
date -Is > "$out/started"
mkdir -p "$out/overlay/lib"
git -C gpgpu rev-parse HEAD > "$out/source.rev"
git -C gpgpu diff HEAD -- sim-verilator sim-verilator-nocache > "$out/control.patch"
git -C spike rev-parse HEAD > "$out/spike.rev"
g++ --version
for stem in sim-verilator-nocache sim-verilator; do
    src="$repo/gpgpu/$stem"
    model="$original/gpgpu/$stem/build"
    variant=nocache
    extra=()
    units=(ventus_rtlsim ventus_rtlsim_impl gvm gvm_coverage gvm_care_insns)
    if [[ "$stem" = sim-verilator ]]; then
        variant=withcache
        units+=(persistent_state)
        extra=(-DVENTUS_RTL_MODEL_THREADS=8 -I"$model/generated/gvm" -I"$src" -I"$repo/spike/gvmref")
    fi
    directory="$out/gpgpu/$stem/build/libVentusGVM"
    files=("$model"/libVentusGVM/*release*/Vdut.mk)
    [[ ${#files[@]} -eq 1 ]]
    obj=$(dirname "${files[0]}")
    ver=$(sed -n 's/^VERILATOR_ROOT *= *//p' "$obj/Vdut.mk")
    test -d "$ver/include"
    dir="$directory/$(basename "$obj")"
    mkdir -p "$dir"
    cd "$dir"
    ln -s "$obj"/Vdut*.h "$obj"/Vdut.mk "$obj/libverilated.a" .
    sha256sum "$obj"/{libVdut.a,libverilated.a,Vdut.mk} "$ref/lib/libgvmref.so" > input.sha256
    cmp <(grep -lE 'gvm_(coverage|structs)\.hpp' "$obj"/*.d | xargs -n1 basename -s .d | sort) \
        <(printf '%s\n' "${units[@]}" | sort)
    flags=(-O2 -fvisibility=hidden -fPIC -std=c++20 -DSPDLOG_ACTIVE_LEVEL=SPDLOG_LEVEL_TRACE -DENABLE_GVM=1)
    pids=()
    for unit in "${units[@]}"; do
        file="$src/$unit.cpp"
        if [[ $unit = gvm_coverage ]]; then file="$repo/gpgpu/sim-verilator/$unit.cpp"; fi
        g++ -I"$obj" -I"$ver/include" -I"$ver/include/vltstd" -DVERILATOR=1 -DVM_COVERAGE=0 -DVM_SC=0 \
            -DVM_TIMING=0 -DVM_TRACE=1 -DVM_TRACE_FST=1 -DVM_TRACE_VCD=0 -DVM_TRACE_SAIF=0 -DVM_VPI=0 \
            -faligned-new -fcf-protection=none "${flags[@]}" "${extra[@]}" -Os -MMD -c -o "$unit.o" "$file" &
        pids+=("$!")
    done
    for pid in "${pids[@]}"; do wait "$pid"; done
    cp "$obj/libVdut.a" .
    ar rD libVdut.a "${units[@]/%/.o}"
    name="$out/overlay/lib/libVentusGVM-$variant.so"
    g++ "${flags[@]}" -lc -shared -o "$name" ventus_rtlsim.o libVdut.a libverilated.a \
        -lspdlog -lfmt -pthread -lpthread -lz -latomic -llz4 \
        -lgvmref -L"$ref/lib" -Wl,--enable-new-dtags -Wl,-rpath,'$ORIGIN'
    sha256sum ./*.o libVdut.a "$name" > outputs.sha256
done
cd "$out/overlay/lib"
ln -s libVentusGVM-withcache.so libVentusGVM.so
sha256sum ./*.so > "$out/libraries.sha256"
