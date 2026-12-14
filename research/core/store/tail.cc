// Alter a single DPI observation only. The RTL itself is left unmodified.
// These wrappers are linked solely into the isolated experiment library.
#include "Vdut__Dpi.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>

static bool ended = false;
static int observed(const char *kind, int data) {
    const bool perturb = std::getenv("TAIL_PERTURB") != nullptr;
    const int result = data ^ int(perturb);
    std::fprintf(stderr, "TAIL_TARGET kind=%s after_end_callback=%d before=%#010x after=%#010x\n",
                 kind, ended, data, result);
    return result;
}

extern "C" decltype(c_GvmDutInsnDispatch) __real_c_GvmDutInsnDispatch;
extern "C" void __wrap_c_GvmDutInsnDispatch(int sm, int warp, int pc, int inst, int id, svBit extended) {
    if (inst == 0x400b) ended = true;
    __real_c_GvmDutInsnDispatch(sm, warp, pc, inst, id, extended);
}

extern "C" decltype(c_GvmDutXRegWriteback) __real_c_GvmDutXRegWriteback;
extern "C" void __wrap_c_GvmDutXRegWriteback(int sm, int data, svBit scalar, int reg, int warp, int pc,
                                            int inst, int id) {
    if (unsigned(pc) == 0x80000018u && inst == 0x70000e37 && reg == 28 && scalar && id == 7)
        data = observed("scalar", data);
    __real_c_GvmDutXRegWriteback(sm, data, scalar, reg, warp, pc, inst, id);
}

extern "C" decltype(c_GvmDutVRegWriteback) __real_c_GvmDutVRegWriteback;
extern "C" void __wrap_c_GvmDutVRegWriteback(int sm, int data, svBit vector, int reg, int warp, int pc,
                                            int inst, int id, svBit mask, int thread) {
    if (unsigned(pc) == 0x80000014u && inst == 0x0210b157 && reg == 2 && vector && id == 6 && mask && thread == 11)
        data = observed("vector", data);
    __real_c_GvmDutVRegWriteback(sm, data, vector, reg, warp, pc, inst, id, mask, thread);
}
