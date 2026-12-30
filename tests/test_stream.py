from copy import copy, deepcopy
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import ArmStream as stream
import ArmTest
import TraceReport as tr


folder=Path(__file__).resolve().parents[1]/"bin"
fixture=folder/"fixture"
tracked=[max(fixture.glob(f"F8-*-{i}.log"),key=lambda p:p.stat().st_mtime_ns,default=None)
         for i in (94,95,96,97,99)]
paths=[max(fixture.glob(f"F8-*-{i}.log"),key=lambda p:p.stat().st_mtime_ns,default=None)
       for i in (90,91,92)]


@unittest.skipUnless((folder/"channel.exe").exists(),"build the C++ reader with tests/arm.bat")
class Channel(unittest.TestCase):
    def test_invalid_packet_never_reaches_the_slot(self):
        publisher=stream.Publisher()
        publisher.slot=bytearray(72)
        publisher.session=12
        with patch.object(stream,"clock_ms",return_value=1000):
            for idx,value in ((0,2),(5,0),(6,-.1),(7,1.1),(8,-1),(8,1.01),(5,float('nan'))):
                raw=list(stream.reach_demo(.35))
                raw[idx]=value
                with self.assertRaises(ValueError):
                    publisher.write(stream.PACKET.pack(b"AMR1",12,1,1000,*raw))
                self.assertEqual((publisher.sequence,publisher.slot),(0,bytes(72)))
            publisher.send(None,1000)
            self.assertEqual(publisher.sequence,1)

    def test_finish_requires_the_final_record(self):
        publisher=stream.Publisher()
        publisher.pid,publisher.capture=24,9
        with tempfile.TemporaryDirectory() as d,patch.object(ArmTest,"ROOT",Path(d)):
            path=Path(d)/"F8-20261226-120000-24-9.log"
            path.write_bytes(b"[ActionMod Skeleton] end|9|")
            self.assertFalse(publisher.finished())
            with path.open("ab") as f: f.write(b"320|done\n")
            self.assertTrue(publisher.finished())

    def test_shared_page(self):
        pid,serial=os.getpid(),time.monotonic_ns()
        publisher=stream.Publisher()
        publisher.open(pid,serial,1)
        self.addCleanup(publisher.close)
        with subprocess.Popen([str(folder/"channel.exe")],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as proc:
            print(pid,serial,file=proc.stdin,flush=True)
            def read():
                print("r",file=proc.stdin,flush=True)
                return proc.stdout.readline().strip()
            self.assertEqual(read(),"skip")
            now=stream.clock_ms()
            sample=stream.PACKET.pack(b"AMR1",serial,1,now,*stream.demo(.4))
            publisher.write(sample)
            self.assertEqual(read(),f"1 {now} 0.95")
            for tag in (0,3,4): # empty, in progress and inconsistent
                publisher.slot[:8]=struct.pack("<Q",tag)
                self.assertEqual(read(),"skip")
            with self.assertRaises(ValueError): publisher.write(sample)
            with self.assertRaises(ValueError): publisher.send(None,now-126)
            now=stream.clock_ms()
            publisher.send(None,now)
            self.assertEqual(read(),f"2 {now} 0")
            publisher.close()
            # Closing the producer preserves the old timestamp, never a fresh sample.
            self.assertEqual(read(),f"2 {now} 0")
            print("q",file=proc.stdin,flush=True)
            self.assertEqual(proc.wait(timeout=4),0)


@unittest.skipUnless(all(tracked),"build the 0.0.17 fixtures")
class ShoulderStream(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.light,cls.ready,cls.full,cls.drop,cls.loss=tr.read_logs(tracked)[0]

    def test_trajectory_and_withdrawals(self):
        for c,n,seq,age in [(self.full,72,36,16),(self.drop,52,18,112),(self.loss,42,20,16)]:
            result=ArmTest.inspect(c)
            self.assertEqual(result["stream"],"AMR2")
            self.assertEqual(result["clip_space"],"shoulder")
            self.assertEqual((result["applied"],result["fresh_sequences"],result["max_age_ms"]),(n,seq,age))
            self.assertEqual(result["withdrawn"],n<72)
            self.assertEqual(set(c.ik_apply),set(c.ik_undo))
            self.assertLess(result["max_measured_target_error"],.000002)
            self.assertLess(result["max_weighted_error"],.000002)
            if n<72:
                self.assertEqual(max(c.ik_apply),c.start+15+n)
                self.assertTrue(all(k[11]=="1" for k in c.rows["ik-control"][16+n:]))

    @patch("ArmSession.foreground")
    @patch.object(ArmTest,"activation",return_value=("0.0.17",123,2))
    def test_only_verified_full_reach_arms_the_large_channel(self,activation,focus):
        with tempfile.TemporaryDirectory() as d,patch.object(ArmTest,"ROOT",Path(d)),patch("builtins.print"):
            for c in (self.light,self.loss,self.drop):
                with patch.object(ArmTest,"session",return_value=c),self.assertRaisesRegex(ValueError,"full-weight"):
                    with stream.Publisher(shoulder=True): pass
            self.assertFalse((Path(d)/"IK.request").exists())
            with patch.object(ArmTest,"session",return_value=self.ready),stream.Publisher(shoulder=True) as sender:
                self.assertTrue((Path(d)/"IK.request").read_text().endswith("\nAMR2\n"))
                sender.write(stream.PACKET.pack(b"AMR1",sender.session,1,stream.clock_ms(),*stream.reach_demo(.25)))
            focus.assert_called_once_with(123,0)

    def test_stream_foreground_is_checked_before_slot_or_request(self):
        with tempfile.TemporaryDirectory() as d,patch.object(ArmTest,"ROOT",Path(d)),patch("builtins.print"), \
             patch.object(ArmTest,"activation",return_value=("0.0.17",123,2)), \
             patch.object(ArmTest,"session",return_value=self.ready), \
             patch("ArmSession.foreground",side_effect=RuntimeError("lost focus")), \
             patch.object(stream.Publisher,"open") as opened:
            with self.assertRaisesRegex(RuntimeError,"lost focus"):
                with stream.Publisher(shoulder=True): pass
            opened.assert_not_called()
            self.assertEqual(list(Path(d).iterdir()),[])

    def test_mismatched_tracking_payload(self):
        for kind in ("stream","limb","version"):
            c=copy(self.full)
            c.rows=self.full.rows.copy()
            if kind=="stream": c.rows["pose-source"]=[["pose-source",c.cid,"AMR1"]]
            if kind=="limb":
                c.rows["pose-input"]=deepcopy(self.full.rows["pose-input"])
                for j in (42,43): c.rows["pose-input"][j][9]="0,1,0"
            if kind=="version": c.version="0.0.16"
            with self.assertRaises(ValueError): ArmTest.inspect(c)


@unittest.skipUnless(all(paths),"run test.bat for simulated streaming trials")
class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clips,_=tr.read_logs(paths)

    def test_stream_and_drop(self):
        _,c,drop=self.clips
        result=ArmTest.inspect(c)
        self.assertEqual((result["applied"],result["fresh_sequences"],result["max_age_ms"]),(72,36,16))
        self.assertGreater(result["min_cosine"],.9999)
        out=ArmTest.inspect(drop)
        self.assertEqual((out["applied"],out["fresh_sequences"],out["max_age_ms"]),(52,18,112))
        self.assertTrue(out["withdrawn"])
        self.assertEqual(max(drop.ik_undo),drop.start+67)
        self.assertTrue(all(int(r[11])==1 for r in drop.rows["ik-control"][58:]))
        self.assertGreater(int(drop.rows["pose-input"][-1][5]),int(drop.rows["pose-input"][58][5]))

    def test_pose_corruption(self):
        original=self.clips[1]
        for i,v in ((5,"12"),(6,"1"),(7,"0"),(8,"1,0,0")):
            c=copy(original)
            c.rows=original.rows.copy()
            c.rows["pose-input"]=deepcopy(original.rows["pose-input"])
            c.rows["pose-input"][40][i]=v
            with self.assertRaises(ValueError): ArmTest.inspect(c)

    @patch("ArmSession.foreground")
    @patch.object(ArmTest,"activation",return_value=("0.0.15",1,1))
    def test_publish_requires_body(self,activation,focus):
        body=self.clips[0]
        with tempfile.TemporaryDirectory() as d,patch.object(ArmTest,"ROOT",Path(d)),patch("builtins.print"):
            with patch.object(ArmTest,"session",return_value=body),stream.Publisher() as publisher:
                self.assertEqual((Path(d)/"IK.request").read_text(),f"3 {publisher.session}\nAMR1\n")
            with patch.object(ArmTest,"session",return_value=body):
                with self.assertRaisesRegex(ValueError,"already submitted"):
                    with stream.Publisher(): pass
            prior=tr.read_logs([max(fixture.glob("F8-*-83.log"),key=lambda p:p.stat().st_mtime_ns)])[0][0]
            with patch.object(ArmTest,"session",return_value=prior):
                with self.assertRaisesRegex(ValueError,"body-space"):
                    with stream.Publisher(): pass
