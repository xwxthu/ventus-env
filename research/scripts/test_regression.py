import tempfile
import unittest
from pathlib import Path
from regression import parse, seconds


class TestArchive(unittest.TestCase):
    def test_clock(self):
        self.assertEqual(seconds("1h 03m 04.500s"), 3784.5)
        self.assertIsNone(seconds("not_run"))

    def test_exit_zero_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"run.log"
            p.write_bytes(b"prefix\nGVM WARN[XREG_SYNC]\nGVM ERROR[XREG]: mismatch\n"
                          b"=== Regression Run Summary ===\nresult: ok\nreturn_code: 0\n"
                          b"  peak_rss: 1.00 GiB (1048576 KiB)\n  cpu_time_total: 2.010s\n")
            row = parse(p)
            self.assertEqual(row["result"], "ok")
            self.assertTrue(row["gvm_error"] and row["gvm_warning"])
            self.assertEqual(row["peak_kib"], 1048576)
            self.assertTrue(p.read_bytes()[row["first"]["error"][0]:].startswith(b"GVM ERROR"))

    def test_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"run.log"
            p.write_bytes(b"=== Regression Run Summary ===\nresult: ok\n")
            self.assertEqual(parse(p)["result"], "incomplete")
