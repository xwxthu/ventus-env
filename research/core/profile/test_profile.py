import collections
import json
from pathlib import Path
import struct
import tempfile
import unittest

from analyze import estimate, summarize
from run import ARMS, make_data, schedule


class StudyTests(unittest.TestCase):
    def test_balance(self):
        order = schedule(10086, 12)
        self.assertEqual(len(order), 13)
        for j in (1, 5, 9):
            group = order[j:j+4]
            for row in group + list(zip(*group)):
                self.assertCountEqual(row, ARMS)
            pairs = [pair for row in group for pair in zip(row, row[1:])]
            self.assertEqual(collections.Counter(pairs),
                             collections.Counter((x,y) for x in ARMS for y in ARMS if x != y))

    def test_schedule_seed(self):
        self.assertEqual(schedule(731, 8), schedule(731, 8))
        self.assertNotEqual(schedule(732, 8), schedule(731, 8))
        for n in (-1,0,1,3,5,7):
            with self.assertRaises(ValueError):
                schedule(10086, n)

    def test_word_oracle(self):
        inp, expected = make_data(1, 10086)
        self.assertEqual(expected[:128], inp)
        self.assertEqual(struct.unpack("<4I", expected[128:144]),
                         (1, 1, 0x81000003, 0x81000003))
        self.assertEqual(len(expected), 256)

    def test_median_interval(self):
        report = estimate(list(reversed(range(1,13))))
        self.assertEqual(report["median"], 6.5)
        self.assertEqual(report["confidence"], 1-158/4096)
        self.assertEqual(report["interval"], [3,10])
        self.assertIsNone(estimate([1,2,3,4])["interval"])

    def test_pair_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            order = schedule(10086, 4)
            (path/"plan.json").write_text(json.dumps(dict(order=order, warmup_blocks=1)))
            (path/"finished.json").write_text("{}")
            rows = [dict(block=i,position=j,arm=arm,ok=True,warmup=i==0,active_cycles=100,
                         retire_sha256="ok",cpu_s=2,wall_s=1,peak_kib=101,launch_cpu_s=1,
                         launch_wall_s=0.5,issued=42,metrics={},folder=f"{i}-{j}")
                    for i, group in enumerate(order) for j,arm in enumerate(group)]
            def check(data):
                (path/"records.jsonl").write_text("\n".join(json.dumps(x) for x in data))
                return summarize(path)["valid"]
            self.assertTrue(check(rows))
            self.assertFalse(check(rows[:-1]))
            self.assertFalse(check(rows[::-1]))
            for column, val in (("ok",False),("warmup",True),("retire_sha256","x"),("active_cycles",40)):
                changed = [dict(row) for row in rows]
                next(x for x in changed if x["arm"]=="base" and x["block"]==1)[column]=val
                self.assertFalse(check(changed))


if __name__ == "__main__":
    unittest.main()
