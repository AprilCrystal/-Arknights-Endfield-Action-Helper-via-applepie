from copy import copy
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

import RigSwitch as rs


root=Path(__file__).resolve().parents[1]


class Switch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old,cls.later=rs.tr.segments([root/"dbgview.log"])

    def test_setmain_and_capture_gap(self):
        events=list(rs.switches([self.old,self.later]))
        self.assertEqual([e["scope"] for e in events],["within"]*3+["between"])
        self.assertEqual([e["paired"] for e in events],[True]*3+[False])
        self.assertEqual([e["after"] for e in events],[2736,2794,2810,3549])
        self.assertEqual([e["nodes"] for e in events],[649,569,521,651])
        self.assertEqual([e["stable"] for e in events],[56,15,11,120])
        self.assertTrue(all(e["resolved"] and not e["baseline"] and not e["issues"] for e in events))
        self.assertTrue(all(e["writes"]=="unobserved" for e in events))

    def test_cross_process_is_not_a_switch(self):
        later=copy(self.later)
        later.path=Path("F8-20261226-181816-42-2.log")
        self.assertEqual(len(list(rs.switches([self.old,later]))),3)
        later.path=self.old.path
        later.epoch+=1
        self.assertEqual(len(list(rs.switches([self.old,later]))),3)

    def test_fast_scan_keeps_switch_and_preceding_trace(self):
        paths=[Path(f"F8-20261226-12340{i}-1-{i}.log") for i in range(1,6)]
        def actor(g):
            return f"[ActionMod Skeleton] actor|1|{g}|capture-start|{g}|2|3|4|sample\n".encode()
        logs=[actor(1),actor(1),actor(2),actor(2),actor(2)+actor(3)]
        with patch.object(Path,"read_bytes",side_effect=logs):
            self.assertEqual(rs.candidates(paths),[paths[1],paths[2],paths[4]])

    def test_wrong_generation_and_stale_write(self):
        c=copy(self.old)
        c.rows=c.rows.copy()
        c.rows["map"]=[r for r in c.rows["map"] if not (r[2]=="2" and r[3]=="RightHand")]
        c.rows["trial-end"]=[["trial-end",c.cid,"0","119","0","0","0","1","123","done"]]
        before=next(p for p in c.points.values() if p.name=="SetMainCharacter.before")
        c.ik_apply={before.frame:(before.gen,4,before.tick+1,before.tick+2,6,0)}
        event=next(rs.switches([c]))
        self.assertFalse(event["resolved"])
        self.assertEqual(event["writes"],"unexpected")
        self.assertIn("mixed capture offered receipt",event["issues"])

    def test_pre_switch_write_is_not_carried_over(self):
        c=copy(self.old)
        before=next(p for p in c.points.values() if p.name=="SetMainCharacter.before")
        c.ik_apply={before.frame-1:(before.gen,4,before.tick-2,before.tick-1,6,0)}
        self.assertFalse(next(rs.switches([c]))["issues"])
        c.ik_undo={before.frame:(before.gen+1,4,before.tick+1,before.tick+2,0,0)}
        self.assertEqual(next(rs.switches([c]))["writes"],"unexpected")

    def test_native_chain(self):
        path=next((root/"captures").glob("F8-*-29424-1.log"),None)
        if not path: self.skipTest("no local live capture")
        c=next(rs.tr.segments([path]))
        # Introduce a mock pre-switch generation using a separate recorded tree.
        previous=self.old.rows["actor"][-1]
        for key in ("actor","bone","human","tree-status","map"):
            c.rows[key]=[[r[0],c.cid,"0",*r[3:]] for r in self.old.rows[key] if r[2]==previous[2]]+c.rows[key]
        p=c.points[1]
        a=rs.tr.Point(c.start,-1,0,p.tid,p.tick-2,"SetMainCharacter.before","unresolved")
        b=rs.tr.Point(c.start,0,1,p.tid,p.tick-1,"SetMainCharacter.after","unresolved")
        c.points={-1:a,0:b,**c.points}
        c.frames[c.start]=[a,b,*c.frames[c.start]]
        event=next(rs.switches([c]))
        self.assertEqual(event["native"],(359,360,361,366))
        self.assertTrue(event["resolved"])
        self.assertEqual((event["stable"],event["verified"]),(119,119))
        self.assertEqual(event["writes"],"none logged")
        self.assertIn("mixed capture offered receipt",event["issues"])

    def test_weapon_attachments_discovered_on_first_update(self):
        paths=[next((root/"captures").glob(f"F8-*-7664-{n}.log"),None) for n in (32,33)]
        if not all(paths): self.skipTest("local weapon change traces unavailable")
        self.assertEqual(rs.candidates(paths),paths)
        self.assertEqual(rs.candidates([paths[-1]]),paths)
        clips=list(rs.tr.segments(paths))
        event,=rs.switches(clips)
        self.assertEqual((event["scope"],event["before"],event["after"]),("between",52177,69755))
        self.assertEqual((event["prior_nodes"],event["nodes"]),(569,754))
        self.assertEqual((event["kept"],event["changed"],event["added"],event["removed"]),(569,0,185,0))
        self.assertEqual(event["kind"],"weapon-attachments")
        self.assertEqual(sorted(n for _,n in event["new_branches"]),[14,28,29,57,57])
        self.assertTrue(event["same_actor"] and event["same_uid"] and event["same_arm"])
        self.assertEqual((event["joints_kept"],event["joints"]),(52,52))
        self.assertEqual((event["verified"],event["whole_ik"],event["writes"]),(120,"none logged","none logged"))
        self.assertEqual(event["issues"],["mixed capture offered receipt"])
        self.assertFalse(event["baseline"])
        records=rs.RigMap.export(clips)["observations"]
        self.assertEqual([v["generation"] for v in records],[1,2])
        self.assertEqual([v["model"] for v in records],["chr_0032_lizhiyan"]*2)

    def test_same_uid_changed_hand_is_not_an_attachment(self):
        old,_,ids=rs.chain(self.old,self.old.rows["actor"][0])
        altered={**ids,"RightHand":99887766}
        new=replace(old,instances=tuple(altered["RightHand"] if x==ids["RightHand"] else x
                                        for x in old.instances))
        change=rs.compare(old,new,ids,altered)
        self.assertEqual(change["kind"],"joint-replacement")
        self.assertEqual((change["added"],change["removed"],change["joints_kept"]),(1,1,51))
