// Read actual logical register indices from the installed Spike reference.
#include "setup.hpp"
#include <cassert>
#include <cstdio>

int main() {
    start_reference();
    unsigned seen = 0;
    const unsigned expected[] = { 1, 33, 65, 1 };
    for (int n = 0; n < 24 && seen < 4; ++n) {
        gvmref_step_return_info_t reply {};
        gvmref_step(0, 0, &reply);
        if (!reply.insn_executed)
            continue;
        const auto& r = reply.insn_result;
        std::printf(
            "pc=%#llx inst=%#010x type=%d rd=%u mask=%#010x\n", (unsigned long long)reply.pc, reply.insn,
            int(r.insn_type), r.vreg_result.reg_idx, r.vreg_result.mask
        );
        std::fflush(stdout);
        if (reply.insn == 0x020000d7) {
            assert(r.insn_type == VREG);
            assert(r.vreg_result.reg_idx == expected[seen]);
            ++seen;
        }
    }
    assert(seen == 4);
    assert(!gvmref_vt_dev_close());
}
