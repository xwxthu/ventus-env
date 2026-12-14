"""Synthetic edge cases for evidence decoders. No simulation results are embedded here."""
import unittest

from audit import pmu_table
from completion import COUNTERS, READY, VALID, timeline
from sweep import Probe


class DestinationSpace(unittest.TestCase):
    def test_register_allocation(self):
        encodings = set()
        for vd in range(256):
            probe = Probe(vd)
            src, addend, ptr = probe.scratch
            self.assertEqual(len({probe.low, src, addend, ptr}), 4)
            self.assertEqual((probe.insn >> 20) & 31, src)
            self.assertEqual((probe.insn >> 15) & 31, addend)
            self.assertEqual(((probe.insn >> 7) & 31) | (probe.prefix << 5), vd)
            self.assertEqual(probe.insn & 0xfe00707f, 0x02001057)
            encodings.add((probe.insn, probe.prefix))
        self.assertEqual(len(encodings), 256)


class CompletionTrace(unittest.TestCase):
    def fixture(self):
        names = [READY, VALID, *COUNTERS]
        lines = ["$scope module TOP $end"]
        for i, signal in enumerate(names):
            lines.append(f"$var wire {1 if i < 2 else 64} {chr(i+65)} {signal} $end")
        lines += ["$upscope $end", "$enddefinitions $end", "#0", "0A", "0B"]
        lines.extend(f"b0 {chr(i+67)}" for i in range(len(COUNTERS)))
        lines.extend(["#5", "1A", "b11 C", "#10", "1B", "#15", "0B"])
        return lines

    def test_signals_persist_until_next_update(self):
        samples = timeline(self.fixture())
        self.assertEqual([r[:4] for r in samples], [(0, 0, 0, 0), (5, 1, 0, 3),
                                                     (10, 1, 1, 3), (15, 1, 0, 3)])

    def test_missing_counter_is_not_zero(self):
        with self.assertRaises(ValueError):
            timeline([line for line in self.fixture() if not line.endswith(" C")])

    def test_unknown_valid_is_not_handshake(self):
        with self.assertRaises(ValueError):
            timeline(["xB" if line == "1B" else line for line in self.fixture()])

    def test_zero_time_is_not_missing_time(self):
        rows = [dict(interval=32, endprg=0, pmu_alarm=1001, kernel_done=None, false_alarm=True)]
        line, = pmu_table(rows)
        self.assertIn(r"32 & 0 & 1\,001 & ---", line)


if __name__ == "__main__":
    unittest.main()
