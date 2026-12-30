"""Read-only 0.0.17 regression on five complete, bounded live traces."""
from collections import Counter
from pathlib import Path
import unittest

import ArmTest
import TraceReport as tr

folder=Path(__file__).resolve().parents[1]/"captures"
paths=[folder/f"F8-20261226-{time}-6948-{i}.log" for i,time in
       enumerate(("204001","204019","204052","204111","204444"),9)]


@unittest.skipUnless(all(p.is_file() for p in paths),"need local 0.0.17 captures 9 through 13")
class Live17(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clips={int(c.cid):c for c in tr.read_logs(paths)[0]}
        cls.proofs={i:ArmTest.inspect(c) for i,c in cls.clips.items()}

    def test_two_meshes_and_restoration_through_next_fix(self):
        for i,count in enumerate((72,72,29,72,62),9):
            c,p=self.clips[i],self.proofs[i]
            self.assertEqual((c.version,p["clip_space"],p["verified"],p["applied"]),
                             ("0.0.17","shoulder",120,count))
            self.assertEqual(c.rows["version"][0][-1],"bounded-ik")
            self.assertEqual(c.rows["trial-end"][0][3:7],["120"]+[str(count)]*3)
            self.assertEqual((p["meshes"],p["mesh_samples"]),(2,240))
            self.assertEqual(p["active_submit"]+p["active_late"],2*count)
            self.assertLess(p["mesh_error"],5.e-7)
            self.assertLess(p["undo_error"],3.e-8)
            self.assertLess(p["max_measured_target_error"],2.e-7)
            self.assertLess(p["max_weighted_error"],2.e-7)
            self.assertGreater(p["min_cosine"],.99999)
            self.assertEqual(p["withdrawn"],i in (11,13))
            # Compare the raw span masks independently of the proof summary.
            meshes={k.mesh for k in c.skins}
            self.assertEqual(len(meshes),2)
            self.assertEqual(Counter((int(r[2]),int(r[5]),int(r[9])) for r in c.rows["skin-span"]),
                             Counter((f,m,15) for f in range(c.start,c.end) for m in meshes))
            frames=list(range(c.start+16,c.start+16+count))
            for kind in ("ik-apply","ik-undo"):
                self.assertEqual([int(r[2]) for r in c.rows[kind]],frames)
            for a,b in zip(c.rows["ik-apply"],c.rows["ik-undo"]):
                f=int(a[2])
                self.assertEqual(a[2:5],b[2:5])
                self.assertEqual((a[7:9],b[7:9]),(["6","0"],["0","0"]))
                base=tr.only(c.frames[f],tr.B)
                prior=int(b[6])
                for frame,stage in ((f,"IK.Restored"),(f,"Loop.FrameComplete.after"),
                                    (f+1,"GameApp.Update.after"),(f+1,"BipedIK.Fix.before")):
                    sample=tr.only(c.frames[frame],stage)
                    self.assertTrue(sample.valid and sample.tick>=prior)
                    self.assertEqual((sample.gen,sample.basis),(base.gen,base.basis))
                    for role in tr.ARM[1:3]:
                        self.assertLess(tr.angle(base.pose[role][1],sample.pose[role][1]),.00001)
                    prior=sample.stop

    def test_landmark_wave_and_followup_shoulder_clip(self):
        c=self.clips[9]
        self.assertEqual(c.rows["motion"],[["motion","9","AMK2","1","6"]])
        # The recorded landmark-wave keyframes in millionths of arm length.
        self.assertEqual([(int(k[2]),*(round(x*1.e6) for x in tr.floats(k[3],3)))
                          for k in c.rows["motion-key"]],
                         [(0,554073,166492,396625),(18,345262,624922,312407),
                          (31,717179,429571,265884),(44,346355,653718,282210),
                          (57,684027,450338,256452),(71,522560,166222,416817)])
        self.assertGreater(self.proofs[9]["mesh_peak"],.73)
        self.assertEqual(self.clips[12].rows["motion"],[["motion","12","AMK2","1","4"]])
        self.assertEqual([self.proofs[i]["full_weight_frames"] for i in (9,12)],[34,34])

    def test_recorded_amr2_samples(self):
        for i,n,age in ((10,33,47),(11,6,125),(13,24,47)):
            c,p=self.clips[i],self.proofs[i]
            self.assertEqual(c.rows["pose-source"],[["pose-source",str(i),"AMR2"]])
            self.assertEqual((p["stream"],p["fresh_sequences"],p["max_age_ms"]),("AMR2",n,age))
        samples=self.clips[10].rows["pose-input"][16:88]
        self.assertEqual(len({r[5] for r in samples}),33)
        self.assertEqual(len({tuple(r[8:]) for r in samples}),33)
        self.assertTrue(all(abs(float(r[7])-.94)<1.e-6 and 0<=int(r[4])-int(r[6])<=47 for r in samples))
        self.assertEqual(self.proofs[10]["full_weight_frames"],34)

    def test_expiry_and_reacquisition_never_restart_the_trial(self):
        for i,cancel,last in ((11,16407,16416),(13,30315,30324)):
            c=self.clips[i]
            inputs={int(r[2]):r for r in c.rows["pose-input"]}
            controls={int(r[2]):r for r in c.rows["ik-control"]}
            def age(f): return int(inputs[f][4])-int(inputs[f][6])
            if i==11:
                self.assertEqual((age(cancel-1),age(cancel)),(125,141))
                self.assertEqual({inputs[f][5] for f in range(cancel-1,c.end)},{"31"})
                self.assertTrue(all(float(r[7])>=.6 for r in inputs.values()))
            else:
                self.assertEqual([f for f,r in inputs.items() if float(r[7])<.6],list(range(30315,30326)))
                self.assertTrue(all(age(f)<=125 for f in inputs))
                self.assertGreater(int(inputs[30326][5]),int(inputs[30325][5]))
                self.assertTrue(all(float(inputs[f][7])>=.6 for f in range(30326,c.end)))
            self.assertEqual([f for f,r in controls.items() if r[11]=="1"],list(range(cancel,c.end)))
            self.assertTrue(all(r[7]=="0" for r in controls.values()))
            weights=[c.ik_apply[f][6] for f in range(cancel-1,last+1)]
            self.assertTrue(all(a>b>0 for a,b in zip(weights,weights[1:])))
            elapsed=sum(float(controls[f][4]) for f in range(cancel,last+1))
            self.assertLess(elapsed,.18)
            self.assertGreaterEqual(elapsed+float(controls[last+1][4]),.18)
            self.assertEqual(max(c.ik_apply),last)
            for f in range(last+1,c.end):
                self.assertEqual(c.trial_frames[f][2:5],(0,0,0))
                self.assertFalse(any(p.name.startswith("IK.") for p in c.frames[f]))
