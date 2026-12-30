from copy import copy,deepcopy
from pathlib import Path
import unittest
import ArmTest as arm

root=Path(__file__).resolve().parents[1]
paths=[max((root/"bin"/"fixture").glob(f"F8-*-{i}.log"),key=lambda p:p.stat().st_mtime_ns,default=None)
       for i in (93,94)]


@unittest.skipUnless(all(paths),"run test.bat for the shoulder trials")
class Shoulder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.full,cls.light=arm.tr.read_logs(paths)[0]

    def test_live_planner_to_two_independent_solvers(self):
        for c,file,plateau in ((self.full,"hello",34),(self.light,"hello-light",0)):
            clip=arm.motion.compile_clip(root/"actions"/(file+".json"))
            self.assertTrue(clip[0] and clip[1].startswith(b"AMK2 1 6"))
            proof=arm.inspect(c)
            self.assertEqual(proof["clip_space"],"shoulder")
            self.assertEqual(proof["full_weight_frames"],plateau)
            self.assertEqual(proof["applied"],72)
            self.assertEqual(set(c.ik_apply),set(c.ik_undo))
            self.assertLess(proof["max_weighted_error"],.000002)
            summary,_=arm.motion.preview(c,clip,min(c.ik_apply),runtime="0.0.16")
            self.assertAlmostEqual(summary["peak"],proof["mesh_peak"],places=5)
            with self.assertRaises(ValueError): arm.motion.preview(c,clip,runtime="0.0.15")

    def test_modified_reach_or_wrong_version_is_rejected(self):
        c=copy(self.full)
        c.version="0.0.15"
        with self.assertRaises(ValueError): arm.inspect(c)
        c=copy(self.full)
        c.rows=c.rows.copy()
        c.rows["motion-key"]=deepcopy(c.rows["motion-key"])
        c.rows["motion-key"][0][3]="0.64,0.21,0.34"
        with self.assertRaises(ValueError): arm.inspect(c)
