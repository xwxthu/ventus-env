"""Offline tests. Diagnostic strings are fixtures, never experiments."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from bench import gvm_evidence, libraries
from private.oracle import CASES, check_vectors, probes


class ProbeTests(unittest.TestCase):
    def test_separate_holdouts_and_one_bit_controls(self):
        for case_id in CASES:
            with self.subTest(case=case_id):
                check_vectors(case_id)
                pair = probes(case_id, "pair")
                self.assertEqual(pair[0].flags, pair[1].flags)
                self.assertEqual(pair[0].insn, pair[1].insn)

    def test_boundary_values(self):
        def at(case_id, index):
            p = probes(case_id, "holdout")[index - 1]
            return p.reference[p.index], p.mutant[p.index]
        self.assertEqual(at("F01", 3), (0x80000000, 0x80000000))
        self.assertEqual(at("F01", 4), (0xc0000000, 0x40000000))
        self.assertEqual(at("F01", 5), (0xffffffff, 1))
        self.assertEqual(at("F02", 2), (0xffffffff, 0x7fffffff))
        self.assertEqual(at("F02", 3), (0x80000000, 0))
        self.assertEqual(at("F02", 6), (0xfffffff7, 0xfffffff7))
        self.assertEqual(at("F03", 2), (0x7f, 0xffffff7f))
        self.assertEqual(at("F03", 6), (0xff, 0xff))
        self.assertEqual(at("F03", 9), (0xffffff80, 0xffffff80))

    def test_scalar_signature(self):
        trigger = probes("F01", "pair")[1]
        pc = "0x80000030"
        retire = "GVM retire: dispatch_id: 7, pc: 0x80000030, insn: 0x4032d313 SRAI"
        error = ("GVM ERROR[XREG]: insn result mismatch sm_id 0, dispatch_id 7, "
                 "pc 0x80000030, insn 0x4032d313, insn_type XREG, DUT reg_idx: 6, "
                 "REF reg_idx: 6, DUT rd: 0x1ffffffc, REF rd: 0xfffffffc")

        def ok(lines, injected=True):
            return gvm_evidence("F01", trigger, pc, lines, injected)["ok"]
        self.assertTrue(ok([retire, error]))
        self.assertTrue(ok([retire], False))
        self.assertFalse(ok([retire, error], False))
        self.assertFalse(ok([retire]))
        self.assertFalse(ok([error]))
        self.assertFalse(ok([retire, error.replace(pc, "0x80000014")]))
        self.assertFalse(ok([retire, error, "GVM ERROR[FATAL]: unrelated"]))
        self.assertFalse(ok([retire, retire, error]))

    def test_vector_lane_and_load_sign(self):
        trigger = probes("F03", "pair")[1]
        pc = "0x80000038"
        retire = "GVM retire: dispatch_id: 9, pc: 0x80000038, insn: 0x001081fb VLB12_V_"
        error = ("GVM ERROR[VREG]: DUT and REF vreg mismatch at sm_id 0, "
                 "dispatch_id 9, pc 0x80000038, insn 0x001081fb, vreg_idx 3, "
                 "vec_element_idx 13, DUT value: 0x00000080, REF value: 0xffffff80")

        def ok(line):
            return gvm_evidence("F03", trigger, pc, [retire, line], True)["ok"]
        self.assertTrue(ok(error))
        self.assertFalse(ok(error.replace("idx 13", "idx 31")))
        self.assertFalse(ok(error.replace("ffffff80", "00000080")))
        self.assertFalse(ok(error.replace("001081fb", "0010c1fb")))

    def test_overlay_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefix, overlay = Path(tmp) / "stock", Path(tmp) / "variant"
            (overlay / "lib").mkdir(parents=True)
            args = SimpleNamespace(backend="gvm-no-cache", overlay=overlay, expect="injected")
            required, search_path = libraries(args, prefix)
            self.assertEqual(required[-1], overlay / "lib/libVentusGVM-nocache.so")
            self.assertEqual(search_path.split(":")[0], str(overlay / "lib"))
            (overlay / "lib/libgvmref.so").touch()
            with self.assertRaises(ValueError):
                libraries(args, prefix)


if __name__ == "__main__":
    unittest.main()
