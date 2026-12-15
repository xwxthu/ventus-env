// Directed tests only. The RTL and Spike remain untouched. Change the single
// copy sent to GVM, after the real scalar register writeback has been sampled.
#include "Vdut__Dpi.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>

extern "C" decltype(c_GvmDutXRegWriteback) __real_c_GvmDutXRegWriteback;
extern "C" void __wrap_c_GvmDutXRegWriteback(int sm, int value, svBit scalar, int reg,
                                             int warp, int pc, int inst, int id) {
    if (scalar && unsigned(pc) == 0x80000028u) {
        const unsigned original_value = value;
        const int original_dest = reg;
        const char* mode = std::getenv("GVM_TEST_CHANGE");
        if (mode && std::strcmp(mode, "data") == 0) value ^= 0x80000000u;
        if (mode && std::strcmp(mode, "index") == 0) reg ^= 32;
        std::fprintf(stderr, "OBSERVE pc=%08x word=%08x id=%d dest=%d data=%08x sent_dest=%d sent_data=%08x\n",
                     unsigned(pc), unsigned(inst), id, original_dest, original_value, reg, unsigned(value));
    }
    __real_c_GvmDutXRegWriteback(sm, value, scalar, reg, warp, pc, inst, id);
}
