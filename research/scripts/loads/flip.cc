// Test-only DPI wrapper. PC selects a single observed load, not an RTL signal.
#include "Vdut__Dpi.h"
#include <cstdio>
#include <cstdlib>

extern "C" decltype(c_GvmDutXRegWriteback) __real_c_GvmDutXRegWriteback;
extern "C" void __wrap_c_GvmDutXRegWriteback(int sm, int data, svBit scalar, int reg, int warp, int pc,
                                              int inst, int id) {
    if (scalar && reg == 5 && (inst & 0x7f) == 3) {
        const auto before = static_cast<unsigned>(data);
        const auto match = static_cast<unsigned>(pc) == std::strtoul(std::getenv("LOAD_TARGET_PC"), nullptr, 0);
        if (match) data ^= 0x80000000u;
        std::fprintf(stderr, "LOAD_OBSERVATION pc=%08x word=%08x id=%d before=%08x after=%08x\n",
                     unsigned(pc), unsigned(inst), id, before, unsigned(data));
    }
    __real_c_GvmDutXRegWriteback(sm, data, scalar, reg, warp, pc, inst, id);
}
