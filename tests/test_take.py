"""Recover custom targets only. These tests cannot submit a live request."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import ArmMotion as motion
import ArmTest as arm
import PoseClip
import StudioClip

root=Path(__file__).resolve().parents[1]


class Recover(unittest.TestCase):
    def take(self,pid,n):
        source=next((root/"captures").glob(f"F8-*-{pid}-{n}.log"),None)
        if not source or not (root/"bin/ArmPreview.exe").is_file():
            self.skipTest("requires a recorded action and numeric preview")
        return source

    def test_original_keys_only(self):
        with patch.object(arm,"submit",side_effect=AssertionError("offline recovery wrote a request")):
            for pid,n,name in ((6948,30,"high-wave"),(7664,6,"slide"),(7664,8,"reach")):
                clip,report=PoseClip.recover(self.take(pid,n))
                self.assertEqual(set(clip),{"keys","space"})
                self.assertEqual(motion.compile_keys(clip),motion.compile_clip(root/"actions"/(name+".json")))
                self.assertEqual(report["max_sample_error"],0)
                self.assertLess(report["max_wrist_error"],5.e-7)

    def test_recovered_stream_in_editor(self):
        with TemporaryDirectory() as d:
            for n,keys in ((31,9),(10,10)):
                clip,report=StudioClip.import_recording(self.take(6948,n),None)
                self.assertEqual(clip["space"],"shoulder")
                self.assertEqual((report["source"],report["samples"],report["keys"]),("AMR2",72,keys))
                self.assertLess(report["max_sample_error"],.02)
                self.assertLess(report["max_wrist_error"],.009)
                dest=StudioClip.save(clip,Path(d)/f"take{n}.json")
                self.assertEqual(StudioClip.load(dest),clip)
                self.assertTrue(all(set(k)=={"frame","offset","gain"} for k in clip["keys"]))

    def test_reject_non_actions_and_incomplete_takes(self):
        for n in (11,13,19,25,26,27,28):
            with self.assertRaises(ValueError): PoseClip.recover(self.take(6948,n))

    def test_timestamp_mismatch_prevents_recovery(self):
        source=self.take(6948,31)
        clips,dup=arm.tr.read_logs([source])
        clips[0].rows["pose-input"][42][6]="1"
        with patch.object(arm.tr,"read_logs",return_value=(clips,dup)),self.assertRaises(ValueError):
            PoseClip.recover(source)

    def test_actual_replay_over_a_different_original_pose(self):
        original=self.take(6948,31)
        replay=self.take(6948,32)
        stored=motion.compile_clip(root/"actions"/"tracked-wave.json")
        for path in (original,replay):
            self.assertEqual(motion.compile_keys(PoseClip.recover(path)[0]),stored)
        def measured(c):
            axes=motion.calibration(c)
            out=[]
            for f,record in sorted(c.ik_apply.items()):
                if record[6]!=1: continue
                pts=c.frames[f]
                e,w=motion.arm_points(arm.tr.only(pts,arm.tr.B))
                target=motion.arm_points(arm.tr.only(pts,"IK.Applied"))[1]
                length=np.linalg.norm(e)+np.linalg.norm(w-e)
                out.append(np.linalg.solve(axes[f],np.stack([w,target]).T).T/length)
            return np.asarray(out)
        a,b=arm.tr.read_logs([original,replay])[0]
        distance=np.linalg.norm(measured(a)-measured(b),axis=2)
        self.assertEqual(distance.shape,(34,2))
        self.assertGreater(distance[:,0].max(),.90)
        self.assertLess(distance[:,1].max(),.018)
