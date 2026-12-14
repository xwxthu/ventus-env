"""Check the per-half NaN policy, range guards and mixed-order placement."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from experiment import ROOT


PROGRAM = r"""
#include "fragments.hpp"
#include <cassert>
#include <cstring>
using namespace mma_probe;
int main() {
    // No dependency on host floating-point exceptions or NaN propagation.
    assert(equivalent(0xff800001, 0x7fc00000, false));
    assert(!equivalent(0x7f800000, 0x7fc00000, false));
    assert(!equivalent(0x00000000, 0x80000000, false));
    assert(equivalent(0x3c007e03, 0x3c00fc01, true));
    assert(!equivalent(0x3c007e03, 0x3c01fc01, true));
    assert(!equivalent(0x7e038000, 0xfc010000, true));
    assert(!equivalent(0x7e037c00, 0xfc017c01, true));
    Plan plan;
    Checker valid(plan);
    for (unsigned lane = 0; lane < 32; ++lane) {
        valid.offer({13, 31-lane, 1, 63-lane});
        valid.offer({12, lane, 1, lane});
    }
    valid.finish();
    assert(!valid.at && valid.seen.count() == 64);
    for (Event e : {Event{11,31,1,0}, Event{14,0,1,0}, Event{12,32,1,32},
                    Event{0xffffffffu,0,1,0}}) {
        Checker bounds(plan);
        bounds.offer(e);
        bounds.finish();
        assert(bounds.at == 1 && !std::strcmp(bounds.first, "position"));
    }
    Checker bitmap(plan), count(plan);
    for (unsigned slot = 0; slot < 64; ++slot) {
        unsigned k = slot == 17 ? 49 : slot;
        Event e{12 + k / 32, k % 32, 1, k};
        bitmap.offer(e);
        count.offer<false>(e);
    }
    bitmap.finish();
    count.finish<false>();
    assert(bitmap.at == 50 && !std::strcmp(bitmap.first,"duplicate") && !count.at);
}
"""


class Fragments(unittest.TestCase):
    def test_policy_and_slots(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d/"plan.txt").write_text("1082360a c 40 0 " + " ".join(f"{x:x}" for x in range(64)))
            subprocess.run(["g++","-std=c++17","-O2","-Wall","-Wextra","-Werror","-I",ROOT,
                            "-x","c++","-o",d/"probe","-"],input=PROGRAM,text=True,check=True)
            subprocess.run([d/"probe"],cwd=d,check=True)


if __name__ == "__main__":
    unittest.main()
