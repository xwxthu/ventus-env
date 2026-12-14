// Feed real processor_t::decode_insn via mmu_t::load_insn. No instruction
// executes here. This isolates dispatch, including move-to-front ordering.
#include "processor.h"
#include "mmu.h"
#include "simif.h"
#include <array>
#include <cstring>
#include <dlfcn.h>
#include <fstream>
#include <iostream>
#include <stdexcept>

class Page final : public simif_t {
public:
    alignas(4096) char bytes[4096]{};
    char* addr_to_mem(reg_t addr) override {
        return addr >= 0x80000000 && addr < 0x80001000 ? bytes + (addr - 0x80000000) : nullptr;
    }
    bool mmio_load(reg_t, size_t, uint8_t*) override { return false; }
    bool mmio_store(reg_t, size_t, const uint8_t*) override { return false; }
    void proc_reset(unsigned) override {}
    const char* get_symbol(uint64_t) override { return nullptr; }
    bool get_reach_end() override { return false; }
    void modify_reach_end() override {}
    void append_reach_end() override {}
};

#define DECLARE_MMA(X) extern reg_t rv32i_mma_##X(processor_t*, insn_t, reg_t)
DECLARE_MMA(m8n8k16);
DECLARE_MMA(m16n8k16);
DECLARE_MMA(m8n16k16);
DECLARE_MMA(m16n16k16);
DECLARE_MMA(m8n8k8);
DECLARE_MMA(m16n8k8);
DECLARE_MMA(m8n16k8);
DECLARE_MMA(m16n16k8);

int main() {
    Page mem;
    isa_parser_t isa("rv32gcv_zfh", "MSU");
    processor_t proc(&isa, "vlen:1024,elen:32", &mem, 0, false, stderr, std::cerr);
    auto decode = [&](uint32_t word) {
        std::memcpy(mem.bytes, &word, 4);
        return proc.get_mmu()->load_insn(0x80000000).func;
    };
    unsigned compressed = 0;
    std::ofstream dump("compressed.tsv");
    for (uint32_t x = 0; x < 65536; ++x) {
        if (insn_length(x) != 2) continue;
        Dl_info info{};
        if (!dladdr(reinterpret_cast<void*>(decode(x)), &info) || !info.dli_sname)
            throw std::runtime_error("missing decoded instruction symbol");
        dump << x << '\t' << info.dli_sname << '\n';
        ++compressed;
    }
    std::cout << "compressed_decode_count=" << compressed << '\n';
    const insn_func_t handlers[] = {
        rv32i_mma_m8n8k16, rv32i_mma_m16n8k16, rv32i_mma_m8n16k16, rv32i_mma_m16n16k16,
        rv32i_mma_m8n8k8, rv32i_mma_m16n8k8, rv32i_mma_m8n16k8, rv32i_mma_m16n16k8
    };
    uint32_t total = 0, misrouted = 0;
    // Check the 64 legal LLVM encodings for all 5-bit register tuples.
    // Whether operands overlap or are well initialized is irrelevant to dispatch.
    for (uint32_t shape = 0; shape < 8; ++shape) {
        for (uint32_t type : {0x10001000u, 0x10000000u, 0x20001000u, 0x00001000u}) {
            if ((shape >= 4) != (type == 0x00001000u)) continue;
            for (uint32_t layout = 0; layout < 4; ++layout) {
                for (uint32_t regs = 0; regs < (1u << 15); ++regs) {
                    uint32_t bits = (shape << 25) | type | (layout << 13) |
                                    ((regs >> 5) << 15) | ((regs & 31) << 7) | 0x0a;
                    if (decode(bits) != handlers[shape]) ++misrouted;
                    ++total;
                }
            }
        }
    }
    std::cout << "mma_decode_count=" << total << "\nmisrouted=" << misrouted << '\n';
    return total == 2097152 ? 0 : 1;
}
