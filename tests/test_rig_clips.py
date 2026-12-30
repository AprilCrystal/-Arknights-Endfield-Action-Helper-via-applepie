from collections import Counter
from pathlib import Path
import unittest

import numpy as np

import ArmMotion as motion
import rig_clips as rigs
import TraceReport as tr

root=Path(__file__).resolve().parents[1]
legacy=root/"dbgview.log"
reference=root/"captures"/"F8-20261226-205333-6948-29.log"


@unittest.skipUnless(legacy.is_file() and reference.is_file(),"need shoulder and legacy fixtures")
class RigClips(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c,=tr.segments([reference])
        cls.chest,cls.axes=rigs.torso(reference)
        cls.arms=list(rigs.original_arms(legacy))

    def test_legacy_coverage_excludes_mixed_generations(self):
        self.assertEqual(Counter(name for name,_,_ in self.arms),
                         {"chr_0035_liino":154,"chr_0034_typhoea":56,
                          "chr_0032_lizhiyan":15,"chr_0025_ardelia":11})
        self.assertEqual(len({p.frame for _,p,_ in self.arms}),236)
        for _,p,(bones,parents) in self.arms:
            self.assertEqual(bones[:-1],parents[1:])
            self.assertTrue(p.valid)

    def test_same_arm_roundtrip_matches_actual_overlay(self):
        # Reconstruct each original onto its own chest, without using any
        # applied rotations. Compare the independent output with both joints.
        first=min(self.c.ik_apply)
        self.assertEqual(first,self.c.start+16)
        poses={}
        for t,basis in self.chest.items():
            p=tr.only(self.c.frames[first+t],tr.B)
            poses.update(rigs.transplant(p,p.basis,{t:basis}))
            self.assertLess(np.linalg.norm(np.subtract(motion.arm_points(poses[t]),motion.arm_points(p))),1.e-7)
        clip=motion.compile_clip(root/"actions"/"high-wave.json")
        _,rows=motion._preview_poses(poses,self.axes,clip,0,raw_steps=True)
        for t,row in enumerate(rows):
            measured=motion.arm_points(tr.only(self.c.frames[first+t],"IK.Applied"))
            estimated=np.array(motion.arm_points(poses[t]))+np.array([row[13:16],row[10:13]])
            self.assertLess(np.linalg.norm(estimated-measured),.000003)

    def test_wrong_generation_frame_or_parent_stops_cpp_preview(self):
        _,p,indices=self.arms[0]
        clip=motion.compile_clip(root/"actions"/"high-wave.json")
        for attr,value,message in (("gen",p.gen+1,"offset 24"),("frame",25,"frame 24"),
                                   ("basis",(indices[0],(-1,)*4),"offset 24")):
            poses=rigs.transplant(p,indices,self.chest)
            setattr(poses[24],attr,value)
            with self.assertRaisesRegex(ValueError,message):
                motion._preview_poses(poses,self.axes,clip,0)
