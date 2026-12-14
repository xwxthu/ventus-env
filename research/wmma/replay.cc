// Recheck each captured stream with and without a per-slot bitmap. Only the
// replayed observation stream is modified, never Spike or its output buffer.
#include "fragments.hpp"
#include <algorithm>
#include <string>
#include <vector>

using namespace mma_probe;

int main() {
    Plan plan;
    std::vector<Event> trace(plan.slots);
    std::ifstream in("events.txt");
    std::string tag;
    Word inst;
    if (!(in >> tag >> std::hex >> inst) || tag != "begin" || inst != plan.instruction) return 1;
    for (auto& e : trace) {
        e.mask = 1;
        if (!(in >> tag >> std::dec >> e.reg >> e.lane >> std::hex >> e.value)
                || tag != "write") return 2;
    }
    unsigned count, unique, at;
    std::string status;
    if (!(in >> tag >> std::dec >> count >> unique >> status >> at)
            || tag != "end" || count != plan.slots || unique != count || status != "ok" || at)
        return 3;
    in >> std::ws;
    if (!in.eof()) return 4;

    std::puts("operation,target,bitmap,when,count_only,count_when");
    auto trial = [&](const char* op, int target, auto make_stream) {
        Checker bitmap(plan), total(plan);
        auto emit = [&](Event e) {
            bitmap.offer(e);
            total.offer<false>(e);
        };
        make_stream(emit);
        bitmap.finish();
        total.finish<false>();
        std::printf("%s,%d,%s,%u,%s,%u\n", op, target, bitmap.first, bitmap.at,
                    total.first, total.at);
    };
    trial("reverse", -1, [&](auto emit) { std::for_each(trace.rbegin(), trace.rend(), emit); });
    for (unsigned i = 0; i < plan.slots; ++i) {
        auto change = [&](const char* op, auto perturb) {
            trial(op, i, [&](auto emit) {
                for (unsigned j = 0; j < plan.slots; ++j) {
                    if (i == j) perturb(emit, trace[i]);
                    else emit(trace[j]);
                }
            });
        };
        change("drop", [](auto, Event) {});
        change("duplicate", [](auto emit, Event e) { emit(e); emit(e); });
        change("mask", [](auto emit, Event e) { e.mask = 0; emit(e); });
        change("outside", [&](auto emit, Event e) {
            e.reg = plan.base + plan.slots / 32;
            emit(e);
        });
        // Replacing an event by the following complete event leaves the total
        // count unchanged. Every observed (position, value) remains legal.
        change("copy", [&](auto emit, Event) { emit(trace[(i + 1) % plan.slots]); });
        change("bit0", [](auto emit, Event e) { e.value ^= 1; emit(e); });
        if (plan.packed) change("bit16", [](auto emit, Event e) { e.value ^= 65536; emit(e); });
    }
}
