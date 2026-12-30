"""A failed render checkpoint must not conflate late skin data with a stuck arm."""
from copy import copy,deepcopy
import unittest

import RestoreAudit as check

path=check.ROOT/"captures"/"F8-20261226-195802-31868-10.log"


@unittest.skipUnless(path.exists(),"needs the interrupted AMK2 capture")
class RestoreAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c=check.tr.read_logs([path])[0][0]

    def setUp(self):
        self.clip=c=copy(self.c)
        c.ik_apply={5162:c.ik_apply[5162]}
        c.ik_undo={5162:c.ik_undo[5162]}
        c.trial_frames={5162:c.trial_frames[5162]}
        c.frames=c.frames.copy()
        for f in (5162,5163): c.frames[f]=deepcopy(c.frames[f])

    def test_verified_undo_and_failed_render(self):
        rows=check.audit(self.c)
        self.assertEqual(len(rows),74)
        self.assertTrue(all(r["restored"] and r["next_update"]==r["next_fix"]=="baseline" for r in rows))
        self.assertEqual(sum(r["overlay_verified"] for r in rows),72)
        for r in rows[-2:]:
            self.assertEqual((r["frame"],r["trial_frame"],r["overlay_verified"]),(5162,"render-order",0))
            self.assertEqual((r["callers"],r["live_bind_meshes"],r["after_undo_meshes"]),("f2f52",0,2))
            self.assertEqual((r["first_sample_minus_undo_us"],r["last_sample_minus_undo_us"]),(92.,132.4))
            self.assertLess(r["skin_base_deg"],.000007)
            self.assertGreater(r["skin_overlay_deg"],62.)

    def test_one_retained_joint(self):
        pts=self.clip.frames[5162]
        name=check.tr.ARM[1]
        check.tr.only(pts,"IK.Restored").pose[name]=check.tr.only(pts,"IK.Applied").pose[name]
        upper,lower=check.audit(self.clip)
        self.assertEqual((upper["restored"],upper["issue"],lower["restored"]),(0,"restore-readback",1))

    def test_next_frame_cannot_override_prior_evidence(self):
        name=check.tr.ARM[2]
        p=check.tr.only(self.clip.frames[5163],"BipedIK.Fix.before")
        p.pose[name]=check.tr.only(self.clip.frames[5162],"IK.Applied").pose[name]
        upper,lower=check.audit(self.clip)
        self.assertEqual((upper["next_fix"],lower["next_fix"],lower["restored"]),("baseline","overlay",1))
        p.gen+=1
        self.assertEqual(check.audit(self.clip)[1]["next_fix"],"generation-change")

    def test_absent_and_out_of_order_operation(self):
        c=self.clip
        undo=c.ik_undo.pop(5162)
        self.assertTrue(all(r["issue"]=="missing-operation" for r in check.audit(c)))
        c.ik_undo[5162]=undo[:2]+(1,2)+undo[4:]
        self.assertTrue(all(r["issue"]=="stage-order" for r in check.audit(c)))
        c.ik_undo[5162]=undo
        c.stores=[s for s in c.stores if not undo[2]<=s.start<=undo[3]]
        self.assertTrue(all(r["issue"]=="store-count" for r in check.audit(c)))
