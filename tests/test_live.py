"""Regression checks on complete local captures, kept separate from synthetic data."""
import unittest
from pathlib import Path
from copy import copy
import TraceReport as tr

folder=Path(__file__).resolve().parents[1]/"captures"
applied=[folder/f"F8-20261226-{t}-29424-{i}.log" for i,t in
         enumerate(("184837","184912","184941","184954","185015","185117","185145","185204"),1)]
samples=[folder/f"F8-20261226-{t}-17580-{i}.log" for i,t in enumerate(("151534","151632","152053"),1)]
streamed=[folder/f"F8-20261226-{t}-7664-{i}.log" for i,t in
          ((8,"193017"),(10,"193033"),(11,"193049"),(17,"193153"),(18,"193218"),
           (19,"193242"),(20,"193306"),(21,"193346"))]


@unittest.skipUnless(all(p.exists() for p in streamed),"live AMR1 session unavailable")
class Streamed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clips,_=tr.read_logs(streamed)

    def test_body_live_vs_forward_kinematics(self):
        import ArmTest as arm
        c=self.clips[0]
        self.assertEqual(len(arm.motion.calibration(c)),120)
        self.assertEqual(arm.inspect(c)["clip_space"],"body")
        first=min(c.ik_apply)
        clip=arm.motion.compile_clip(folder.parent/"actions/reach.json")
        # Use the actual playback frames, not the previous rehearsal.
        summary,path=arm.motion.preview(c,clip,first)
        proof=arm.inspect(c)
        self.assertAlmostEqual(proof["max_angle"],summary["max_angle"],places=3)
        self.assertAlmostEqual(proof["mesh_peak"],summary["peak"],places=5)
        self.assertEqual(list(path[:,0]),sorted(c.ik_apply))

    def test_rejections_never_write(self):
        import ArmTest as arm
        no_channel,incomplete=self.clips[1:3]
        self.assertEqual(no_channel.rows["trial-end"][0][-1],"no-publisher")
        for c in (no_channel,incomplete):
            self.assertFalse(c.ik_apply or c.ik_undo)
            with self.assertRaises(ValueError): arm.inspect(c)
        self.assertEqual(incomplete.trial_frames[6988][-1],"animation")

    def test_stream_and_trigger(self):
        import ArmTest as arm
        from GestureTrigger import events
        from PoseClip import convert
        raw=(folder.parent/"actions/sweep.amr").read_bytes()
        selected,=events(raw)
        self.assertEqual((selected["sequence"],selected["action"]),(36,"actions/sweep.json"))
        self.assertEqual(arm.motion.compile_keys(convert(raw)[0]),
                         arm.motion.compile_clip(folder.parent/selected["action"]))
        for i,expected in ((3,36),(5,35),(6,None)):
            c=self.clips[i]
            proof=arm.inspect(c)
            self.assertEqual(proof.get("fresh_sequences"),expected)
            self.assertEqual(proof["applied"],72)
            self.assertEqual(set(c.ik_apply),set(c.ik_undo))
            self.assertEqual(proof["active_submit"]+proof["active_late"]+proof["active_boundary"],144)
            self.assertLess(proof["mesh_error"],4.e-7)
            self.assertLess(proof["undo_error"],5.e-8)

    def test_stale_and_low_confidence(self):
        import ArmTest as arm
        for i,count,last in ((4,45,12321),(7,30,17571)):
            c=self.clips[i]
            proof=arm.inspect(c)
            self.assertTrue(proof["withdrawn"])
            self.assertEqual((proof["applied"],max(c.ik_undo)),(count,last))
            controls=c.rows["ik-control"]
            start=next(int(r[2]) for r in controls if r[-1]=="1")
            self.assertTrue(all(r[-1]=="1" for r in controls if int(r[2])>=start))
            w=[c.ik_apply[f][6] for f in range(start-1,last+1)]
            self.assertTrue(all(a>b>0 for a,b in zip(w,w[1:])))
            source=c.rows["pose-input"]
            if i==4:
                self.assertEqual([int(s[4])-int(s[6]) for s in source if start-1<=int(s[2])<=start],[125,141])
            else:
                self.assertEqual(sum(float(s[7])>=.6 and int(s[2])>last for s in source),74)
                self.assertFalse(any(f>last for f in c.ik_apply))

@unittest.skipUnless(all(p.exists() for p in applied),"local overlay sample unavailable")
class Overlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clips,_=tr.read_logs(applied)

    def test_in_game_lease_and_restoration(self):
        import ArmTest
        for c,n in zip(self.clips,[0,1,72,72,72]):
            proof=ArmTest.inspect(c)
            self.assertEqual((proof["applied"],proof["mesh_samples"]),(n,240))
            self.assertLess(proof["mesh_error"],4.e-7)
            if n:
                self.assertLess(proof["undo_error"],2.e-8)
                self.assertGreater(proof["min_cosine"],.998)
        # Missing forearm reset at 11898. Do not promote this recording.
        with self.assertRaisesRegex(ValueError,"11898"): ArmTest.inspect(self.clips[5])

    def test_body_refit_and_bent_arm(self):
        import ArmMotion as motion
        self.assertEqual(sum(len(motion.calibration(c)) for c in self.clips),2)
        self.assertEqual(sum(len(motion.calibration(c,refit=True)) for c in self.clips),960)
        for i in (4,5):
            c=self.clips[i]
            for name in ("reach","slide","sweep","arc"):
                clip=motion.compile_clip(folder.parent/"actions"/(name+".json"))
                profile,_=motion.preview(c,clip,refit=True)
                self.assertGreater(profile["min_cosine"],.99)
                self.assertLess(profile["max_angle"],6.)
                self.assertLess(max(profile["elbow_step"],profile["wrist_step"]),.005)
        with self.assertRaisesRegex(ValueError,"offline refit"):
            motion.preview(c,clip,refit=True,runtime="0.0.14")

    def test_inter_frame_submit(self):
        c=copy(self.clips[4])
        def at(f):
            r=dict(frame=f)
            tr.submission_metrics(c,[r])
            return r
        self.assertEqual(at(8138)["frame_to_submit_us"],10.4)
        self.assertEqual(at(8139)["frame_to_submit_us"],109.4)
        self.assertEqual(at(8138)["submit_match"],0)
        self.assertEqual(at(8139)["submit_after_undo"],2)
        c.rows=c.rows.copy()
        span=next(r for r in c.rows["skin-span"] if int(r[2])==8138)
        fake=span[:]
        fake[2]=str(8139)
        fake[6]=str(int(span[6])+1)
        c.rows["skin-span"]=c.rows["skin-span"]+[fake]
        self.assertEqual(at(8138)["between_updates"],1)
        c=self.clips[1]
        self.assertEqual(at(4318)["submit_boundary"],2)
        self.assertEqual(at(4318)["between_updates"],0)

    def test_distinct_morph_weights(self):
        from copy import deepcopy
        c=copy(self.clips[5])
        def match():
            rows=tr.analyze(c)
            return next(x for x in c.controls if x["frame"]==11909 and x["source"]==45)
        x=match()
        self.assertEqual((x["previous_apply"],x["weight_unique"],x["changed_input"]),(1,1,0))
        self.assertLess(x["blend_deg"],1.e-5)
        self.assertGreater(x["current_blend_deg"],.01)
        c.rows=c.rows.copy()
        c.rows["control-apply"]=deepcopy(c.rows["control-apply"])
        now=next(a for a in c.rows["control-apply"] if int(a[2])==11909)
        now[9]=str(x["weight"])
        self.assertEqual(match()["weight_unique"],0)
        now[9]=str(x["weight_current"])
        now[6]="2" # Buffer ID is independent of the in-SMC flag.
        self.assertEqual(match()["weight_unique"],0)

@unittest.skipUnless(all(p.exists() for p in samples),"local player sample unavailable")
class Live(unittest.TestCase):
    def test_idle_palette_residual(self):
        import ArmMotion
        for c in self.clips:
            m=ArmMotion.measure(c,set(range(c.start,c.end)))
            self.assertEqual(m["mesh_samples"],240)
            self.assertLess(m["mesh_error"],4.e-7)
            self.assertLess(m["wrist_step"],5.e-7)
            self.assertIsNone(m["undo_error"])

    @classmethod
    def setUpClass(cls):
        cls.clips,_=tr.read_logs(samples)

    def setUp(self):
        original=self.clips[1]
        self.c=c=copy(original)
        c.maps=c.maps.copy()
        c.busy=c.busy.copy()
        c.frames=c.frames.copy()
        self.f=f=c.start+1
        self.pts=c.frames[f]=[copy(p) for p in c.frames[f]]
        self.bp=tr.only(self.pts,tr.B)
        self.end=tr.only(self.pts,"Loop.FinishFrameRendering.after")
        self.srp=tr.only(self.pts,tr.R)

    def measure(self):
        return tr.camera_metrics(self.c,self.f)

    def test_dependency_chain_and_threads(self):
        c=self.c
        def check():
            row=dict(frame=self.f,order="")
            tr.flow_metrics(c,[row])
            return row
        r=check()
        self.assertEqual((r["job_chain"],r["job_count"],r["morph_index"],r["apply_index"]),("ok",7,6,0))
        self.assertEqual((r["evaluation_flow"],r["prior_publish"]),("ok",1))
        saved=c.schedule
        c.schedule=c.schedule.copy()
        i=next(i for i,v in enumerate(saved) if v[:1]==(self.f,) and v[3:5]==("CrossFrame","enter") and v[5])
        a=saved[i]
        c.schedule[i]=(*a[:5],a[5]+1,*a[6:])
        self.assertEqual(check()["job_chain"],"dependency")
        c.schedule=saved
        c.natives=c.natives.copy()
        i=next(i for i,v in enumerate(c.natives) if v[0]==self.f and v[6]=="Animator.MorphStream")
        a=c.natives[i]
        c.natives[i]=(*a[:3],a[3]+1,*a[4:])
        self.assertEqual(check()["evaluation_flow"],"incomplete")
        c=self.clips[0]
        rows=tr.analyze(c)
        self.assertEqual(sum((r["job_count"],r["apply_index"])==(8,8) for r in rows),89)

    def test_synthetic_control_on_recorded_job_sequence(self):
        # Original timings and handles only. Values for non-arm slots
        # were not recorded by the old build. Construct them in memory.
        import math
        c=copy(self.clips[0])
        c.rows=c.rows.copy()
        rows=tr.analyze(c)
        enter=next(s for s in c.schedule if s[3:5]==("Apply","enter"))
        f,g,run=enter[:3]
        pub=c.pubs[g,run]
        v=next(r for r in c.readers.values() if r.frame==f+1)
        before=next(r for r in c.readers.values() if r.frame==f)
        stage=tr.only(c.frames[f+1],"SMC.CompleteJob.after")
        def entry(name,*fields):
            return [name,c.cid,*map(str,fields)]
        def header(r):
            return entry("control-list",r.frame,g,r.start,r.key,91,"90,0,0,0,1,0,0,0")
        def sample(r,x):
            u=math.radians(x/2)
            return entry("control-stream",r.frame,g,r.start,r.key,55,3,164,2,.5,1,1,"0,0,0","1,1,1",
                         f"{math.sin(u)},0,0,{math.cos(u)}","0,0,0,1",
                         f"{math.sin(u/2)},0,0,{math.cos(u/2)}","0,0,0,1")
        c.rows["control-list"]=[header(before),header(v)]
        c.rows["control-stream"]=[sample(before,4),sample(v,10)]
        c.rows["control-apply"]=[entry("control-apply",f,g,run,enter[7],v.key,enter[10],enter[8],.5)]
        pose=entry("control-pose",f+1,g,run,v.key,v.start,pub.tick,stage.start,3,0,"0,0,0","10,0,0","1,1,1")
        c.rows["control-pose"]=[pose]
        def match(): return tr.control_metrics(c,rows)[1]
        m=match()
        self.assertEqual((m["issue"],m["previous_apply"],m["changed_input"]),("",1,1))
        self.assertEqual((rows[1]["control_blend"],rows[1]["control_changed"],rows[1]["control_distinct"]),(1,1,1))
        for i,bad,reason in [(7,"0","no-unique-completed-pose"),(9,"55","no-unique-completed-pose"),
                             (8,str(stage.tick-1),"completion-order"),(12,"-10,0,0","rotation"),
                             (10,"1","trs-mismatch"),(11,".2,0,0","trs-mismatch")]:
            orig=pose[i]
            pose[i]=bad
            self.assertEqual(match()["issue"],reason)
            pose[i]=orig
        c.rows["control-apply"][0][9]="0.7"
        self.assertEqual(match()["issue"],"weight")

    def test_actual_pack_and_post_srp(self):
        self.assertEqual(len(self.clips),3)
        for c in self.clips:
            self.assertTrue(c.healthy)
            rows=tr.analyze(c)
            self.assertEqual(len(rows),120)
            self.assertEqual(len(c.pubs),120)
            self.assertEqual(sum(bool(p.completions) for p in c.pubs.values()),119)
            for r in rows:
                self.assertFalse(r["earliest_ready"] or r["earliest"] or r["compared"])
                self.assertEqual(r["issue"],tr.R+"/hierarchy-busy")
                self.assertEqual((r["skin_count"],r["skin_edges"],r["skin_pass"]),(2,6,1))
                self.assertEqual((r["return_equal"],r["returned_before_exit"]),(1,1))
                self.assertEqual(r["earliest_disjoint"],tr.B)
                self.assertEqual(r["last_disjoint"],"Loop.UpdateAllRenderers.before")
                self.assertEqual(r["restore_after_pack"],"Loop.FinishFrameRendering.after")
                self.assertLess(r["skin_angle"],.00002)
                self.assertGreater(r["dispatch_lead_us"],0)
                self.assertFalse(r["fence_by_biped"] or r["fence_by_srp"])

    def test_busy_requires_record(self):
        self.c.busy.pop(self.srp.seq)
        self.assertEqual(self.measure()["disjoint_issue"],"missing-pose")
        pub=self.c.pubs[self.bp.gen,self.bp.run]
        self.c.busy[self.srp.seq]=(pub.group,pub.kind)
        self.assertEqual(self.measure()["disjoint_issue"],"shared-dependency")
        self.assertEqual(self.measure()["skin_pass"],1)

    def test_missing_pose_or_gap(self):
        pipeline=tr.only(self.pts,"HG.PipelineUpdate.after")
        pipeline.pose=pipeline.pose.copy()
        pipeline.pose.pop(tr.ARM[2])
        self.assertEqual(self.measure()["disjoint_issue"],"missing-pose")
        self.pts.remove(pipeline)
        self.assertEqual(self.measure()["disjoint_issue"],"loop-sequence")

    def test_ancestor_partial_and_known_slot(self):
        key=self.bp.gen,self.bp.revision
        data=self.c.maps[key]
        for i,value in ((3,1),(2,90),(7,42),(4,92),(5,0)):
            self.c.maps[key]=(*data[:i],value,*data[i+1:])
            self.assertEqual(self.measure()["disjoint_issue"],"write-set")

    def test_same_value_store_including_after_camera(self):
        for t in (self.bp.stop+1,self.srp.stop+1,self.end.tick-1):
            self.c.stores=[*self.clips[1].stores,tr.Store(self.f,self.bp.gen,self.bp.run,self.bp.tid,
                t,t,0xdaa4e,2,2,0,(0,0,0,1))]
            row=self.measure()
            self.assertEqual(row["disjoint_issue"],"scene-store")
            self.assertEqual(row["skin_pass"],1)
            self.assertFalse(row["restore_after_pack"])

    def test_rescheduled_or_unreadable_return(self):
        q=self.bp
        self.c.schedule=self.c.schedule+[(self.f,q.gen,q.run+1,"Apply","enter",0,0,q.stop+1,1,1,1)]
        self.assertEqual(self.measure()["disjoint_issue"],"rescheduled")
        tr.only(self.pts,tr.A).note="hierarchy-busy"
        row=self.measure()
        self.assertEqual(row["disjoint_issue"],"camera-return")
        self.assertEqual(row["skin_pass"],1)
        self.assertFalse(row["return_compared"] or row["restore_after_pack"])

    def test_matrix_corruption(self):
        self.c.matrices=self.c.matrices.copy()
        key=next(k for k in self.c.matrices if k[0]==self.f and k[-1]==1)
        self.c.matrices[key]=self.c.matrices[key].copy()
        self.c.matrices[key][0,3]+=.1
        row=self.measure()
        self.assertEqual((row["return_equal"],row["skin_pass"]),(1,0))
        self.assertEqual(row["disjoint_issue"],"matrices")

