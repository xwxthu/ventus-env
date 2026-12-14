// Only perturb one observed lane, never a value used by the hardware model.
#include "Vdut__Dpi.h"
#include <cstdio>
#include <cstdlib>
extern "C" decltype(c_GvmDutVRegWriteback) __real_c_GvmDutVRegWriteback;
extern "C" void __wrap_c_GvmDutVRegWriteback(int sm, int data, svBit vector, int reg, int warp, int pc,
                                             int inst, int id, svBit mask, int thread) {
    if (sm == 0 && warp == 0 && id == 223 && vector && reg == 33 && mask && thread == 11
        && unsigned(pc) == 0x80000164u && inst == 0x7f4020ab) {
        const int after = data ^ (std::getenv("NN_LATE_FLIP") != nullptr);
        std::fprintf(stderr, "NN_LATE site=0/0/223 v=33 lane=11 before=%08x after=%08x\n",
                     unsigned(data), unsigned(after));
        data = after;
    }
    __real_c_GvmDutVRegWriteback(sm, data, vector, reg, warp, pc, inst, id, mask, thread);
}
