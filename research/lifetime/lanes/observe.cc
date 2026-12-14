// Record data at existing read-only DPI boundaries; pass every argument unchanged.
#include "Vdut__Dpi.h"
#include <cstdio>
extern "C" decltype(c_GvmDutCta2Warp) __real_c_GvmDutCta2Warp;
extern "C" decltype(c_GvmDutWarpVRegInit) __real_c_GvmDutWarpVRegInit;
extern "C" decltype(c_GvmDutInsnDispatch) __real_c_GvmDutInsnDispatch;
extern "C" decltype(c_GvmDutVRegWriteback) __real_c_GvmDutVRegWriteback;
extern "C" void __wrap_c_GvmDutCta2Warp(int wg, int sw, int sm, int hw, int xb, int vb, int slot, int lds, int n) {
    std::fprintf(stderr, "V33 ALLOC %d %d %d %d %d %d\n", sm, hw, wg, sw, vb, n);
    __real_c_GvmDutCta2Warp(wg, sw, sm, hw, xb, vb, slot, lds, n);
}
extern "C" void __wrap_c_GvmDutWarpVRegInit(int sm, int hw, int value, int reg, int lane) {
    if (reg == 33)
        std::fprintf(stderr, "V33 INIT %d %d %d %08x\n", sm, hw, lane, unsigned(value));
    __real_c_GvmDutWarpVRegInit(sm, hw, value, reg, lane);
}
extern "C" void __wrap_c_GvmDutInsnDispatch(int sm, int hw, int pc, int inst, int id, svBit extended) {
    if (unsigned(pc) == 0x80000164u)
        std::fprintf(stderr, "V33 ISSUE %d %d %d %08x %08x\n", sm, hw, id, unsigned(pc), unsigned(inst));
    __real_c_GvmDutInsnDispatch(sm, hw, pc, inst, id, extended);
}
extern "C" void __wrap_c_GvmDutVRegWriteback(int sm, int value, svBit active, int reg, int hw, int pc, int inst, int id, svBit mask, int lane) {
    if (active && mask && reg == 33)
        std::fprintf(stderr, "V33 WB %d %d %d %08x %08x %d %08x\n", sm, hw, id, unsigned(pc), unsigned(inst), lane, unsigned(value));
    __real_c_GvmDutVRegWriteback(sm, value, active, reg, hw, pc, inst, id, mask, lane);
}
