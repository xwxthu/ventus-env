// Feed real Spike the same four-generation program as the RTL. Exercise one
// competing stepping policy, stopping at its first premature release.
#include "gvmref_interface.h"
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

static constexpr uint32_t barrier = 0x80000064;
static unsigned W;
static std::array<unsigned, 8> rounds{};
static std::array<bool, 8> reached{};

static gvmref_step_return_info_t step(unsigned w) {
  for (int i = 0; i < 8; ++i) {
    gvmref_step_return_info_t r{};
    gvmref_step(0, w, &r);
    if (r.insn_executed)
      return r;
  }
  std::abort();
}

static void prepare(unsigned w) {
  unsigned n = 0;
  while (gvmref_get_next_pc(0, w) != barrier) {
    assert(++n < 96);
    auto r = step(w);
    assert(r.insn != 0x400400b && r.insn != 0x400b);
  }
}

static bool attempt(unsigned w) {
  prepare(w);
  reached[w] = true;
  unsigned count = 0;
  for (unsigned i = 0; i < W; ++i)
    count += reached[i];
  const unsigned r = rounds[w];
  auto ret = step(w);
  assert(ret.insn == 0x400400b);
  const unsigned next = gvmref_get_next_pc(0, w);
  assert(next == barrier || next == barrier + 4);
  std::printf("TRY %u %u %u %u %u\n", w, r, count, unsigned(ret.pc), next);
  std::fflush(stdout);
  if (next == barrier)
    return false;
  auto load = step(w);
  assert(unsigned(load.pc) == barrier + 4 &&
         load.insn_result.insn_type == XREG &&
         load.insn_result.xreg_result.reg_idx == 31);
  std::printf("READ %u %u %u\n", w, r, load.insn_result.xreg_result.rd);
  ++rounds[w];
  return true;
}

int main(int argc, char **argv) {
  assert(argc == 4);
  const bool guard = std::strcmp(argv[3], "guard") == 0;
  W = std::strlen(argv[1]);
  assert(W == 2 || W == 4 || W == 8);
  uint64_t grid[] = {1, 1, 1};
  gvmref_meta_data meta(0, grid, 32, W, 0x90001000, 1024, 0, 32, 32, 0);
  meta.kernel_name = "probe";
  for (int i = 0; i < 3; ++i) {
    meta.num_thread_local[i] = meta.num_thread_global[i] = i ? 1 : W * 32;
    meta.threadIdxOffset[i] = 0;
  }
  uint32_t descriptor[2] = {0x80000010, 0x90000000};
  assert(!gvmref_vt_dev_open());
  assert(!gvmref_vt_buf_alloc_fixed(8192, 0x90000000, 1, 0, 0));
  assert(
      !gvmref_vt_copy_to_dev(0x90001000, descriptor, sizeof(descriptor), 0, 0));
  assert(!gvmref_vt_upload_kernel_file("kernel.riscv", 0));
  assert(!gvmref_vt_start(&meta, 0));
  std::vector<unsigned> order;
  for (unsigned i = 0; i < W; ++i)
    order.push_back(argv[1][i] - '0');
  const unsigned retries = std::strtoul(argv[2], nullptr, 10);
  assert(retries < W);
  for (unsigned round = 0; round < 4; ++round) {
    if (round == 1 && retries < W - 1)
      std::rotate(order.begin(), order.end() - 1, order.end());
    reached.fill(false);
    for (unsigned i = 0; i < W; ++i) {
      assert(rounds[order[i]] == round);
      assert(attempt(order[i]) == (i + 1 == W));
    }
    for (unsigned i = 0; i < W - 1; ++i) {
      if (!round && i == retries) {
        // Offer the last arrival another turn before everyone retried.
        const unsigned fast = order.back();
        prepare(fast);
        const auto minimum =
            *std::min_element(rounds.begin(), rounds.begin() + W);
        std::printf("OFFER %u %u %u %u\n", fast, rounds[fast], minimum, i);
        if (guard && rounds[fast] > minimum) {
          std::printf("HOLD %u %u\n", fast, rounds[fast]);
        } else {
          reached.fill(false);
          attempt(fast);
          return gvmref_vt_dev_close();
        }
      }
      assert(attempt(order[i]));
    }
  }
  return gvmref_vt_dev_close();
}
