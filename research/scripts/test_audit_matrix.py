"""Negative controls for the independent matrix reader. No Verilator needed."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from audit_matrix import check_row
from regression import parse


class TestMatrixAudit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.name = "rtlsim-with-cache-gvm/synthetic.log"
        self.path = self.root / "logs" / self.name
        self.path.parent.mkdir(parents=True)
        self.path.write_text(
            "GVM retire: barrier first phase\n"
            "GVM info: REF barrier is still waiting for the workgroup; keep barrier unretired and retry later\n"
            "GVM retire: barrier next attempt\n"
            "GVM retire: vector result\n"
            "[TESTCASE TOTAL] [INST+CYCLE] total issued : 3\n"
            "=== Regression Run Summary ===\nresult: ok\nreturn_code: 0\n"
            "  peak_rss: 1.00 GiB (1048576 KiB)\n  cpu_time_total: 2.010s\n")
        self.counts = dict(tracked=2, retired=2, unretired=0, pics=1, skipped=1,
                           compared=1, passed=1, failed=0, pending=0, unknown=0,
                           skipped_x0=0, skipped_mstatus=0, skipped_other=1)
        self.metrics = dict(backend="gvm-with-cache", event="process_exit", pc_checks=4, barrier_retries=1,
                            pc_mismatches=0, store_selected=0, store_compared=0, store_pending=0,
                            store_failed=0, store_protocol_errors=0, store_enabled=True, dispatch_events=3,
                            endprg=1, no_warp=0, duplicate_dispatch=0, drain_enabled=True,
                            drain_started=1, drain_completed=1, totals=self.counts,
                            by_opcode={"11": self.counts})

    def audit(self):
        raw = json.dumps(self.metrics).encode()
        self.path.with_suffix(".jsonl").write_bytes(raw)
        record = dict(log=self.name, coverage_sha256=hashlib.sha256(raw).hexdigest(), **parse(self.path))
        return check_row((self.root, record, True))

    def test_two_phase_wait_is_not_an_extra_retirement(self):
        row = self.audit()
        self.assertEqual(row["missing"], [])
        self.assertEqual((row["pc_checks"], row["retire_log_lines"], row["retired"]), (4, 3, 2))
        self.assertEqual(row["event"], "process_exit")
        self.metrics["pc_checks"] = 3
        self.assertEqual(self.audit()["missing"], ["pc"])

    def test_unclosed_callback_is_not_success(self):
        self.metrics.update(overlap_reuses=1, late_vreg_expected=1, late_vreg_received=0)
        self.assertEqual(self.audit()["missing"], ["overlap"])

    def test_compare_failure_even_if_no_alarm(self):
        self.counts.update(failed=1, passed=0)
        self.assertEqual(self.audit()["missing"], ["selected"])

    def test_bad_bucket_is_rejected(self):
        self.metrics["by_opcode"]["11"] = dict(self.counts, passed=0)
        with self.assertRaisesRegex(ValueError, "passed"):
            self.audit()
