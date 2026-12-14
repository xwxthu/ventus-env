// Drive independent invocations of the real Spike reference in a specified
// order.
#include "gvmref_interface.h"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>

static gvmref_step_return_info_t step(unsigned w) {
  for (int i = 0; i < 16; ++i) {
    gvmref_step_return_info_t reply{};
    gvmref_step(0, w, &reply);
    if (reply.insn_executed)
      return reply;
  }
  std::abort();
}

int main(int argc, char **argv) {
  assert(argc == 2 && std::strlen(argv[1]) == 6);
  uint64_t grid[] = {1, 1, 1};
  gvmref_meta_data meta(0, grid, 32, 3, 0x90001000, 0, 0, 32, 32, 0);
  meta.kernel_name = "orders";
  for (int j = 0; j < 3; ++j) {
    meta.num_thread_global[j] = meta.num_thread_local[j] = j ? 1 : 96;
    meta.threadIdxOffset[j] = 0;
  }
  assert(!gvmref_vt_dev_open());
  uint32_t initial = 0xfffffff0;
  assert(!gvmref_vt_buf_alloc_fixed(8192, 0x90000000, 1, 0, 0));
  assert(!gvmref_vt_copy_to_dev(0x90000000, &initial, 4, 0, 0));
  assert(!gvmref_vt_upload_kernel_file("orders.riscv", 0));
  assert(!gvmref_vt_start(&meta, 0));
  int round[3] = {};
  for (int w = 0; w < 3; ++w) {
    for (int i = 0; i < 4; ++i) {
      auto r = step(w);
      assert(uint32_t(r.pc) == 0x80000000u + 4 * i);
    }
  }
  for (int j = 0; j < 6; ++j) {
    int w = argv[1][j] - '0';
    assert(0 <= w && w < 3);
    if (round[w] == 1)
      assert(uint32_t(step(w).pc) == 0x80000014u);
    gvmref_xreg_t regs{};
    gvmref_get_xreg(&regs, 0, w);
    auto reply = step(w);
    assert(reply.insn == 0x006523af &&
           uint32_t(reply.pc) == 0x80000010u + 8 * round[w]);
    auto &r = reply.insn_result;
    assert(r.insn_type == XREG && r.xreg_result.reg_idx == 7);
    uint32_t addr = 0, size = 0, data = 0;
    const int n = gvmref_get_last_store(0, w, &addr, &size, &data);
    std::printf("AMO %d %d %u %u %d %u %u %u\n", w, round[w]++,
                uint32_t(regs.xpr[6]), r.xreg_result.rd, n, addr, size, data);
    std::fflush(stdout);
  }
  for (int w = 0; w < 3; ++w) {
    assert(round[w] == 2);
    auto reply = step(w);
    assert(uint32_t(reply.pc) == 0x8000001cu &&
           reply.insn_result.insn_type == XREG &&
           reply.insn_result.xreg_result.reg_idx == 29);
    std::printf("LW %d %u\n", w, reply.insn_result.xreg_result.rd);
  }
  assert(!gvmref_vt_dev_close());
}
