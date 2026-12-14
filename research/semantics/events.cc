// GNU ld interposition on the R7b model, without changes to generated RTL.
// All lines use decimal 32-bit words. Each callback writes exactly one line.
#include "Vdut__Dpi.h"
#include "gvmref_interface.h"
#include <cstdio>
#include <cstdlib>

extern "C" decltype(c_GvmDutCta2Warp) __real_c_GvmDutCta2Warp;
extern "C" void __wrap_c_GvmDutCta2Warp(int wg, int w, int sm, int hw, int x,
                                        int v, int slot, int lds, int nt) {
  std::fprintf(stderr, "EV CTA %d %d %d %d %d %d\n", wg, w, sm, hw, slot, nt);
  __real_c_GvmDutCta2Warp(wg, w, sm, hw, x, v, slot, lds, nt);
}
extern "C" decltype(c_GvmDutInsnDispatch) __real_c_GvmDutInsnDispatch;
extern "C" void __wrap_c_GvmDutInsnDispatch(int sm, int hw, int pc, int op,
                                            int id, svBit ext) {
  std::fprintf(stderr, "EV D %d %d %u %u %d\n", sm, hw, unsigned(pc),
               unsigned(op), id);
  __real_c_GvmDutInsnDispatch(sm, hw, pc, op, id, ext);
}
extern "C" decltype(c_GvmDutBarrierDone) __real_c_GvmDutBarrierDone;
extern "C" void __wrap_c_GvmDutBarrierDone(int sm, int slot, int pc, int op,
                                           int id) {
  std::fprintf(stderr, "EV B %d %d %u %u %d\n", sm, slot, unsigned(pc),
               unsigned(op), id);
  __real_c_GvmDutBarrierDone(sm, slot, pc, op, id);
}
extern "C" decltype(c_GvmDutVRegWriteback) __real_c_GvmDutVRegWriteback;
extern "C" void __wrap_c_GvmDutVRegWriteback(int sm, int data, svBit wb,
                                             int reg, int hw, int pc, int op,
                                             int id, svBit mask, int lane) {
  if (wb) {
    const auto before = mask;
    // Single-bit observation perturbation only. No write back into the DUT.
    if (reg == 4 && lane == 31 && std::getenv("SEM_DROP"))
      mask = 0;
    if (reg == 3 && unsigned(pc) == 0x80000030 && lane == 0 &&
        std::getenv("SEM_SUPPRESS"))
      mask = 0;
    if (reg == 3 && unsigned(pc) == 0x80000028 && lane == 0 &&
        std::getenv("SEM_LEAK"))
      mask = 1;
    std::fprintf(stderr, "EV V %d %d %u %d %d %d %d %d %u\n", sm, hw,
                 unsigned(pc), id, reg, lane, before, mask, unsigned(data));
  }
  __real_c_GvmDutVRegWriteback(sm, data, wb, reg, hw, pc, op, id, mask, lane);
}
extern "C" decltype(c_GvmDutXRegWriteback) __real_c_GvmDutXRegWriteback;
extern "C" void __wrap_c_GvmDutXRegWriteback(int sm, int data, svBit wb,
                                             int reg, int hw, int pc, int op,
                                             int id) {
  if (wb)
    std::fprintf(stderr, "EV X %d %d %u %d %d %u\n", sm, hw, unsigned(pc), id,
                 reg, unsigned(data));
  __real_c_GvmDutXRegWriteback(sm, data, wb, reg, hw, pc, op, id);
}
extern "C" decltype(gvmref_step) __real_gvmref_step;
extern "C" void __wrap_gvmref_step(uint32_t wg, uint32_t w,
                                   gvmref_step_return_info_t *ret) {
  __real_gvmref_step(wg, w, ret);
  if (ret->insn_executed)
    std::fprintf(stderr, "EV R %u %u %u %u %u\n", wg, w, uint32_t(ret->pc),
                 ret->insn, gvmref_get_next_pc(wg, w));
}
