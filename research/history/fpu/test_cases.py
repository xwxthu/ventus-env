import unittest
from cases import CASES, DEFAULT, SENTINEL, WORDS, raw
from compare import compare
from run import analyze


class H01(unittest.TestCase):
    def test_extension(self):
        self.assertEqual(CASES["alias33"].insn, 0x022190d7)
        self.assertEqual(CASES["mul33"].insn, 0x922190d7)
        self.assertEqual(CASES["source34"].prefix, 64)
        self.assertEqual([CASES[n].prefix for n in ("alias33", "alias65", "alias129", "alias255")],
                         [1, 2, 4, 7])
        for c in CASES.values():
            self.assertLess(c.vd, 256)
            self.assertEqual(((c.prefix & 7) << 5) | ((c.insn >> 7) & 31), c.vd)

    def test_oracle(self):
        for n in ("alias33", "alias32", "alias255"):
            c = CASES[n]
            self.assertEqual(c.output(False), SENTINEL)
            self.assertEqual(c.output(True)[0], raw(-2.5))
            self.assertEqual(c.output(True)[31], raw(5.25))
        self.assertEqual(CASES["mul33"].output(True)[0], raw(-6))
        self.assertIsNone(CASES["direct33"].output(True))
        self.assertNotIn("direct33", DEFAULT)
        for n in ("unused33", "overwrite33"):
            self.assertEqual(CASES[n].output(False), WORDS)
            self.assertEqual(CASES[n].output(True), WORDS)

    def test_writeback(self):
        c = CASES["alias255"]
        pc, mask = "0x80000058", "1" * 32
        values = " ".join(f"{x:08x}" for x in reversed(c.writeback()))
        log = f"sm 0 warp 0 {pc} 0x{c.insn:08x} v255 {mask} {values}"
        self.assertEqual(analyze([log], c, pc)["dut_vd"], 255)
        self.assertTrue(analyze([log], c, pc)["data_ok"])
        self.assertFalse(analyze([log, log], c, pc)["data_ok"])
        self.assertFalse(analyze([log.replace(mask, "0" * 32)], c, pc)["mask_ok"])
        self.assertFalse(analyze([log.replace("40200000", "40200001").replace("40a80000", "40a80001")],
                                 c, pc)["data_ok"])

    def test_alarm_requires_location_and_both_indices(self):
        c = CASES["alias33"]
        pc, mask = "0x80000058", "1" * 32
        line = (f"GVM ERROR[VREG]: mismatch pc {pc}, insn 0x{c.insn:08x}, "
                f"DUT reg_idx: 1, REF reg_idx: 33, DUT mask: {mask}, REF mask: {mask}")
        self.assertTrue(analyze([line], c, pc)["index_alarm"])
        for old, new in [(pc, "0x80000054"), ("idx: 33", "idx: 34"),
                         (mask, "0" * 32), ("idx: 1", "idx: 2")]:
            self.assertFalse(analyze([line.replace(old, new)], c, pc)["index_alarm"])


def fixture(regressed, fixed):
    """Synthetic parser test only. No simulated observations are stored here."""
    rows = []
    for n in DEFAULT:
        c = CASES[n]
        rows.append(dict(case=n, kernel_sha256=n, input_sha256="input", pc=88, insn=c.insn, vd=c.vd,
                         ok=True, mask_ok=True, data_ok=True, retired=1,
                         output_sha256=str(c.output(regressed)),
                         dut_vd=c.low if c.activates and regressed else c.vd,
                         index_alarm=fixed and c.activates and regressed))
    return dict(ok=True, expect="regressed" if regressed else "clean", version=1, seed=0,
                backend="gvm", source_sha256={}, comparator="fixed" if fixed else "legacy",
                results=rows, library_sha256={"libVentusGVM-withcache.so": str(fixed)})


class MatchedRuns(unittest.TestCase):
    def test_pair(self):
        a, b, c = fixture(True, False), fixture(True, True), fixture(False, False)
        result = compare(a, b, c)
        self.assertEqual(len(result["visible"]), 6)
        self.assertEqual(len(result["controls"]), 5)
        self.assertEqual(result["hidden"], ["unused33", "overwrite33"])
        b["results"][0]["kernel_sha256"] = "different"
        with self.assertRaises(ValueError):
            compare(a, b, c)




class DependencyEvidence(unittest.TestCase):
    def test_mask_only_affects_diagnostic(self):
        from ablate import change, OLD, NEW
        original = "&& same_vreg_target(a, b)\n" + OLD
        self.assertEqual(change(original), "&& same_vreg_target(a, b)\n" + NEW)
        with self.assertRaises(ValueError):
            change(original * 2)
        with self.assertRaises(ValueError):
            change("")

    def test_watchdog(self):
        line = "[RTL critical]@52105 PMU watchdog detected HANG: no issue/memory progress for " \
               "50000 time units, time=52105, issued=33, mem_issued=2"
        self.assertEqual(analyze([line], CASES["direct33"], "0x80000058")["hang"],
                         dict(interval=50000, time=52105, issued=33, mem_issued=2))
        self.assertIsNone(analyze(["timeout"], CASES["direct33"], "0x80000058")["hang"])

    def test_wave_requires_pending_read(self):
        from direct import analyze_wave, CONSUMER, PRODUCER, SIGNALS
        def sample(**kwargs):
            return dict(dict.fromkeys(SIGNALS, 0), **kwargs)
        blocked = sample(io_ibuffer_if_ctrl_pc=CONSUMER, io_ibuffer_if_ctrl_reg_idx2=33,
                         read3=1, io_delay=1)
        seq = [(5, sample(io_if_fire=1, io_if_ctrl_pc=PRODUCER, io_if_ctrl_reg_idxw=33)),
               (15, sample(io_wb_v_fire=1, io_wb_v_ctrl_spike_info_pc=PRODUCER,
                           io_wb_v_ctrl_reg_idxw=1)),
               (25, blocked), (35, blocked), (45, blocked)]
        self.assertIsNone(analyze_wave(seq, True)["consumer_issue"])
        seq[3] = (35, dict(blocked, read3=0))
        with self.assertRaises(ValueError):
            analyze_wave(seq, True)

    def test_ablation_pair_requires_unchanged_comparison_count(self):
        from copy import deepcopy
        a, b, c = fixture(True, False), fixture(True, True), fixture(False, False)
        m = deepcopy(a)
        m["comparator"] = "mask-only"
        m["library_sha256"]["libVentusGVM-withcache.so"] = "other"
        for r in m["results"] + b["results"]:
            r["coverage"] = dict(compared=32, failed=int(r["index_alarm"]))
        self.assertEqual(compare(a, b, c, ablated=m)["mask_only_checks"], 32 * len(DEFAULT))
        m["results"][2]["coverage"]["compared"] -= 1
        with self.assertRaises(ValueError):
            compare(a, b, c, ablated=m)


if __name__ == "__main__":
    unittest.main()
