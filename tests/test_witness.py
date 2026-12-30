from copy import copy,deepcopy
import unittest

import numpy as np
import MorphWitness as mw

folder=mw.ROOT/"captures"
changing=folder/"F8-20261226-191659-29424-10.log"
absent=folder/"F8-20261226-192910-7664-1.log"
targets=[folder/f"F8-20261226-{stamp}-7664-{i}.log" for i,stamp in
         ((9,"193022"),(13,"193124"),(17,"193153"))]


class Witness(unittest.TestCase):
    def test_projection_is_independent_of_quaternion_sign(self):
        p=np.array([0.,0.,0.,1.])
        q=np.array([.6,0.,0.,.8])
        target=(.75*p+.25*q)/np.linalg.norm(.75*p+.25*q)
        self.assertAlmostEqual(mw.fit(p,-q,-target),.25)
        self.assertAlmostEqual(mw.fit(-p,q,target),.25)
        self.assertIsNone(mw.fit(p,-p,p))

    @unittest.skipUnless(changing.exists(),"need held-out changing-weight sample")
    def test_unique_source_and_weight(self):
        take=mw.tr.read_logs([changing])[0][0]
        rows=mw.witnesses(take)
        self.assertEqual([r["frame"] for r in rows],list(range(104214,104221)))
        self.assertEqual(len(set(mw.LABELS)),12)
        self.assertLess(max(r["weight_error"] for r in rows),1.05e-6)
        self.assertLess(max(r[mw.EXPECTED] for r in rows),6e-6)
        self.assertLess(max(r["rotation_matrix_frobenius"] for r in rows),1.4e-7)
        self.assertGreater(min(r["alternative_deg"] for r in rows),.06439)
        last=rows[-1]
        self.assertEqual((last["source"],last["avatar"],last["weight"]),(6,86,.0468406081))
        self.assertAlmostEqual(last["stream_to_apply_us"],835.6)
        self.assertAlmostEqual(last["input_f__apply_f_deg"],.18606869,places=7)

        # The central sample alone still fits. It is no longer a valid
        # three-frame control if the next original stream pose is absent.
        bad=copy(take)
        bad.rows=bad.rows.copy()
        bad.rows["control-stream"]=deepcopy(take.rows["control-stream"])
        next(v for v in bad.rows["control-stream"] if v[2]=="104221" and v[6]=="6")[11]="0"
        self.assertEqual([r["frame"] for r in mw.witnesses(bad)],list(range(104214,104220)))

    @unittest.skipUnless(absent.exists(),"need live missing-stream-pose sample")
    def test_valid_feedback_alone_is_not_a_witness(self):
        take=mw.tr.read_logs([absent])[0][0]
        self.assertTrue(take.healthy and take.rows["control-stream"])
        self.assertTrue(all(v[11:13]==["0","1"] for v in take.rows["control-stream"]))
        self.assertEqual(mw.witnesses(take),[])
        self.assertEqual(mw.target_witnesses(take),[])


@unittest.skipUnless(all(p.exists() for p in targets),"need live changing targets")
class TargetEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.takes,_=mw.tr.read_logs(targets)

    def test_change_and_timing(self):
        rows=[r for c in self.takes for r in mw.target_witnesses(c)]
        self.assertEqual((len(rows),sum(r["previous_payload"] for r in rows),
                          sum(r["two_sided"] for r in rows)),(44,40,25))
        self.assertFalse(any(mw.witnesses(c) for c in self.takes))
        r=next(r for r in rows if r["frame"]==5316 and r["source"]==6)
        self.assertEqual((r["previous_run"],r["current_run"],r["avatar"]),(990,991,86))
        self.assertLess(r["against_matched_deg"],6.e-6)
        self.assertAlmostEqual(r["against_previous_deg"],1.473066,places=5)
        self.assertAlmostEqual(r["against_next_deg"],1.177697,places=5)
        self.assertEqual([r["stream_to_"+name+"_us"] for name in
                          ("complete_enter","complete_return","pose","apply")],[855.9,869.,877.,912.])
        self.assertNotIn("blend_deg",r)

    def test_invalidate_neighbor_reader_list_or_schedule(self):
        base=self.takes[0]
        def result(c):
            return [r for r in mw.target_witnesses(c) if r["frame"]==5316 and r["source"]==6]
        bad=copy(base)
        bad.readers=base.readers.copy()
        bad.readers["duplicate"]=next(v for v in base.readers.values() if v.frame==5316)
        self.assertEqual(result(bad),[])
        for key,frame,field,value in (("control-apply",5316,5,"1"),("control-stream",5316,9,"2"),
                                     ("control-pose",5317,10,"1")):
            bad=copy(base)
            bad.rows=base.rows.copy()
            bad.rows[key]=deepcopy(base.rows[key])
            item=next(v for v in bad.rows[key] if int(v[2])==frame and
                      (key=="control-apply" or v[6 if key=="control-stream" else 9]=="6"))
            item[field]=value
            if key=="control-pose":
                r,=result(bad)
                self.assertEqual((r["two_sided"],r["next_payload"],r["against_next_deg"]),(0,0,None))
            else:
                self.assertEqual(result(bad),[])
