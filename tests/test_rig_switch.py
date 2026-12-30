"""Recorded 0.0.16 late skin gather and independent weapon reparenting."""
from copy import copy
from pathlib import Path
import unittest

import RigSwitch as rs
import TraceReport as tr


folder=Path(__file__).resolve().parents[1]/"captures"
paths=[folder/f"F8-20261226-{time}-31868-{i}.log" for i,time in
       enumerate(("195802","195831","195855"),10)]


@unittest.skipUnless(all(p.exists() for p in paths),"local 0.0.16 switch traces unavailable")
class LatePack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.traces=list(tr.segments(paths))
        cls.events=list(rs.switches(cls.traces))

    def test_first_failure_before_weapon_detection(self):
        event=self.events[0]
        self.assertEqual((event["scope"],event["before"],event["after"]),("within",5200,5200))
        self.assertEqual((event["kind"],event["kept"],event["added"]),("weapon-attachments",569,185))
        self.assertEqual(sorted(n for _,n in event["new_branches"]),[14,57,57,57])
        self.assertEqual((event["stable"],event["verified"]),(29,29))
        self.assertEqual((event["whole_ik"],event["writes"]),("present","none logged"))
        trial=event["trial"]
        self.assertEqual(trial["stop"],"render-order")
        self.assertEqual(trial["frame_errors"],[(5162,"render-order"),(5163,"palette"),(5200,"generation")])
        self.assertEqual((trial["applied"],trial["undo_count"],trial["readback"],trial["verified_overlays"]),
                         (37,37,37,36))
        self.assertEqual(trial["last_apply"],5162)
        self.assertEqual(trial["late_pack_us"],[(5162,-109540,"f2f52",94.3),(5162,-111916,"f2f52",133.5)])
        self.assertFalse(event["baseline"])

    def test_camera_retained_but_late_pack_matches_baseline(self):
        c=self.traces[0]
        pts=c.frames[5162]
        applied=tr.only(pts,"IK.Applied")
        self.assertGreater(tr.delta(applied,tr.only(pts,tr.B)).world,.6)
        for name in (tr.A,"Loop.FinishFrameRendering.after"):
            self.assertTrue(tr.delta(applied,tr.only(pts,name)).same)
        frame=tr.camera_metrics(c,5162)
        self.assertEqual((frame["skin_pass"],frame["skin_edges"],frame["ik_verified"]),(1,6,0))
        self.assertEqual(frame["ik_issue"],"stage-order")
        later=tr.camera_metrics(c,5163)
        self.assertEqual((later["skin_pass"],later["skin_direct"],later["ik_attempt"]),(1,2,0))
        # The second result tagged 5162 was drained during Update.before 5163.
        raw=c.path.read_bytes()
        self.assertLess(raw.index(b"stage|10|5163|1664|"),raw.index(b"skin|10|5162|1|106|"))

    def test_failed_or_missing_undo_is_not_counted_as_readback(self):
        c=copy(self.traces[0])
        c.ik_undo=c.ik_undo.copy()
        undo=c.ik_undo[5162]
        c.ik_undo[5162]=(*undo[:4],2,0)
        self.assertEqual(rs.trial_summary(c)["readback"],36)
        del c.ik_undo[5162]
        self.assertEqual(rs.trial_summary(c)["readback"],36)

    def test_weapon_changes_parent_and_returns(self):
        self.assertEqual(len(self.events),3)
        for e,(old,new),stop in zip(self.events[1:],[(-136884,-111846),(-111846,-136884)],["game-thread","done"]):
            self.assertEqual((e["kind"],e["added"],e["removed"],e["changed"]),("weapon-reparent",0,0,1))
            self.assertEqual(e["reparented"],[(-136306,"wpn_funnel_0016(Clone)",old,new)])
            self.assertTrue(e["same_actor"] and e["same_arm"] and e["joints_kept"]==52)
            self.assertEqual((e["trial"]["stop"],e["whole_ik"],e["verified"]),(stop,"none logged",120))
            self.assertFalse(e["baseline"])


class FixOmission(unittest.TestCase):
    def test_forearm_near_the_reset_rotation_was_not_written(self):
        # Recover the reference separately in each run. This is evidence for
        # a possible tolerance check, never an exemption from the runtime gate.
        for pid,cid,f in ((29424,6,11898),(7664,11,6988),(31868,25,19524)):
            path=next(folder.glob(f"F8-*-{pid}-{cid}.log"),None)
            if not path: self.skipTest("local Fix observations unavailable")
            c=next(tr.segments([path]))
            self.assertNotIn(f,c.ik_apply)
            self.assertEqual(c.trial_frames[f][-1],"animation")
            references=[]
            for j in range(f-12,f+1):
                before,after=(tr.only(c.frames[j],k) for k in ("BipedIK.Fix.before","BipedIK.Fix.after"))
                self.assertTrue(before.valid and after.valid and before.gen==after.gen==c.trial_frames[f][0])
                writes=[s for s in c.stores if s.frame==j and s.gen==before.gen and s.caller==0xdaa4e
                        and s.tid==before.tid and before.tick<=s.start<=s.end<=after.tick]
                if j<f:
                    lower,=(s for s in writes if s.mask==4)
                    references.append(lower.q)
                    self.assertLess(tr.angle(lower.q,after.pose["RightLowerArm"][1]),1.e-5)
                else:
                    self.assertEqual({s.mask for s in writes},{2,8})
                    current=before.pose["RightLowerArm"][1]
                    self.assertEqual(current,after.pose["RightLowerArm"][1])
                    self.assertEqual(len(set(references)),1)
                    self.assertTrue(0.<tr.angle(current,references[0])<.16)
                    self.assertTrue(any(w.source=="Animator.Bulk" and w.mask==15 and w.start>after.tick
                                        for w in c.stores if w.frame==f))
