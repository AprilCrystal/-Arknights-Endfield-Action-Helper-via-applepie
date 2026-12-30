"""End-to-end checks on synthetic recordings made by the SDK test executable."""
from pathlib import Path
from copy import copy
import unittest
from unittest.mock import patch
import tempfile

import ArmTest
import TraceReport as tr

root=Path(__file__).resolve().parents[1]/"bin"/"fixture"
paths=[max(root.glob(f"F8-*-{i}.log"),key=lambda x:x.stat().st_mtime_ns,default=None) for i in range(80,86)]


@unittest.skipUnless(all(paths),"Run test.bat for the six synthetic sessions")
class Trial(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sessions,_=tr.read_logs(paths)

    def test_sequence(self):
        for i,c in enumerate(self.sessions):
            self.assertEqual(c.rows["version"][0][-1],"offline-sequence")
            proof=ArmTest.inspect(c)
            self.assertEqual(proof["mode"],ArmTest.NAMES[min(i,3)])
            self.assertEqual(proof["applied"],[0,1,72,53,72,46][i])
            self.assertEqual(proof["next"],["pulse","blend","steer","steer","steer","steer"][i])
            self.assertEqual(proof["verified"],120)

    def test_zero_gain_resumption_and_roundoff(self):
        c=self.sessions[5]
        self.assertEqual(sorted(f-c.start for f in c.ik_apply),[*range(16,44),*range(51,69)])
        self.assertEqual(set(c.ik_apply),set(c.ik_undo))
        for t in [*range(44,51),*range(69,120)]:
            self.assertTrue(tr.camera_metrics(c,c.start+t)["skin_pass"])
        self.assertTrue(ArmTest.inspect(c)["withdrawn"])

    def test_independent_palette_track(self):
        c=copy(self.sessions[4])
        frames=set(range(c.start,c.end))
        path=ArmTest.motion.palette_track(c,frames)
        self.assertEqual(len(path),120)
        self.assertIsNone(path[0]["wrist_step"])
        self.assertGreater(max(r["wrist"] for r in path),.005)
        self.assertLess(max(r["wrist"] for r in path if not r["active"]),1.e-6)
        self.assertEqual(max(r["undo_error"] for r in path if r["active"]),0)
        f=next(iter(c.ik_apply))
        c.matrices=c.matrices.copy()
        key=next(k for k in c.matrices if k[0]==f and k[-1]==3)
        c.matrices[key]=c.matrices[key].copy()
        c.matrices[key][0,3]+=.0001
        with self.assertRaisesRegex(ValueError,"palette trajectory"):
            ArmTest.motion.measure(c,frames)

    def test_motion(self):
        c=self.sessions[4]
        action=root.parents[1]/"actions"/"reach.json"
        proof=ArmTest.inspect(c)
        self.assertEqual((proof["keys"],proof["tracking_frames"]),(3,57))
        self.assertGreater(proof["min_cosine"],.99)
        self.assertLess(proof["max_weighted_error"],.001)
        summary,trajectory=ArmTest.motion.preview(c,ArmTest.motion.compile_clip(action))
        self.assertAlmostEqual(summary["peak"],proof["max_offset"],places=6)
        self.assertAlmostEqual(summary["max_angle"],proof["max_angle"],places=4)
        self.assertAlmostEqual(summary["min_cosine"],proof["min_cosine"],places=6)
        for f,w in trajectory[:,:2]:
            self.assertAlmostEqual(w,c.ik_apply[int(f)][6],places=6)
        with tempfile.TemporaryDirectory() as folder,patch.object(ArmTest,"ROOT",Path(folder)),\
                patch.object(ArmTest,"session",return_value=self.sessions[3]),patch("builtins.print"):
            ArmTest.submit("play",action)
            body=(Path(folder)/"IK.request").read_text()
            self.assertTrue(body.startswith("3 "))
            self.assertIn("AMK1 1 3\n0 0 8000 5000 700\n",body)
            with self.assertRaisesRegex(ValueError,"already submitted"): ArmTest.submit("play",action)

    def test_disjoint_stream_controls(self):
        c=self.sessions[0]
        rows=tr.analyze(c)
        self.assertEqual(len(c.controls),120)
        self.assertEqual(len(c.rows["control-pose"]),119)
        self.assertEqual(sum(r["control_blend"] for r in rows),120)
        self.assertFalse(any(r.selected or r.mapped for r in c.readers.values()))
        self.assertFalse(c.controls[0]["previous_apply"])
        # If two clock stamps tie in this very short synthetic job they
        # must not be accepted as proof of order.
        matched=0
        for i,item in enumerate(c.controls[1:],1):
            self.assertEqual((item["source"],item["ordinal"],item["avatar"]),(55,3,1))
            if (rows[i]["evaluation_flow"]!="ok" or rows[i-1]["job_chain"]!="ok"):
                self.assertFalse(item["previous_apply"])
                continue
            self.assertEqual(item["issue"],"")
            self.assertTrue(item["previous_apply"] and item["changed_input"])
            self.assertLess(item["pose_deg"],.0001)
            matched+=1
        self.assertGreater(matched,0)

    def test_wrong_axes_and_motion(self):
        from copy import deepcopy
        c=copy(self.sessions[4])
        c.rows=c.rows.copy()
        c.rows["body-axes"]=deepcopy(c.rows["body-axes"])
        c.rows["body-axes"][28][8]="1,0,0,0,1,0,0,0,-1"
        with self.assertRaisesRegex(ValueError,"body axes"): ArmTest.inspect(c)
        c.rows["body-axes"]=self.sessions[4].rows["body-axes"]
        c.rows["motion-key"]=deepcopy(c.rows["motion-key"])
        c.rows["motion-key"][1][3]="0.002,0.008,0.009"
        with self.assertRaisesRegex(ValueError,"keyframe playback"): ArmTest.inspect(c)

    def test_submit_ranges(self):
        from copy import deepcopy
        c=copy(self.sessions[4])
        c.rows=c.rows.copy()
        c.rows["skin-submit"]=deepcopy(c.rows["skin-submit"])
        c.rows["skin-span"]=deepcopy(c.rows["skin-span"])
        def metric(index):
            row=dict(frame=c.start+index)
            tr.submission_metrics(c,[row])
            return row
        a=c.rows["skin-submit"][0]
        self.assertEqual(metric(0)["submit_status"],"ok")
        # The other branch in a wrap submits a tail, then a head at offset zero.
        a[3]="43eb29"
        self.assertEqual(metric(0)["submit_match"],1)
        c.rows["skin-submit"].append(a.copy())
        self.assertEqual(metric(0)["submit_status"],"ambiguous")
        c.rows["skin-submit"].pop()
        a[8]="224"
        self.assertEqual(metric(0)["submit_status"],"partial")
        a[8]="240"
        a[5]=c.rows["skin-span"][0][6]
        self.assertEqual(metric(0)["submit_status"],"missing")
        c.rows["skin-submit"].pop(0)
        self.assertEqual(metric(0)["submit_match"],0)
        self.assertEqual(metric(4)["submit_match"],1)
        c.rows["skin-span"][4][-1]="11"
        self.assertEqual(metric(4)["submit_status"],"pack-input")
        self.assertEqual(metric(4)["pack_same"],0)

    def test_holdoff_and_withdraw(self):
        c=self.sessions[3]
        active=sorted(c.ik_apply)
        self.assertEqual(active[0]-c.start,16)
        hold=[c.ik_apply[f][6] for f in active if f-c.start>=59]
        self.assertTrue(len(hold)>=9 and all(y<x for x,y in zip(hold,hold[1:])))
        self.assertTrue(all(int(r[-1])==1 for r in c.rows["ik-control"][-40:]))
        self.assertGreater(c.end-active[-1],40)
        proof=ArmTest.inspect(c)
        self.assertTrue(proof["manual"] and proof["withdrawn"])
        self.assertGreater(proof["min_cosine"],.999)
        self.assertGreater(proof["tracking_frames"],35)

    def test_recompute_controls(self):
        from copy import deepcopy
        c=copy(self.sessions[3])
        ops=[r for r in tr.analyze(c) if r["ik_attempt"]]
        for frame,index,value in [(35,5,"1,1,-1"),(48,6,"1"),(59,7,"0"),(88,11,"0"),(16,3,"7")]:
            c.rows=c.rows.copy()
            c.rows["ik-control"]=deepcopy(self.sessions[3].rows["ik-control"])
            c.rows["ik-control"][frame][index]=value
            with self.assertRaises(ValueError): ArmTest.motion.verify(c,ops,3)
        c.rows=self.sessions[3].rows
        ops[26]["ik_weight"]*=.8
        with self.assertRaisesRegex(ValueError,"motion envelope"): ArmTest.motion.verify(c,ops,3)

    def test_directional_control(self):
        import numpy as np
        c=copy(self.sessions[1])
        f=next(iter(c.ik_apply))
        ops=[tr.camera_metrics(c,f)]
        proof=ArmTest.motion.verify(c,ops,1)
        self.assertGreater(proof["min_cosine"],.99999)
        c.ik_apply=c.ik_apply.copy()
        bp=tr.only(c.frames[f],tr.B)
        hand=np.subtract(bp.pose[tr.ARM[3]][2],bp.pose[tr.ARM[1]][2])
        a=c.ik_apply[f]
        c.ik_apply[f]=(*a[:9],2*hand-a[9])
        with self.assertRaisesRegex(ValueError,"follow reachable"):
            ArmTest.motion.verify(c,ops,1)

    def test_same_value_extra_writes_and_changed_lease(self):
        c=copy(self.sessions[1])
        f=next(iter(c.ik_apply))
        self.assertEqual(tr.camera_metrics(c,f)["ik_verified"],1)
        b=tr.only(c.frames[f],tr.B)
        store=next(w for w in c.stores if w.frame==f and w.start>b.tick)
        c.stores=c.stores+[store]
        self.assertEqual(tr.camera_metrics(c,f)["ik_issue"],"store-count")
        c.stores=c.stores[:-1]
        c.ik_undo=c.ik_undo.copy()
        u=c.ik_undo[f]
        c.ik_undo[f]=(u[0],u[1]+1,*u[2:])
        self.assertFalse(tr.camera_metrics(c,f)["ik_verified"])

    def test_matrix_and_restore_mismatch(self):
        c=copy(self.sessions[1])
        f=next(iter(c.ik_apply))
        c.matrices=c.matrices.copy()
        key=next(k for k in c.matrices if k[0]==f and k[-1]==1)
        c.matrices[key]=c.matrices[key].copy()
        c.matrices[key][1,2]+=.02
        self.assertFalse(tr.camera_metrics(c,f)["ik_verified"])
        c.matrices=self.sessions[1].matrices
        c.frames=c.frames.copy()
        c.frames[f]=[copy(x) for x in c.frames[f]]
        restored=tr.only(c.frames[f],"IK.Restored")
        restored.pose=tr.only(c.frames[f],"IK.Applied").pose
        self.assertEqual(tr.camera_metrics(c,f)["ik_issue"],"restore")

    def test_no_legacy_and_no_replay(self):
        passive=self.sessions[0]
        with tempfile.TemporaryDirectory() as folder,patch.object(ArmTest,"ROOT",Path(folder)),\
                patch.object(ArmTest,"session",return_value=passive),patch("builtins.print"):
            path=Path(folder)/"IK.request"
            with self.assertRaisesRegex(ValueError,"sequence"): ArmTest.submit("blend")
            self.assertFalse(path.exists())
            ArmTest.submit("pulse")
            self.assertTrue(path.read_bytes().startswith(b"1 "))
            with self.assertRaisesRegex(ValueError,"already submitted"): ArmTest.submit("pulse")
            path.write_text("other")
            with self.assertRaisesRegex(ValueError,"unknown file"): ArmTest.submit("pulse")
            self.assertEqual(path.read_text(),"other")

    def test_small_rotation_missing_in_one_mesh(self):
        # Last blend frame. Rebuild the palette from the old forearm
        # rotation while preserving its local hand and parent transforms.
        import numpy as np
        c=copy(self.sessions[2])
        f=max(c.ik_apply)
        base=tr.only(c.frames[f],tr.B)
        actual=tr.only(c.frames[f],"IK.Applied")
        skin=next(k for k in c.skins if k.frame==f)
        c.matrices=c.matrices.copy()
        def key(i): return f,skin.gen,skin.index,skin.mesh,i
        worlds=[c.matrices[key(i)] @ np.linalg.inv(c.live_binds[key(i)]) for i in range(4)]
        pos,q,_,scale=base.pose[tr.ARM[2]]
        local=np.eye(4)
        local[:3,:3]=tr.rotmatrix(q) @ np.diag(scale)
        local[:3,3]=pos
        fix=worlds[1] @ local @ np.linalg.inv(worlds[2])
        for i in (2,3):
            c.matrices[key(i)]=fix @ c.matrices[key(i)]
        d=tr.skin_delta(c,actual,skin)
        self.assertTrue(0<d[2][1]<tr.SKIN_DEG)
        row=tr.camera_metrics(c,f)
        self.assertEqual(row["ik_issue"],"indistinct-matrix")
        self.assertFalse(row["ik_matrix_ok"] or row["ik_verified"])
        self.assertGreater(row["ik_matrix_fraction"],.9)

