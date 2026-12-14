// Per-invocation checker for the one-MMA kernels in wide.S. The caller binds
// an instance to a dynamic instruction. No counts are shared across windows.
#pragma once
#include <array>
#include <bitset>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>

namespace mma_probe {
using Word = uint32_t;

struct Plan {
    Word instruction, base, slots, packed;
    std::array<Word, 256> words{};
    Plan() {
        std::ifstream in("plan.txt");
        if (!(in >> std::hex >> instruction >> base >> slots >> packed)
                || !slots || slots > words.size() || slots % 32 || packed > 1)
            std::abort();
        for (unsigned i = 0; i < slots; ++i)
            if (!(in >> words[i])) std::abort();
        in >> std::ws;
        if (!in.eof()) std::abort();
    }
};

struct Event { Word reg, lane, mask, value; };

// NaNs differ from infinities. In a packed pair, ignoring the NaN payload in
// one half must not relax the comparison of the other half.
inline bool equivalent(Word a, Word b, bool packed) {
    if (a == b) return true;
    if (!packed)
        return (a & 0x7fffffffu) > 0x7f800000u && (b & 0x7fffffffu) > 0x7f800000u;
    for (int shift : {0, 16}) {
        auto x = (a >> shift) & 0xffffu, y = (b >> shift) & 0xffffu;
        if (x != y && !((x & 0x7fffu) > 0x7c00u && (y & 0x7fffu) > 0x7c00u))
            return false;
    }
    return true;
}

struct Checker {
    const Plan& plan;
    std::bitset<256> seen{};
    unsigned count = 0;
    const char* first = "ok";
    unsigned at = 0; // 1-based arrival, 0 means no discrepancy
    explicit Checker(const Plan& p) : plan(p) {}

    void signal(const char* reason, unsigned event) {
        if (!at) { first = reason; at = event; }
    }

    template<bool bitmap = true>
    void offer(Event e) {
        ++count;
        if (e.lane >= 32 || e.reg < plan.base || e.reg - plan.base >= plan.slots / 32)
            return signal("position", count);
        unsigned slot = (e.reg - plan.base) * 32 + e.lane;
        if constexpr (bitmap) {
            if (seen[slot]) return signal("duplicate", count);
            seen.set(slot);
        }
        if (e.mask != 1) return signal("mask", count);
        if (!equivalent(e.value, plan.words[slot], plan.packed)) signal("value", count);
    }

    template<bool bitmap = true>
    void finish() {
        // The ablation keeps the same metadata, value and total-count checks.
        if (count != plan.slots || (bitmap && seen.count() != plan.slots))
            signal("count", count + 1);
    }
};

struct Log {
    Plan plan;
    Checker check{plan};
    FILE* file = std::fopen("events.txt", "wx");
    // Existence of exactly one log is a precondition for this single-op run.
    explicit Log(Word inst) {
        if (!file || inst != plan.instruction) std::abort();
        std::fprintf(file, "begin %08x\n", inst);
    }
    void write(Word reg, Word lane, Word word) {
        // The current Spike loop has no per-write mask. Execution is guarded
        // by check_full_warp_state(), so every observed write is enabled.
        check.offer({reg, lane, 1, word});
        std::fprintf(file, "write %u %u %08x\n", reg, lane, word);
    }
    ~Log() {
        check.finish();
        std::fprintf(file, "end %u %zu %s %u\n", check.count, check.seen.count(),
                     check.first, check.at);
        if (std::fclose(file)) std::abort();
    }
};
} // namespace mma_probe
