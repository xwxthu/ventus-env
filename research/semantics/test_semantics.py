"""Small control cases, independent of a built GPU or the experiment archive."""

import unittest
from dataclasses import replace

from atomic import classify, expected, orders
from audit import ALL, BAR_OP, BARRIER, BASE, path_valid, replay


class AtomicTests(unittest.TestCase):
    def test_complete_schedules(self):
        self.assertEqual(len(list(orders())), 90)
        for order in orders():
            events, final = expected("bits", order)
            self.assertEqual(final, 47)
            # Reporting order is deliberately independent of execution order.
            self.assertEqual(classify(events[::-1], final, "bits"), ("consistent", 1))

    def test_equal_values_can_have_more_than_one_witness(self):
        events, final = expected("ties", "001122")
        self.assertEqual(classify(events, final, "ties"), ("consistent", 6))
        self.assertEqual(classify(events[:-1], final, "ties"), ("unknown", None))
        self.assertEqual(classify(events, None, "ties"), ("unknown", None))
        self.assertEqual(classify(events + [events[1]], final, "ties"), ("invalid", 0))

    def test_single_record_error(self):
        events, final = expected("bits", "102102")
        e = events[0]
        for update in (
            dict(size=2),
            dict(operand=0),
            dict(writes=0),
            dict(writes=2),
            dict(warp=3),
            dict(address=e.address + 4),
            dict(old=e.old ^ 1),
            dict(new=e.new ^ 1),
        ):
            self.assertEqual(classify([replace(e, **update)] + events[1:], final, "bits"), ("invalid", 0))
        self.assertEqual(classify([replace(e, writes=-1)] + events[1:], final, "bits"), ("unknown", None))


class BranchTests(unittest.TestCase):
    def test_path_identity(self):
        self.assertTrue(path_valid([(0x30, ALL)], 32))
        self.assertTrue(path_valid([(0x28, ALL)], 0))
        legal = [(0x30, 1), (0x28, ALL - 1)]
        self.assertTrue(path_valid(legal[::-1], 1))
        self.assertFalse(path_valid(legal + [legal[0]], 1))
        self.assertFalse(path_valid([(0x30, 2), (0x28, ALL - 2)], 1))


class BarrierTests(unittest.TestCase):
    """A synthetic, two-warp trace with unequal dynamic IDs at one barrier."""

    def setUp(self):
        self.rows = [
            ("CTA", (0, 0, 0, 0, 0, 32)),
            ("CTA", (0, 1, 0, 1, 0, 32)),
            ("D", (0, 0, BASE, 0x13, 1)),
            ("D", (0, 1, BASE, 0x13, 1)),
            ("R", (0, 0, BASE, 0x13, BARRIER)),
            ("R", (0, 1, BASE, 0x13, BASE + 4)),
            ("D", (0, 1, BASE + 4, 0x13, 2)),
            ("R", (0, 1, BASE + 4, 0x13, BARRIER)),
            ("D", (0, 0, BARRIER, BAR_OP, 2)),
            ("D", (0, 1, BARRIER, BAR_OP, 3)),
            ("B", (0, 0, BARRIER, BAR_OP, 3)),
            ("R", (0, 0, BARRIER, BAR_OP, BARRIER)),
            ("R", (0, 1, BARRIER, BAR_OP, BARRIER + 4)),
            ("R", (0, 0, BARRIER, BAR_OP, BARRIER + 4)),
            ("D", (0, 0, BARRIER + 4, 0x400B, 3)),
            ("D", (0, 1, BARRIER + 4, 0x400B, 4)),
        ]
        self.counters = dict(totals={"retired": 5}, barrier_retries=1, ref_executed=6)

    def test_retry_does_not_retire_twice(self):
        self.assertEqual(replay(self.rows, 2, self.counters)[0], 1)

    def test_early_release_or_step(self):
        for i in (9, 11):
            rows = self.rows.copy()
            rows[i], rows[i + 1] = rows[i + 1], rows[i]
            with self.assertRaises(ValueError):
                replay(rows, 2, self.counters)

    def test_missing_retry(self):
        with self.assertRaises(ValueError):
            replay(self.rows[:13] + self.rows[14:], 2, self.counters)


if __name__ == "__main__":
    unittest.main()
