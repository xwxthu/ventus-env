import tempfile
import unittest
from pathlib import Path

from deepseek import payload
from harness import PIPE, WINDOWS, ARMS, check, packet, messages, slice_error


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for backend in ["rtl-no-cache", "gvm-no-cache", "spike"]:
            d = self.root/backend
            (d/"trigger").mkdir(parents=True)
            (d/"kernel.dump").write_text("80000000: 13 02 00 00  li t0, 0\n")
            (d/"kernel.riscv").write_bytes(b"ELF")
            (d/"trigger/input.bin").write_bytes(bytes(128))
            (d/"trigger/result.bin").write_bytes(bytes(128)+bytes([int(backend != "spike")])+bytes(127))
            (d/"trigger/sim.log").write_text("sm 0 warp 0 0x100 0xabc x 1 0123\n")
        self.log = self.root/"gvm-no-cache/trigger/sim.log"
        self.event = ("GVM retire: sm_id: 0, hardware_warp_id: 0, software_wg_id: 2, software_warp_id: 3, "
                      "dispatch_id: 4, pc: 0x100, insn: 0xabc ADDI\n")
        self.error = ("GVM ERROR[XREG]: insn result mismatch sm_id 0, hardware_warp_id 0, software_wg_id 2, "
                      "software_warp_id 3, dispatch_id 4, pc 0x100, insn 0xabc, DUT rd: 0x1, REF rd: 0x2\n")
        self.log.write_text("private stimulus secret\n"+self.event+self.error)
        (self.root/PIPE).mkdir(parents=True)
        for name, (_, hi) in WINDOWS.items():
            (self.root/PIPE/name).write_text("    val res = io.in1\n"*hi)

    def test_isolation(self):
        for arm in ARMS:
            wire = payload(messages(packet(self.root, self.root, arm)), 1024)
            self.assertNotIn(b"private stimulus", wire)
            self.assertEqual(b"GVM ERROR" in wire, arm in ("guide","harness","gvm"))
            self.assertEqual(b"dut_trace" in wire, arm == "trace")

    def test_identity(self):
        first = slice_error(self.log)
        self.assertEqual(first["retirement_matches"], 1)
        self.assertIn("ADDI", first["nearby_in_warp"][0])
        self.log.write_text(self.event.replace("sm_id: 0","sm_id: 1")+self.error)
        self.assertEqual(slice_error(self.log)["retirement_matches"], 0)
        self.log.write_text(self.event*2+self.error)
        self.assertEqual(slice_error(self.log)["retirement_matches"], 2)
        self.assertNotIn("nearby_in_warp", slice_error(self.log))

    def test_misaligned_inputs(self):
        (self.root/"spike/trigger/input.bin").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "Unpaired"):
            packet(self.root, self.root, "trace")

    def test_review(self):
        task = packet(self.root, self.root, "harness")
        proposal = {"file":"ALU.scala","line":32,"replacement":"val res = io.in2"}
        a = check(self.root, task, proposal)
        self.assertEqual(a["decision"], "needs_validation")
        self.assertNotEqual(a["original_sha256"], a["candidate_sha256"])
        for bad in (dict(file="../ALU.scala"),dict(line=True),dict(line=1),
                    dict(replacement="a; b"),dict(replacement="abc\nxyz"),dict(replacement="val res = io.in1")):
            with self.assertRaises(ValueError):
                check(self.root, task, dict(proposal, **bad))

    def test_token_filter(self):
        with self.assertRaisesRegex(ValueError, "credential"):
            payload([{"content":"sk-"+"0"*32}], 512)
