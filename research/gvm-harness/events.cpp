// Drive a single-warp DPI stream with register values computed by an RTL submodule.
// Operand setup and dispatch are scripted. The reference executes the same ELF.
#include "gvm.hpp"
#include "gvm_dpic.hpp"
#include "setup.hpp"
#include "ventus_rtlsim.h"
#include <spdlog/sinks/stdout_sinks.h>
#include <iostream>

extern "C" int ventus_rtlsim_get_parameter(const char*, uint32_t* out) {
    *out = 1;
    return 0;
}

int main() {
    start_reference();
    gvm_t core;
    core.logger = std::make_shared<spdlog::logger>("stream", std::make_shared<spdlog::sinks::stdout_sink_mt>());
    core.logger->set_level(spdlog::level::debug);
    core.logger->set_pattern("%v");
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
    uint32_t insn, value, id = 0;
    while (std::cin >> std::hex >> insn >> value) {
        const uint32_t pc = 0x80000000 + 4 * id;
        const uint32_t rd = (insn >> 7) & 31;
        c_GvmDutInsnDispatch(0, 0, pc, insn, id, false);
        c_GvmDutXRegWriteback(0, value, true, rd, 0, pc, insn, id);
        core.getDut();
        assert(core.gvmStep() == 0);
        ++id;
    }
    assert(id > 0 && std::cin.eof());
    core.finishCoverage("finish");
    assert(!gvmref_vt_dev_close());
}
