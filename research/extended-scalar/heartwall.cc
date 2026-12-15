// Use the R12 passive trace to preassign modes by software workgroup. The DPI
// callback sees only physical identities, so match the full physical tuple.
#include "Vdut__Dpi.h"
#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>
#include <sched.h>

namespace {
struct Target { int sm, warp, id, mode; };
constexpr Target events[] = {
#include "events.inc"
};
}

extern "C" decltype(c_GvmDutXRegWriteback) __real_c_GvmDutXRegWriteback;
extern "C" void __wrap_c_GvmDutXRegWriteback(int sm, int value, svBit scalar, int reg,
                                             int warp, int pc, int inst, int id) {
    if (scalar && unsigned(pc) == 0x800004e0u && unsigned(inst) == 0xf4412003u) {
        static FILE* trace = std::fopen(std::getenv("HEARTWALL_TRACE"), "wx");
        if (!trace) std::abort();
        int mode = -1;
        for (const auto& e : events) {
            if (e.sm == sm && e.warp == warp && e.id == id) mode = e.mode;
        }
        if (mode < 0) std::abort();
        const unsigned data = value;
        const int rd = reg;
        if (mode == 1) value ^= 0x80000000u;
        if (mode == 2) reg ^= 32;
        std::fprintf(trace, "%d %d %d %d %d %08x %d %08x %d\n",
                     sm, warp, id, mode, rd, data, reg, unsigned(value), sched_getcpu());
        std::fflush(trace);
    }
    __real_c_GvmDutXRegWriteback(sm, value, scalar, reg, warp, pc, inst, id);
}
