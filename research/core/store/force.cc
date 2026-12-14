// Test-only GNU ld wrappers. The GVM sampler, C++ comparator, and Spike are unmodified.
#include "Vdut.h"
#include "Vdut__Dpi.h"
#include "Vdut__Syms.h"
#include "signals.inc"
#include <cstdio>
#include <cstdlib>
#include <cstring>

static bool injected = false;

template <typename SM> static void maybe_force(SM &sm) {
    // Require the precise PC, original instruction, source, and control.
    if (sm.PC != 0x8000001cu || sm.INST != 0x08652023u || sm.SRC3 != 0x12345678u || sm.SRC2 != 128u ||
        sm.WIDTH != 3u)
        return;
    const char *kind = std::getenv("STORE_TEST_FAULT");
    if (!kind)
        return;
    if (!std::strcmp(kind, "data"))
        sm.SRC3 ^= 1;
    else if (!std::strcmp(kind, "address"))
        sm.SRC2 ^= 4;
    else if (!std::strcmp(kind, "mask"))
        sm.WIDTH ^= 2;
    else
        std::abort();
    injected = true;
    std::fprintf(
        stderr,
        "STORE_FORCE kind=%s id=%u pc=%#010x inst=%#010x base=%#010x offset=%u data=%#010x width=%u\n", kind,
        sm.DISPATCH, sm.PC, sm.INST, sm.SRC1, sm.SRC2, sm.SRC3, sm.WIDTH);
}

// Changes occur between eval calls, after the LSU input has been captured.
extern "C" void __real__ZN4Vdut9eval_stepEv(Vdut *);
extern "C" void __wrap__ZN4Vdut9eval_stepEv(Vdut *dut) {
    __real__ZN4Vdut9eval_stepEv(dut);
    if (!injected && dut->clock) {
        auto *syms = dut->rootp->vlSymsp;
#include "instances.inc"
    }
}

// Capture the same accepted requests the real callback sees. No argument changes.
extern "C" decltype(c_GvmDutScalarStore) __real_c_GvmDutScalarStore;
extern "C" void __wrap_c_GvmDutScalarStore(int sm, int warp, int pc, int inst, int id, int address, int mask,
                                           int data, svBit write, svBit only_lane0, svBit shared) {
    std::fprintf(stderr,
                 "STORE_REQUEST sm=%u warp=%u id=%u pc=%#010x inst=%#010x address=%#010x mask=%#x "
                 "data=%#010x write=%u only_lane0=%u shared=%u\n",
                 sm, warp, id, pc, inst, address, mask, data, write, only_lane0, shared);
    __real_c_GvmDutScalarStore(sm, warp, pc, inst, id, address, mask, data, write, only_lane0, shared);
}
