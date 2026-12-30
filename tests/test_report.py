"""Synthetic scenarios have no bearing on actual game evidence."""
import unittest
from pathlib import Path
import numpy as np
import TraceReport as tr

BASE=["begin|1|2|10|1000000","version|1|0.0.9|ga|up|passive-trs",
      "master|1|10|3|101|update-out|1|500|7|1|90",
      "fence-publish|1|10|3|101|500|7|100|9"]
FENCE="fence-done|1|10|3|101|10|Engine.CrossFrameComplete|22|100|108|110|500|7|1"
CAM=["BipedIK.before",tr.B,tr.R,tr.A]


def make(names=CAM, extra=(), omit=None, changed=-1, reverse=-1, switched=-1, bad_tid=-1, dropped=0):
    rows=BASE.copy()
    for n,name in enumerate(names,1):
        gen=3 if n!=switched else 4
        tick=200+n*100 if n!=reverse else 205
        tid=9 if n!=bad_tid else 19
        key=f"1|10|{n}|{gen}"
        rows.extend([f"stage|{key}|{tid}|{tick}|{name}|pose",f"sample|{key}|{tick+2}|{tick+4}|101|1",
                     f"basis|{key}|0,0,0,1|1,2,3,4|0,1,2,3"])
        for i,role in enumerate(tr.ARM):
            if (n,i)==omit:continue
            q="0,0,0,-1" if n%2 else "0,0,0,1"
            if n==changed and i==1: q="0,0,0.70710678,0.70710678"
            rows.append(f"pose|{key}|{role}|1,0,0|{q}|{i},0,0|1,1,1")
    return tr.Capture("synthetic",rows+list(extra)+[f"trace-status|1|{dropped}|0|0|0|1|{len(names)}",
          "capture-status|1|complete|0","end|1|11"])


class Synthetic(unittest.TestCase):
    def test_complete_same_group(self):
        c=make(extra=[FENCE])
        self.assertTrue(c.healthy)
        self.assertEqual(tr.analyze(c)[0]["fence_by_biped"],1)
        self.assertEqual(c.fences,{"same-frame":1})

    def test_wrong_group_type_generation(self):
        for s in ["|501|7|1","|500|8|1","|500|7|0"]:
            c=make(extra=[FENCE.replace("|500|7|1",s)])
            self.assertFalse(c.healthy)
            self.assertFalse(c.confirmed_at(c.points[2]))
        self.assertFalse(make(extra=[FENCE.replace("|3|101|","|4|101|")]).fences["same-frame"])

    def test_republished(self):
        c=make(extra=[FENCE,"fence-publish|1|10|3|102|500|7|109|9"])
        self.assertEqual(c.fences["superseded"],1)
        self.assertFalse(tr.analyze(c)[0]["fence_by_srp"])

    def test_return_after_biped(self):
        c=make(extra=[FENCE.replace("|110|","|495|")])
        m=tr.analyze(c)[0]
        self.assertEqual((m["fence_by_biped"],m["fence_by_srp"]),(0,1))

    def test_cross_frame_cannot_backfill(self):
        c=make(extra=[FENCE.replace("done|1|10","done|1|11")])
        self.assertEqual(c.fences["cross-frame"],1)
        self.assertFalse(tr.analyze(c)[0]["fence_by_srp"])

    def test_new_schedule(self):
        c=make(extra=[FENCE,"schedule|1|10|3|102|Apply|enter|500|7|395|1|1|1"])
        self.assertFalse(c.confirmed_at(c.points[2]))

    def test_q_sign_and_multiple_cameras(self):
        self.assertLess(tr.angle((0,0,0,1.00025),(0,0,0,-1.0)),1e-5)
        m=tr.analyze(make(CAM+[tr.R,tr.A]))[0]
        self.assertEqual((m["world_equal"],m["cameras"]),(1,2))
        m=tr.analyze(make(CAM+[tr.R,tr.A],changed=6))[0]
        self.assertFalse(m["local_equal"])
        self.assertAlmostEqual(m["max_angle"],90,places=4)
        self.assertEqual(m["worst"],"RightUpperArm")

    def test_ambiguous_sequences(self):
        for c in (make(CAM+[tr.R]),make([*CAM[:2],tr.A,tr.R]),make(CAM+[tr.B]),make(switched=3),
                  make(reverse=3),make(bad_tid=4),make(omit=(2,2)),make(CAM+["BipedIK.after-suppressed"])):
            self.assertFalse(tr.analyze(c)[0]["compared"])
        self.assertFalse(make(dropped=1).healthy)

    def test_late_writer_and_early_return(self):
        row="writer|1|10|3|101|22|415|444|direct|2|2|2|2|420|440|0|0|0|0|0|0|0|0|0"
        early="writer|1|10|3|101|22|60|88|buffer|0|0|0|0|65|80|5|5|3|15|7|1|0|3|7"
        c=make(extra=[row,early])
        m=tr.analyze(c)[0]
        self.assertEqual((m["direct_mask"],m["buffer_mask"],m["world_equal"]),(2,0,1))
        self.assertEqual(c.writers[1].issued,7)
        self.assertLess(c.writers[1].end,c.pubs[3,101].tick)
        self.assertFalse(make(extra=[early.replace("|3|15|","|2|15|")]).healthy)

    def test_mesh_link(self):
        rows=["skin|1|10|3|4|29|490|20|15|c8e453"]
        def pack(m):return ",".join(map(str,m.flatten("F")))
        for i in range(4):
            bind=np.eye(4);bind[1,3]=i+.4
            m=np.eye(4)
            m[0,3]=i+301
            m[2,3]=35
            m[:3,:3]=tr.rotmatrix([0,0,.70710678,.70710678])
            m[0,3]=301
            m[1,3]=-80+i
            rows.extend([f"bind|1|10|3|0|20|{i}|"+pack(bind),f"skin-matrix|1|10|3|4|20|{i}|"+pack(m@bind)])
        c=make(extra=rows)
        self.assertEqual(tr.analyze(c)[0]["skin_pass"],1)
        c.matrices[10,3,4,20,2][0,3]+=.1
        self.assertFalse(tr.analyze(c)[0]["skin_pass"])
        c=make(extra=rows[:-1])
        self.assertFalse(tr.analyze(c)[0]["skin_pass"])

    def test_dropped_entry(self):
        c=make(extra=["stage|1|10|2|3|9|401|BipedIK.after|pose"])
        self.assertFalse(tr.analyze(c)[0]["compared"])

    def test_same_value_store_after_biped(self):
        c=make(extra=["scene-store|1|10|3|101|19|414|419|14cbf0e|4|2|0|0,0,0,1",
                      "scene-store|1|10|3|101|19|305|316|3f09a4|15|7|-1|0,0,0,1"])
        m=tr.analyze(c)[0]
        self.assertEqual((m["scene_mask"],m["scene_changed"],m["world_equal"]),(4,0,1))
        self.assertIn("Morph.Scene",m["post_biped_callers"])
        self.assertEqual(c.stores[1].source,"Animator.Bulk")


class RealCapture(unittest.TestCase):
    def test_legacy(self):
        directory=Path(__file__).resolve().parents[1]
        captures,dupes=tr.read_logs([directory/"dbgview.log",directory/"DESKTOP-NH4LPKQ.log"])
        self.assertEqual((len(captures),len(dupes)),(2,2))
        self.assertEqual(sum(len(tr.analyze(c)) for c in captures),240)
        self.assertEqual(sum(not c.ordered(f,False) for c in captures for f in c.frames),240)
        self.assertEqual(sum(r["compared"] for c in captures for r in tr.analyze(c)),0)
        self.assertIn(2787,captures[0].bad_frames)
        self.assertEqual(sum(p.name=="SMC.CompleteJob.after" and p.valid for c in captures for p in c.points.values()),239)


class SolverTrace(unittest.TestCase):
    def test_containment(self):
        items=["solver-state|1|10|3|1|1|14|1|0.5|0","limb|1|10|3|9|310|375|14|1|0.5|0",
               "scene-store|1|10|3|101|9|317|342|e3a41|2|2|-1|0,0,0,1|1",
               "scene-store|1|10|3|101|19|316|335|e3a41|4|2|-1|0,0,0,1|1",
               "scene-store|1|10|3|101|9|348|356|429ff4|8|1|0|1,0,0,0|0",
               "scene-store|1|10|3|101|9|380|387|daa4e|4|2|0|0,0,0,1|0"]
        c=make(extra=items)
        self.assertTrue(c.healthy)
        r=tr.analyze(c)[0]
        self.assertEqual((r['limb_rot'],r['biped_world_rot'],r['biped_rot'],r['biped_store']),(2,2,6,14))
        self.assertEqual((r['solver_mask'],r['limb_calls'],r['limb_wpos']),(14,1,.5))
        items[1]=items[1].replace("|375|14","|375|6")
        r=tr.analyze(make(extra=items))[0]
        self.assertEqual((r['limb_calls'],r['limb_partial'],r['limb_rot']),(0,1,0))
        items[0]=items[0].replace("|14|1","|15|1")
        self.assertFalse(make(extra=items).healthy)

    def test_native_fixture(self):
        root=Path(__file__).resolve().parents[1]/"bin"/"fixture"
        path=max(root.glob("F8-*-1.log"),key=lambda p:p.stat().st_mtime_ns,default=None)
        if not path: self.skipTest("Run test.bat for the native fixture")
        c=next(tr.segments([path]))
        self.assertEqual(c.rows["version"][0][-1],"offline-fixture")
        self.assertTrue(c.healthy,(c.bad,c.fences))
        rows=tr.analyze(c)
        self.assertEqual(len(rows),120)
        self.assertIn("OnUpdate",tr.summarize(c,rows))
        self.assertEqual(len(c.rows['preview']),120)
        for r in rows:
            f=r['frame']
            self.assertEqual(r["preview_issue"],"")
            self.assertLess(r["preview_fk_error"],2e-5)
            self.assertTrue(r['world_equal'] and r['skin_pass'] and r['fence_by_biped'])
            self.assertEqual((r['limb_calls'],r['limb_rot'],r['fix_rot']),(1,6 if f%2 else 0,0 if f%4 else 4))
            self.assertEqual(r['earliest_ready'],tr.B if f%5 else "HG.PipelineUpdate.before",f)
            self.assertEqual(r['restore_candidate'],"Loop.FrameComplete.after",f)
        p,ok,w,clamped,u,l,error=c.previews[500]
        self.assertEqual(w,0)
        c.previews[500]=(p,ok,w,clamped,(0,0,.70710678,.70710678),l,error)
        self.assertEqual(tr.preview_metrics(c,500)["preview_issue"],"residual")
        del c.goals[500]
        self.assertEqual(tr.preview_metrics(c,500)["preview_issue"],"missing-basis/goal")


class BufferLink(unittest.TestCase):
    def cases(self,scene=False,frame=10,source=7,overlap=False,duplicate=False,late=False,weight=.5):
        mode="Animator.MorphScene" if scene else "Animator.MorphStream"
        q="0,0,0.70710678,0.70710678"
        h="0,0,0.38268343,0.92387953"
        a=82 if overlap else 175
        b=a+20
        def reader(start,stop):
            stamp=f"1|{frame}|3|111|38|{start}"
            return [f"native|{stamp}|{stop}|{mode}|0",
                    f"buffer-consumer|{stamp}|{stop}|45|30|2|0|2|{mode}",
                    f"buffer-input|{stamp}|1|{source}|13|40|2|4|{weight}|{int(not scene)}|1|{int(scene)}|"
                    f"{q}|0,0,0,1|{h}|0,0,0,1"]
        extra=reader(a,b)+[FENCE,
              "schedule|1|10|3|101|Apply|enter|413|7|60|1|1|1",
              "schedule|1|10|3|101|Apply|return|500|7|85|1|1|1",
              "writer|1|10|3|101|32|70|89|buffer|0|0|0|0|75|86|30|30|4|2|2|1|0|4|2",
              "buffer-output|1|10|3|101|32|70|89|45|30|2|0.5|-1,13,-1,-1|-1,7,-1,-1",
              f"buffer-target|1|10|3|101|32|70|1|{q}"]
        if duplicate: extra+=reader(225,243)
        if late: extra+=["schedule|1|10|3|102|Apply|enter|533|7|125|1|1|1"]
        if scene: extra+=[f"scene-store|1|{frame}|3|111|38|180|189|14cc24a|2|7|1|{h}"]
        c=make(extra=extra)
        self.assertFalse(c.bad)
        return list(tr.links(c))

    def test_stream(self):
        r=self.cases(frame=11)[0]
        self.assertEqual((r["matched"],r["natural_return"],r["lag"]),(1,1,1))
        self.assertLess(r["nlerp_deg"],1.e-5)
        self.assertAlmostEqual(r["feedback_deg"],0)
        self.assertEqual(r["gap_us"],86)
    def test_scene(self):
        r=self.cases(scene=True)[0]
        self.assertEqual((r["matched"],r["scene_store"],r["lag"]),(1,1,0))
        self.assertLess(r["nlerp_deg"],1.e-5)
    def test_conflict(self):
        self.assertEqual(self.cases(weight=.4)[0]["reason"],"value-change")
        self.assertEqual(self.cases(source=8)[0]["reason"],"slot-change")
        self.assertEqual(self.cases(overlap=True)[0]["reason"],"writer-overlap")
        self.assertEqual(self.cases(duplicate=True)[1]["reason"],"no-earlier-output")
        self.assertEqual(self.cases(late=True)[0]["reason"],"newer-apply")


class SkinWindows(unittest.TestCase):
    stages=CAM[:2]+["HG.PipelineUpdate.before"]+CAM[2:]+["Loop.FrameComplete.before","Loop.FrameComplete.after"]

    def sample(self,extra=(),begin=730,pack=805,mapping=2,mask=15,omit=None,
               changed=-1,output=1,caller="c8e453",fence=FENCE):
        rows=["skin|1|10|3|11|61|785|27|15|"+caller,
              f"skin-path|1|10|3|11|27|{begin}|{pack}|812|{output}|{mask}|{mapping}|5,2,7,8",
              "write-set|1|10|3|1|19|19|2|19|1|2|3|4|5"]
        if fence: rows.append(fence)
        def data(m):return ",".join(map(str,m.flatten("F")))
        for i in range(4):
            b=np.eye(4);b[1,3]=10+i
            m=np.eye(4);m[0,3]=i
            rows.append(f"bind|1|10|3|0|27|{i}|"+data(b))
            if mapping: rows.append(f"skin-bind|1|10|3|11|27|{i}|"+data(b))
            rows.append(f"skin-matrix|1|10|3|11|27|{i}|"+data(m if caller=="1e256a" else m@b))
        rows.extend(extra)
        c=make(self.stages,rows,omit=omit,changed=changed)
        return tr.analyze(c)[0]

    def test_pack_and_restore(self):
        r=self.sample()
        self.assertEqual((r["earliest"],r["earliest_ready"],r["skin_pass"]),(tr.B,tr.B,1))
        self.assertEqual(r["restore_candidate"],"Loop.FrameComplete.after")
        self.assertEqual(r["to_skin_us"],326)
        r=self.sample(fence=None)
        self.assertEqual((r["earliest"],r["earliest_ready"]),(tr.B,""))

    def test_same_value_store_and_window_shift(self):
        r=self.sample(["scene-store|1|10|3|101|9|412|441|14cbf0e|2|2|0|0,0,0,1"])
        self.assertEqual((r["world_equal"],r["skin_pass"],r["window_issue"]),(1,1,"scene-store"))
        self.assertEqual(r["earliest_ready"],self.stages[2])
        r=self.sample(["scene-store|1|10|3|101|9|412|500|14cbf0e|2|2|0|0,0,0,1"])
        self.assertEqual(r["earliest"],tr.R)  # reject tied HG boundary, keep the later camera
        r=self.sample(["scene-store|1|10|3|101|9|726|733|3f09a4|15|7|-1|0,0,0,1"])
        self.assertEqual((r["scene_mask"],r["post_ik_scene"],r["earliest"]),(0,15,""))
        r=self.sample(["scene-store|1|10|3|101|9|817|820|3f09a4|15|7|-1|0,0,0,1"])
        self.assertEqual((r["earliest"],r["restore_candidate"]),(tr.B,""))

    def test_job_entry_not_matrix_callback(self):
        r=self.sample(begin=389)
        self.assertEqual((r["skin_pass"],r["window_issue"],r["earliest"]),(1,"batch-before-Biped",""))
        r=self.sample(begin=403)
        self.assertEqual(r["window_issue"],"batch-started")
        self.assertFalse(r["earliest"])
        self.assertFalse(self.sample(begin=0)["earliest"])

    def test_branch_conflict_and_incomplete_pack(self):
        for r in (self.sample(mapping=3),self.sample(pack=0,output=0,mask=0),
                  self.sample(pack=920),self.sample(mask=7),self.sample(caller="c8e66c",mapping=0)):
            self.assertFalse(r["earliest"])
        r=self.sample(caller="1e256a",mapping=0,begin=0)
        self.assertEqual((r["earliest"],r["skin_pass"]),("",1))

    def test_later_stage_does_not_require_biped_sample(self):
        r=self.sample(omit=(2,1))
        self.assertEqual((r["compared"],r["earliest"]),(0,self.stages[2]))
        r=self.sample(changed=3)
        self.assertEqual((r["world_equal"],r["stable_interval"],r["earliest"]),(1,0,tr.R))
        r=self.sample(["schedule|1|10|3|102|Apply|enter|500|7|551|1|1|1"])
        self.assertEqual((r["earliest"],r["earliest_ready"]),(tr.B,""))
        r=self.sample(fence=FENCE.replace("|110|","|457|"))
        self.assertEqual((r["earliest"],r["earliest_ready"]),(tr.B,self.stages[2]))

