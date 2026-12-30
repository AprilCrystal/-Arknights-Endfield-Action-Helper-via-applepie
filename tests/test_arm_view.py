"""Cross-check a real timeout trace when the local 7664 recordings are present."""
import csv
import json
import math
import unittest

import ArmView as view


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = next(view.ROOT.glob("F8-*-7664-18.log"),None)
        index = view.ROOT/"Verified.tsv"
        if not source or not index.exists():
            raise unittest.SkipTest("requires the original AMR1 timeout trace")
        with index.open(encoding="utf-8",newline="") as stream:
            cls.record = next((r for r in csv.DictReader(stream,delimiter="\t")
                               if r["source"]==source.name),None)
        if not cls.record:
            raise unittest.SkipTest("rebuild the verified index to include the timeout trace")
        cls.capture = view.tr.read_logs([source])[0][0]
        cls.known = view.runs.actions()

    def test_two_palettes_and_withdrawal(self):
        clip = view.segment(self.capture,self.record,self.known)
        frames = clip["frames"]
        self.assertEqual((len(frames),clip["count"],clip["cause"]),(120,45,"输入超时"))
        self.assertEqual(clip["first"]+clip["stop"],12312)
        self.assertEqual(frames[clip["stop"]]["age"],141)
        self.assertEqual(clip["first"]+clip["end"],12321)
        self.assertTrue(all(f["u"] is None and f["w"]==0 for f in frames[61:]))
        self.assertEqual(sum(f["u"] is not None for f in frames),clip["count"])
        self.assertTrue(all(len(f["m"])==2 for f in frames))
        peak = max(math.dist(f["p"][1],m[1]) for f in frames for m in f["m"])
        self.assertAlmostEqual(clip["peak"],peak,places=10)
        html = view.render([clip])
        data = html.split("const clips=",1)[1].split(";\n",1)[0]
        self.assertEqual(json.loads(data),[clip])
        self.assertNotIn("receipt",html)

    def test_stale_index(self):
        stale = dict(self.record,restored="44")
        with self.assertRaisesRegex(ValueError,"stale restored"):
            view.segment(self.capture,stale,self.known)
