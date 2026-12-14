// Read the actual allocation and the exact word relayed to the REF.
// No write to architectural state or comparison fields.
#include "Vdut__Dpi.h"
#include <cstdio>
extern "C" decltype(c_GvmDutCta2Warp) __real_c_GvmDutCta2Warp;
extern "C" void __wrap_c_GvmDutCta2Warp(int group, int sw, int sm, int hw, int xbase, int vbase,
                                         int slot, int lds, int width) {
    std::fprintf(stderr, "NN_ALLOC sm=%d hw=%d wg=%d sw=%d base=%d\n", sm, hw, group, sw, vbase);
    __real_c_GvmDutCta2Warp(group, sw, sm, hw, xbase, vbase, slot, lds, width);
}
extern "C" decltype(c_GvmDutWarpVRegInit) __real_c_GvmDutWarpVRegInit;
extern "C" void __wrap_c_GvmDutWarpVRegInit(int sm, int hw, int value, int reg, int thread) {
    if (reg == 33 && thread == 0)
        std::fprintf(stderr, "NN_INIT sm=%d hw=%d v=33 lane=0 data=%08x\n", sm, hw, unsigned(value));
    __real_c_GvmDutWarpVRegInit(sm, hw, value, reg, thread);
}
