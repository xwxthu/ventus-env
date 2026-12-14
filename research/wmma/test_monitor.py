"""Small synthetic controls for the monitor, independent of the simulator."""
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from experiment import LEGACY, MODERN, ROOT
from monitor import expected, stimuli
from oracle import bits, vector
from tiles import encode, pieces


DRIVER = r"""
#include "monitor.cc"
extern "C" void __real_c_GvmDutInsnDispatch(int, int, int, int, int, Bit) {}
extern "C" void __real_c_GvmDutVRegWriteback(int, int, Bit, int, int, int, int, int, Bit, int) {}
int main(int argc, char** argv) {
    if (argc != 2) return 1;
    std::string mode = argv[1];
    constexpr int pc = 0x80000084, code = 0x0e62440b;
    Word queue[33] = {};
    matrix_result(queue);
    if (queue[0] != 0) return 2; // reset noise cannot consume the injection
    __wrap_c_GvmDutInsnDispatch(1, 3, pc, code, 42, 0);
    __wrap_c_GvmDutInsnDispatch(1, 3, pc, code, mode == "reuse" ? 42 : 43, 0);
    matrix_result(queue);
    if (queue[0] != 1) return 3;
    matrix_result(queue);
    if (queue[0] != 1) return 4;
    for (int lane = 31; lane >= 0; --lane) {
        for (int id : {43, 42}) {
            if (id == 42 && mode == "missing") continue;
            int data = id == 42 ? lane : lane + 32;
            if (lane == 0 && mode == "value") data ^= 1;
            if (lane == 23 && mode == "tail") data ^= 1;
            __wrap_c_GvmDutVRegWriteback(1, data, 1, mode == "dest" ? 9 : 8,
                mode == "other-warp" ? 2 : 3, pc, code, id,
                mode != "mask" || lane != 3, lane);
        }
    }
}
"""


class MonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.exe = Path(cls.directory.name)/"driver"
        subprocess.run(["g++", "-std=c++20", "-I", ROOT, "-x", "c++", "-o", cls.exe, "-"],
                       input=DRIVER, text=True, check=True)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def replay(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            with (Path(tmp)/"expectation.txt").open("w") as fp:
                for offset in (0, 32):
                    print("80000084 0e62440b", *(f"{x+offset:x}" for x in range(16)), file=fp)
            subprocess.run([self.exe, mode], cwd=tmp, check=True, stderr=subprocess.PIPE,
                           env=dict(os.environ, MATRIX_FAULT="lsb"))
            return (Path(tmp)/"events.txt").read_text()

    def test_legal_lane_and_writeback_reversal_same_pc(self):
        self.assertTrue(self.replay("clean").endswith("finish 2 32 0\n"))

    def test_unspecified_high_lane_value(self):
        self.assertTrue(self.replay("tail").endswith("finish 2 32 0\n"))

    def test_faults(self):
        for mode, error in (("reuse", "dispatch"), ("missing", "missing"),
                            ("other-warp", "orphan"), ("mask", "mask"),
                            ("value", "value"), ("dest", "metadata")):
            with self.subTest(mode=mode):
                self.assertIn(f"error {error} ", self.replay(mode))

    def test_numerical_models(self):
        for case in ("exact", "boundary", "cancel", "small"):
            data, _, dut = vector(LEGACY, case)
            self.assertEqual(expected(struct.pack("<192I", *data), 1)[0], dut[:16])

    def test_identity_and_impulse(self):
        for n in (1, 2):
            data = dict(stimuli(n))
            for case, ref in (("identity", [bits(x+1) for x in range(16)]),
                              ("onehot", [0]*15+[bits(1)])):
                payload = struct.pack("<192I", *data[case], *([0]*48))
                self.assertEqual(expected(payload, n), [ref]*n)

    def test_layout_and_round_trip(self):
        for tile in MODERN:
            for stim in ("exact", "boundary"):
                data, ref, _ = vector(tile, stim)
                out = [None]*64
                for n, cd, indices, payload in pieces(tile.name, data):
                    for i, word in zip(indices, expected(payload, n)[-1]):
                        self.assertIsNone(out[i])
                        out[i] = word
                self.assertEqual(encode(out, cd), struct.pack("<64I", *ref))


if __name__ == "__main__":
    unittest.main()
