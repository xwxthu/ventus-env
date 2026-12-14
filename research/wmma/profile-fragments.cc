// Pinned, in-memory replay only. This bench excludes Spike, file I/O,
// assembly, simulation, and the cost of creating an independent expectation.
#include "fragments.hpp"
#include <algorithm>
#include <array>
#include <chrono>
#include <ctime>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

using namespace mma_probe;
using Trace = std::vector<Event>;
struct Sample {
    Plan plan;
    Trace events;
    Sample() {
        std::ifstream f("events.txt");
        Word inst;
        std::string action;
        if (!(f >> action >> std::hex >> inst) || action != "begin" || inst != plan.instruction)
            throw std::runtime_error("bad invocation");
        for (unsigned i = 0; i < plan.slots; ++i) {
            Event e{};
            e.mask = 1;
            if (!(f >> action >> std::dec >> e.reg >> e.lane >> std::hex >> e.value)
                    || action != "write" || e.reg != plan.base + i / 32 || e.lane != i % 32)
                throw std::runtime_error("not a contiguous stream");
            events.push_back(e);
        }
        unsigned n, unique, at;
        std::string status;
        if (!(f >> action >> std::dec >> n >> unique >> status >> at)
                || action != "end" || n != plan.slots || unique != n || status != "ok" || at)
            throw std::runtime_error("unfinished trace");
    }
};

// Start with the invariant seen = [0,count). At the first out-of-order
// event materialize this prefix, then retain the bitmap for the entire
// remainder of this instruction. No ordering restriction is imposed.
struct Prefix : Checker {
    bool contiguous = true;
    using Checker::Checker;
    void offer(Event e) {
        if (contiguous) {
            if (count < plan.slots && e.reg == plan.base + count / 32 && e.lane == count % 32) {
                unsigned slot = count++;
                if (e.mask != 1) return signal("mask", count);
                if (!equivalent(e.value, plan.words[slot], plan.packed)) signal("value", count);
                return;
            }
            contiguous = false;
            seen.set();
            seen <<= count;
            seen.flip();
        }
        Checker::offer(e);
    }
    void finish() {
        if (contiguous) Checker::finish<false>();
        else Checker::finish();
    }
};

static unsigned check_variants(const Sample& s) {
    unsigned cases = 0;
    auto compare = [&](const Trace& input) {
        Checker a(s.plan);
        Prefix b(s.plan);
        for (const auto& e : input) {
            a.offer(e);
            b.offer(e);
        }
        a.finish();
        b.finish();
        if (a.at != b.at || std::string(a.first) != b.first)
            throw std::runtime_error("first discrepancy differs");
        ++cases;
    };
    const Trace& t = s.events;
    compare(t);
    compare({t.rbegin(), t.rend()});
    for (unsigned i = 0; i < t.size(); ++i) {
        Trace v = t;
        v.erase(v.begin() + i);
        compare(v);
        v = t;
        v.insert(v.begin() + i, t[i]);
        compare(v);
        v = t;
        v[i].mask = 0;
        compare(v);
        v = t;
        v[i].reg = s.plan.base + s.plan.slots / 32;
        compare(v);
        v = t;
        v[i] = t[(i + 1) % t.size()];
        compare(v);
        for (unsigned j = 0; j <= s.plan.packed; ++j) {
            v = t;
            v[i].value ^= 1u << (16 * j);
            compare(v);
        }
        // Late arrivals during an otherwise ordered trace exercise fallback
        // at every possible prefix length, including the 64-bit boundaries.
        v = t;
        std::swap(v[i], v[(i + 1) % v.size()]);
        compare(v);
        v[i].mask = 0;
        compare(v);
    }
    return cases;
}

// Return a checksum that requires running the value and control checks.
// Each pass walks the same captured streams, with no allocation in the loop.
enum class Mode { Count, Bitmap, Fast };
template<Mode mode>
__attribute__((noinline)) unsigned pass(const std::vector<Sample>& batch) {
    unsigned checked = 0;
    for (const auto& s : batch) {
        if constexpr (mode == Mode::Fast) {
            Prefix c(s.plan);
            for (Event e : s.events) c.offer(e);
            c.finish();
            if (c.at) throw std::runtime_error(c.first);
            checked += c.count;
        } else {
            Checker c(s.plan);
            for (Event e : s.events) c.offer<mode == Mode::Bitmap>(e);
            c.finish<mode == Mode::Bitmap>();
            if (c.at) throw std::runtime_error(c.first);
            checked += c.count;
        }
    }
    return checked;
}

static long long cpu_ns() {
    timespec t{};
    if (clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &t)) std::abort();
    return 1000000000LL * t.tv_sec + t.tv_nsec;
}

int main(int argc, char** argv) {
    if (argc != 2) return 1;
    std::ofstream validation(argv[1]);
    validation << "index,slots,matched\n";
    std::vector<Sample> batch;
    std::string dir;
    unsigned size = 0;
    while (std::getline(std::cin, dir)) {
        std::filesystem::current_path(dir);
        batch.emplace_back();
        const auto& s = batch.back();
        size += s.plan.slots;
        validation << batch.size() - 1 << ',' << s.plan.slots << ',' << check_variants(s) << '\n';
    }
    if (batch.size() != 192 || size != 24192 || !validation) return 2;
    validation.close();
    using Clock = std::chrono::steady_clock;
    using Run = unsigned (*)(const std::vector<Sample>&);
    Run run[] = {pass<Mode::Count>, pass<Mode::Bitmap>, pass<Mode::Fast>};
    const char* names[] = {"count", "bitmap", "prefix"};
    constexpr unsigned loops = 256;
    std::cout << "order,block,position,checker,words,wall_ns,cpu_ns\n";
    // Each six successive blocks visit all six permutations of the checkers.
    const int permutations[][3] = {{0,1,2},{2,1,0},{1,2,0},{0,2,1},{2,0,1},{1,0,2}};
    for (int block = -1; block < 12; ++block) {
        for (int seq = 0; seq < 2; ++seq) {
            const bool reverse = seq != (block % 2 != 0);
            if (reverse)
                for (auto& s : batch) std::reverse(s.events.begin(), s.events.end());
            for (int pos = 0; pos < 3; ++pos) {
                int id = permutations[std::max(0, block) % 6][pos];
                auto begin = Clock::now();
                auto start = cpu_ns();
                unsigned done = 0;
                for (unsigned repetition = 0; repetition < loops; ++repetition) {
                    asm volatile("" ::: "memory");
                    done += run[id](batch);
                }
                auto cpu = cpu_ns() - start;
                auto wall = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-begin).count();
                if (done != loops * size) return 3;
                std::cout << (reverse ? "reverse" : "native") << ',' << block << ',' << pos << ','
                          << names[id] << ',' << done << ',' << wall << ',' << cpu << '\n';
            }
            if (reverse)
                for (auto& s : batch) std::reverse(s.events.begin(), s.events.end());
        }
    }
}
