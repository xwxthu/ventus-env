// Exercise the real GVM C++ core, DPI adapters and installed Spike reference.
// Only the DUT stimulus and the num_block parameter are scripted here.
#include "gvm.hpp"
#include "gvm_dpic.hpp"
#include "setup.hpp"
#include "ventus_rtlsim.h"
#include <spdlog/sinks/stdout_sinks.h>
#include <string_view>

extern "C" int ventus_rtlsim_get_parameter(const char*, uint32_t* out) {
    *out = 1;
    return 0;
}

int main(int argc, char** argv) {
    assert(argc == 2);
    const bool inject = std::string_view(argv[1]) == "inject";
    start_reference();
    gvm_t core;
    core.logger = std::make_shared<spdlog::logger>("meter", std::make_shared<spdlog::sinks::stdout_sink_mt>());
    core.logger->set_level(spdlog::level::err);
    g_sgprUsage = 32;
    g_vgprUsage = 128;
    c_GvmDutCta2Warp(0, 0, 0, 0, 0, 64, 0, 0, 32);
    for (int i = 0; i < 32; ++i)
        c_GvmDutWarpXRegInit(0, 0, 0, i);
    for (int i = 0; i < 128; ++i)
        for (int lane = 0; lane < 32; ++lane)
            c_GvmDutWarpVRegInit(0, 0, 0, i, lane);
    core.getDut();
    assert(core.gvmStep() == 0);

    auto scalar = [](int id, unsigned pc, int insn, int rd, int value) {
        c_GvmDutInsnDispatch(0, 0, pc, insn, id, false);
        c_GvmDutXRegWriteback(0, value, true, rd, 0, pc, insn, id);
    };
    auto vector = [](int id, unsigned pc, int rd, bool extended) {
        const int add = 0x020000d7;
        c_GvmDutInsnDispatch(0, 0, pc, add, id, extended);
        for (int lane = 0; lane < 32; ++lane)
            c_GvmDutVRegWriteback(0, 0, true, rd, 0, pc, add, id, true, lane);
    };
    scalar(0, 0x80000000, 0x02000e93, 29, 32);
    scalar(1, 0x80000004, 0x0d0efed7, 29, 32);
    vector(2, 0x80000008, 1, false);
    vector(3, 0x80000010, inject ? 1 : 33, true);
    vector(4, 0x80000018, 65, true);
    vector(5, 0x8000001c, 1, false);
    scalar(6, 0x80000020, 0x00100093, 1, 1);
    core.getDut();
    assert(core.gvmStep() == 0);
    core.finishCoverage("finish");
    assert(!gvmref_vt_dev_close());
}
