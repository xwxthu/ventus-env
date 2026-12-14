import unittest

from oracle import Tile, bits, convert, pack, vector
from experiment import MODERN, LEGACY


class MatrixTests(unittest.TestCase):
    def test_half_packing_and_rounding(self):
        self.assertEqual(pack([1, -2], "f16"), [0xc0003c00])
        self.assertEqual(pack([1, -2], "bf16"), [0xc0003f80])
        self.assertEqual(convert(1 + 2**-12, "tf32"), (0x3f800800, 1))
        self.assertEqual(convert(1 + 2**-10, "tf32")[1], 1 + 2**-10)

    def test_layouts(self):
        values = [vector(t, "exact") for t in MODERN[:4]]
        self.assertEqual(len({tuple(v[1]) for v in values}), 1)
        self.assertEqual(len({tuple(v[0]) for v in values}), 4)
        # Position t=1 in row 0 of A is the high half of the first word.
        self.assertEqual(values[0][0][0] >> 16, 0)
        self.assertNotEqual(values[2][0][0] >> 16, 0)

    def test_ties(self):
        for tile in MODERN:
            _, ref, _ = vector(tile, "boundary")
            if tile.cd == "f16":
                self.assertEqual(ref[0], 0x3c023c00)
                self.assertEqual(ref[31] >> 16, 0x8001)
            else:
                self.assertEqual(ref[:2], [0x3f800000, 0x3f800002])
                self.assertEqual(ref[63], bits(-2**-24))

    def test_legacy_reduction(self):
        for stim, want in (("cancel", 1), ("small", 2.0**-12)):
            _, ref, dut = vector(LEGACY, stim)
            self.assertEqual(ref[0], 0)
            self.assertEqual(dut[0], bits(want))
            self.assertEqual(ref[1:16], dut[1:16])

    def test_encoding(self):
        self.assertEqual(Tile("f16", "f32", "row", "row").opcode, 0x1062340a)
        self.assertEqual(Tile("f16", "f16", "row", "col").opcode, 0x1062040a)
        self.assertEqual(len({t.opcode for t in MODERN}), 16)


if __name__ == "__main__":
    unittest.main()
