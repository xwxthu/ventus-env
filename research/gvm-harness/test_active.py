"""Small unit checks for distinguishing-input selection and scoring."""
import unittest
from pathlib import Path
import tempfile

from active import CODES, oracle, witness
from active_score import arm_scores
from confirm import TEN, trajectory
from edits import extra
from partitions import grid, largest_group, specification


class InputSelection(unittest.TestCase):
    def test_data_definitions(self):
        high, low = 0x80000000, 3
        self.assertEqual([specification(f, high, low) for f in (2,3,8,9,16,17,18,19)],
                         [0,1,low,high,low,high,high,low])
        self.assertEqual(oracle(9, high, low), high)
        self.assertEqual(specification(2, 3, 3), 1)
        self.assertEqual(grid(TEN), extra())
        with self.assertRaises(ValueError):
            specification(31, high, low)

    def test_group_tie(self):
        self.assertLess(largest_group([1,1,2,3], range(4)), largest_group([1,1,2,2], range(4)))

    def test_filter(self):
        rows = [((0, 1, 1), [2,0,0,0]), ((0, 2, 2), [0,0,4,4]), ((0, 3, 3), [6,0,3,6])]
        # First split minimises (largest group, sum of squared group sizes).
        result = trajectory(None, [""]*4, TEN, rows, True)
        self.assertEqual(result["steps"][0]["point"], [0,3,3])
        self.assertEqual(result["steps"][0]["live"], [0,3])
        self.assertEqual(result["live"], [0])
        self.assertEqual(result["stop"], "singleton")

    def test_terminal_cases(self):
        for pool, expected in [([], "empty"), (["solo"], "singleton")]:
            self.assertEqual(trajectory(None, pool, TEN, [], True)["stop"], expected)
        self.assertEqual(arm_scores([], set())["unambiguous"], 0)
        self.assertEqual(arm_scores([2,3], {2})["first"], 1)
        self.assertEqual(arm_scores([2,3], {2})["unambiguous"], 0)
        self.assertEqual(arm_scores([2,3], {2,3})["unambiguous"], 1)

    def test_sat_parser(self):
        self.assertIsNone(witness("SAT solving finished - no model found.", CODES))
        with self.assertRaises(AssertionError):
            witness("SAT solving finished - model found:\n", CODES)

    def test_real_miter(self):
        # No golden module supplied. C0 is correct for addition, C1 computes a different bit.
        head = ("module ScalarALU(input [4:0] f,input [31:0] y,x,"
                "output [31:0] z,output c);assign c=0;assign z=x+y")
        pool = [head+";endmodule\n", head+"+1;endmodule\n"]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            for verify in (False, True):
                result = trajectory(path / "different", pool, [0], [], verify)
                self.assertEqual(result["live"], [0])
                self.assertEqual(trajectory(path / "same", [pool[0]] * 2, [0], [], verify)["stop"],
                                 "indistinguishable")


if __name__ == "__main__":
    unittest.main()
