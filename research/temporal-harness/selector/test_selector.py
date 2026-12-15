"""Run from temporal-harness with python3 -B -m unittest selector.test_selector."""

import unittest
from selector import accepts, select


class SelectorTests(unittest.TestCase):
    def setUp(self):
        self.menu = {i: (lambda x, i=i: (int(x == i), 0)) for i in (1, 2, 3)}
        self.trace = [(0, (0, 0))]

    def test_conflict_even_if_early_unique(self):
        rows = [(1, (1, 0)), (2, (None, 0)), (2, (0, 1))]
        self.assertEqual(select(self.menu, rows, anchor=0).status, "conflict")
        rows = [(1, (1, 0)), (1, (0, 0))]
        self.assertEqual(select(self.menu, rows, anchor=0).status, "conflict")

    def test_contradictory_query(self):
        r = select(
            self.menu, [(1, (None, 0))], anchor=0, points=[1], query=lambda x: (1, 1), budget=1
        )
        self.assertEqual((r.status, r.costs.new_queries), ("conflict", 1))

    def test_no_match_on_record_or_query(self):
        r = select(self.menu, [(2, (3, 0))], anchor=0)
        self.assertEqual((r.status, r.remaining), ("no_match", ()))
        r = select(self.menu, self.trace, anchor=0, points=[2], query=lambda x: (9, 0), budget=1)
        self.assertEqual((r.status, r.remaining), ("no_match", ()))

    def test_no_available_query(self):
        for pts in ([], [1]):
            self.assertEqual(select(self.menu, self.trace, anchor=0, points=pts).status, "no_query")

    def test_equivalent_on_domain(self):
        r = select(self.menu, self.trace, anchor=0, points=[0, 4], query=self.fail, budget=1)
        self.assertEqual((r.status, r.costs.search), ("indistinguishable", 6))

    def test_exhausted_and_success(self):
        for budget, status in [(0, "budget_exhausted"), (1, "budget_exhausted"), (2, "unique")]:
            sent = []

            def ask(x):
                sent.append(x)
                return (0, 0)

            r = select(self.menu, self.trace, anchor=0, points=[2, 1, 3], query=ask, budget=budget)
            self.assertEqual((r.status, sent), (status, [2, 1][:budget]))
            if budget == 2:
                self.assertEqual((r.remaining, r.costs.evaluations), ((3,), 3 + 9 + 3 + 6 + 2))

    def test_reset_output_unseen(self):
        rows = [(1, (None, 0)), (0, (0, 0)), (1, (1, 0))]
        r = select(self.menu, rows, anchor=1)
        self.assertEqual((r.status, r.remaining, r.costs.trace_checks), ("unique", (1,), 6))

    def test_cached_direct(self):
        r = select(self.menu, self.trace + [(2, (1, 0))], anchor=0, points=[2], trace_first=False)
        self.assertEqual((r.remaining, r.costs.hits, r.costs.new_queries), ((2,), 1, 0))

    def test_label_and_menu_order_do_not_resolve_ties(self):
        a = {"chosen": self.menu[1], "other": self.menu[2]}
        for options in (a, dict(reversed(a.items()))):
            r = select(options, self.trace, anchor=0, points=[2], query=lambda x: (1, 0), budget=1)
            self.assertEqual(r.remaining, ("other",))

    def test_separate_acceptance_rejects_late_error(self):
        trace = [(1, (1, 0)), (3, (1, 0))]
        r = select(self.menu, trace, anchor=0)
        self.assertEqual(r.status, "unique")
        self.assertFalse(accepts(r, self.menu, trace))
        self.assertFalse(accepts(r, self.menu, []))
        self.assertTrue(accepts(r, self.menu, [(1, (1, 0)), (3, (0, 0))]))
        tied = select(self.menu, self.trace, anchor=0)
        self.assertFalse(accepts(tied, self.menu, self.trace))

    def test_invalid_arguments(self):
        for opts in [dict(anchor=-1), dict(anchor=1), dict(anchor=0, budget=-1)]:
            with self.assertRaises(ValueError):
                select(self.menu, self.trace, **opts)


if __name__ == "__main__":
    unittest.main()
