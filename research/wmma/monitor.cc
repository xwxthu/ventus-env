// Independent online checker for a fixed straight-line, single-warp probe.
// Each row of expectation.txt is (PC, instruction, 16 FP32 bit patterns).
// Instrument the existing DPI callbacks, before GVM merges lanes by ID.
#include <array>
#include <atomic>
#include <bitset>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <map>
#include <string>
#include <tuple>
#include <vector>

using Word = uint32_t;
using Key = std::tuple<int, int, int>; // SM, hardware warp, dispatch ID
using Bit = unsigned char;           // Verilator svBit ABI
struct Fragment {
    Word pc, inst;
    std::array<Word, 16> expected;
    std::bitset<32> seen;
};

static bool matrix(Word inst) { return (inst & 0xfc00707fu) == 0x0c00400bu; }

// Fault selection is confined to the injector. The monitor sees only the
// actual dispatch/writeback stream and the input-derived reference.
static std::string fault() {
    const char* p = std::getenv("MATRIX_FAULT");
    return p ? p : "none";
}

// Called in the generated model immediately after the 32 FP32 words and
// their 32 mask bits enter the queue. Change the first enqueue only.
// Internal queues can enqueue initial register noise before reset. Arm only
// once a target has actually been dispatched; consume that arm exactly once.
static std::atomic<bool> armed{false};
extern "C" void matrix_result(Word* q) {
    if (!armed.exchange(false)) return;
    const auto f = fault();
    const Word x = q[0], y = q[1], mask = q[32], tail = q[23];
    if (f == "lsb") q[0] ^= 1u;
    if (f == "bit16") q[0] ^= 1u << 16;
    if (f == "layout") std::swap(q[0], q[1]);
    if (f == "mask") q[32] &= ~1u;
    if (f == "tail") q[23] ^= 1u;
    std::fprintf(stderr,
        "MATRIX_QUEUE %08x %08x %08x %08x -> %08x %08x %08x %08x\n",
        x, y, mask, tail, q[0], q[1], q[32], q[23]);
}

class Monitor {
    std::vector<Fragment> plan;
    std::map<Key, size_t> pending;
    unsigned issues = 0, lanes = 0;
    FILE* log = std::fopen("events.txt", "wx");

    void issue(const char* kind, size_t i, int lane = -1) {
        ++issues;
        std::fprintf(log, "error %s %zu %d\n", kind, i, lane);
        std::fflush(log);
    }

public:
    Monitor() {
        std::ifstream in("expectation.txt");
        Fragment item{};
        while (in >> std::hex >> item.pc >> item.inst) {
            for (auto& w : item.expected)
                if (!(in >> w)) std::abort();
            plan.push_back(item);
        }
        if (!log || plan.empty() || !in.eof()) std::abort();
    }

    void dispatch(Key key, Word pc, Word inst) {
        const size_t i = pending.size();
        auto [sm, warp, id] = key;
        std::fprintf(log, "dispatch %zu %d %d %d %08x %08x\n", i, sm, warp, id, pc, inst);
        if (i >= plan.size() || !pending.emplace(key, i).second)
            return issue("dispatch", i);
        if (std::tie(pc, inst) != std::tie(plan[i].pc, plan[i].inst))
            issue("decode", i);
    }

    void accept(Key key, Word pc, Word inst, int rd, int lane, Bit write, Bit mask, Word word) {
        const auto it = pending.find(key);
        if (it == pending.end()) return issue("orphan", pending.size(), lane);
        const size_t i = it->second;
        Fragment& f = plan[i];
        std::fprintf(log, "write %zu %d %d %u %u %08x\n", i, lane, rd, write, mask, word);
        if (lane < 0 || lane >= 32) return issue("range", i, lane);
        if (f.seen.test(lane)) return issue("duplicate", i, lane);
        f.seen.set(lane);
        if (pc != f.pc || inst != f.inst || !write || Word(rd) != ((f.inst >> 7) & 31u))
            issue("metadata", i, lane);
        if (!mask) issue("mask", i, lane);
        // High lanes are observed and counted but have no specified matrix value.
        if (lane < 16 && mask) {
            ++lanes;
            if (word != f.expected[lane]) issue("value", i, lane);
        }
    }

    ~Monitor() {
        for (size_t i = 0; i < plan.size(); ++i) {
            if (i >= pending.size()) issue("absent", i);
            for (int lane = 0; lane < 32; ++lane)
                if (!plan[i].seen.test(lane)) issue("missing", i, lane);
        }
        std::fprintf(log, "finish %zu %u %u\n", pending.size(), lanes, issues);
        std::fclose(log);
    }
};

static Monitor& monitor() { static Monitor m; return m; }

extern "C" void __real_c_GvmDutInsnDispatch(int, int, int, int, int, Bit);
extern "C" void __real_c_GvmDutVRegWriteback(int, int, Bit, int, int, int, int, int, Bit, int);

extern "C" void __wrap_c_GvmDutInsnDispatch(int sm, int warp, int pc, int inst, int id, Bit ext) {
    if (matrix(inst)) {
        static bool first = true;
        if (first) {
            first = false;
            armed.store(true);
        }
        monitor().dispatch({sm, warp, id}, pc, inst);
    }
    __real_c_GvmDutInsnDispatch(sm, warp, pc, inst, id, ext);
}

extern "C" void __wrap_c_GvmDutVRegWriteback(int sm, int data, Bit write, int rd, int warp,
                                             int pc, int inst, int id, Bit mask, int lane) {
    // Two instrumentation-only controls perturb a single DPI callback to BOTH
    // consumers. Neither changes the simulated register file or final memory.
    int copies = 1;
    if (matrix(inst) && lane == 0) {
        static bool first = true;
        if (first) {
            first = false;
            if (fault() == "duplicate") copies = 2;
            if (fault() == "drop") copies = 0;
        }
    }
    for (int copy = 0; copy < copies; ++copy) {
        if (matrix(inst)) monitor().accept({sm, warp, id}, pc, inst, rd, lane, write, mask, data);
        __real_c_GvmDutVRegWriteback(sm, data, write, rd, warp, pc, inst, id, mask, lane);
    }
}
