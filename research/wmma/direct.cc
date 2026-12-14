// Lower-level comparison path. Bypasses the instruction decoder and device.
#include "ventus_mma.h"
#include <fstream>
#include <cstdlib>

int main(int argc, char** argv) {
    if (argc != 2) return 1;
    std::ifstream in("input.bin", std::ios::binary);
    ventus_mma::RegisterFile regs{};
    for (unsigned r = 4; r < 10; ++r)
        if (!in.read(reinterpret_cast<char*>(regs[r].data()), 128)) return 2;
    auto opt = ventus_mma::decode_mma_options(std::strtoul(argv[1], nullptr, 16));
    ventus_mma::check_full_warp_state({32, 0, 0xffffffffu, 32});
    ventus_mma::execute_mma_register_file(regs, 8, 4, 6, opt);
    std::ofstream out("direct.bin", std::ios::binary);
    for (unsigned r = 8; r < 10; ++r)
        out.write(reinterpret_cast<const char*>(regs[r].data()), 128);
    return out ? 0 : 3;
}
