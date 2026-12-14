#!/usr/bin/env bash
# Prepare an isolated GVM observer. Use with the matching d264ace Spike install.
set -euo pipefail
cd -P "$(dirname "$0")/../.."
out=$(realpath -m "${1:?output directory}")
ref=$(realpath "${2:?reference install}")
mkdir "$out"
exec >"$out/build.log" 2>&1
set -x
git -C gpgpu rev-parse 11692e6 > "$out/core.rev"
git -C spike rev-parse d264ace > "$out/ref.rev"
git -C gpgpu archive 11692e6 sim-verilator | tar -xf - -C "$out"
git -C spike archive d264ace gvmref/gvmref_interface.h | tar -xf - -C "$out"
src=$out/sim-verilator
g++ -std=c++20 -O1 -UNDEBUG -DSPDLOG_COMPILED_LIB -DENABLE_GVM=1 \
    -I"$out/gvmref" -I"$src" -Iresearch/ref-index research/gvm-harness/events.cpp \
    "$src"/{gvm,gvm_dpic,gvm_care_insns,gvm_global_var,gvm_coverage}.cpp \
    -o "$out/observe" -L"$ref/lib" -Wl,-rpath,"$ref/lib" -lgvmref -lfmt -lspdlog -pthread
ldd "$out/observe"
sha256sum "$ref/lib/libgvmref.so" "$out/observe" > "$out/observer.sha256"
