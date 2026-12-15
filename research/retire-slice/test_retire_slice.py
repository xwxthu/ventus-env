"""Synthetic edge cases independent of the archived RTL traces."""
from pathlib import Path
import tempfile
import unittest

from retire_slice import compare, legacy, slice_error


def dispatch(wg=60, kernel=4):
    return f"[RTL debug]@1 block{wg} dispatched to GPU (kernel{kernel} test block0)\n"


def event(d, *, retire=False, stamp=20, sm=0, slot=3, wg=60, warp=3, pc=0x80000000):
    tag = "GVM retire:" if retire else "GVM ERROR[VREG]: DUT and REF vreg mismatch at"
    prefix = f"[RTL debug]@{stamp} " if stamp is not None else ""
    return (f"{prefix}{tag} sm_id {sm}, hardware_warp_id {slot}, software_wg_id {wg}, "
            f"software_warp_id {warp}, dispatch_id {d}, pc {pc:#x}, insn 0x690020ab\n")


def retire(d, **kwargs):
    return event(d, retire=True, **kwargs)


class SliceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "trace.log"

    def group(self, *lines):
        self.path.write_text("".join(lines))
        before = legacy.slice_error(self.path)
        self.assertEqual(slice_error(self.path), before)
        current = slice_error(self.path, retirement=True)
        if current is None:
            return None
        result = current.pop("retirement_group")
        self.assertEqual(current, before)
        return result

    def test_reverse_print_and_lane_grouping(self):
        g = self.group(dispatch(), retire(8, stamp=10), retire(9), event(9)*3, event(8)*2)
        self.assertEqual((g["first_print"], g["first_retire"]), (9, 8))
        self.assertEqual([r["rows"] for r in g["events"]], [3, 2])
        self.assertEqual(g["events"][1]["retire"]["time"], 10)

    def test_no_error(self):
        self.assertIsNone(self.group(dispatch(), retire(1)))

    def test_cross_sm_and_slot_reuse(self):
        remote = dict(sm=1, slot=3, wg=61)
        reused = dict(sm=0, slot=3, wg=62)
        g = self.group(dispatch(), dispatch(61), dispatch(62), retire(7), retire(5, **remote),
                       retire(4, **reused), event(7), event(5, **remote), event(4, **reused))
        self.assertEqual(g["first_retire"], 7)
        self.assertEqual([a["first_retire"] for a in compare(self.path)["groups"]], [7, 5, 4])

    def test_later_tick_does_not_reorder(self):
        g = self.group(dispatch(), retire(1), retire(2), event(2), event(1, stamp=21))
        self.assertEqual(g["first_retire"], 2)

    def test_prior_match_outside_legacy_window(self):
        later = "".join(retire(i) for i in range(2, 131))
        g = self.group(dispatch(), retire(1), later, event(1))
        self.assertEqual(g["first_retire"], 1)
        self.assertEqual(slice_error(self.path)["retirement_matches"], 0)

    def test_untimed_and_incomplete(self):
        for e in (event(1, stamp=None), event(1).replace("sm_id 0,", ""),
                  event(1).replace("pc ", "sm_id 9, pc "), "GVM INTERNAL error\n"):
            with self.subTest(e=e):
                self.assertIsNone(self.group(dispatch(), retire(1), e, event(1))["first_retire"])

    def test_missing_or_ambiguous(self):
        for prefix in (dispatch(), retire(1), dispatch()*2+retire(1),
                       dispatch()+retire(1)*2, dispatch()+retire(1, pc=0x80000004),
                       dispatch()+retire(1, sm=1), dispatch()+retire(1, stamp=21),
                       dispatch()+retire(1)+retire(2, slot=1)):
            with self.subTest(prefix=prefix):
                self.assertIsNone(self.group(prefix, event(1))["first_retire"])

    def test_no_partial_winner(self):
        for bad in (event(1), event(1).replace("insn 0x690020ab", ""), event(1, stamp=None),
                    event(1, sm=1), event(1, slot=1)):
            with self.subTest(bad=bad):
                self.assertIsNone(self.group(dispatch(), retire(2), event(2), bad)["first_retire"])

    def test_reversed_or_wrapped_dispatch_ids(self):
        g = self.group(dispatch(), retire(0xffffffff), retire(0), event(0), event(0xffffffff))
        self.assertIsNone(g["first_retire"])
        self.assertIn("inconsistent_order", g["unknown"])


if __name__ == "__main__":
    unittest.main()
