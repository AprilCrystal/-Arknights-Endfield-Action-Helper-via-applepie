from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch

import numpy as np

import ArmMotion as motion
import ArmStudio as studio
import StudioClip as sc
import TraceReport as tr


class Editor(unittest.TestCase):
    def setUp(self):
        self.obj = {"space":"body","keys":[
            {"frame":0,"offset":[.01,0,0],"gain":.6},
            {"frame":40,"offset":[.01,.02,0],"gain":1.},
            {"frame":71,"offset":[.01,.01,0],"gain":.8}]}

    def test_smoothstep_and_constraints(self):
        o = self.obj
        self.assertEqual(sc.insert(o,10),1)
        self.assertEqual(o["keys"][1],dict(frame=10,offset=[.01,.003125,0],gain=.662))
        self.assertEqual(sc.insert(o,10),1)
        self.assertEqual(sc.move(o,1,55),39)
        self.assertEqual(sc.move(o,1,-5),1)
        self.assertEqual(sc.move(o,0,11),0)
        self.assertEqual(sc.move(o,3,6),71)
        self.assertEqual(sc.delete(o,1),1)
        self.assertEqual([k["frame"] for k in o["keys"]],[0,40,71])
        for i in (0,2):
            with self.assertRaises(ValueError): sc.delete(o,i)
        for i in range(1,10): sc.insert(o,i)
        self.assertEqual(sc.insert(o,9),9)
        with self.assertRaises(ValueError): sc.insert(o,10)

    def test_validated_save_never_overwrites(self):
        o = self.obj
        del o["keys"][1]["gain"]
        with TemporaryDirectory() as directory:
            dest = Path(directory)/"new.json"
            sc.save(o,dest)
            original = dest.read_bytes()
            loaded = sc.load(dest)
            self.assertEqual(loaded["keys"][1]["gain"],1.)
            self.assertEqual(motion.compile_keys(o),motion.compile_keys(loaded))
            with self.assertRaises(FileExistsError): sc.save(o,dest)
            self.assertEqual(dest.read_bytes(),original)
            o["keys"][0]["offset"] = [0,0,0]
            other = dest.with_name("invalid.json")
            with self.assertRaises(ValueError): sc.save(o,other)
            self.assertFalse(other.exists())

    def test_anatomical_editor_guards(self):
        obj = sc.load(studio.ACTIONS/"hello.json")
        self.assertEqual(obj["space"],"shoulder")
        self.assertTrue(motion.compile_keys(obj)[1].startswith(b"AMK2 1 "))
        self.assertEqual(studio.warning("shoulder",studio.sample_all(obj)),"")
        obj["keys"][1]["offset"] = [.91,.74,.65]
        self.assertTrue(studio.warning("shoulder",studio.sample_all(obj)))
        obj["keys"][1]["offset"] = [.2,.1,.5]
        with self.assertRaises(ValueError): sc.normalized(obj)
        self.assertIn("''",studio.command(Path("A B's.json")))


class LiveButton(unittest.TestCase):
    def setUp(self):
        self.path = studio.ACTIONS/"hello.json"
        self.obj = sc.load(self.path)
        self.status = "F8-20261226-214005-1254-7.log {} verified 120 applied and restored {}"

    def run_mock(self,path,lines,exit_code=0,repeat=1,cue=False):
        # Test the actual transcript parser without starting the CLI.
        events = SimpleQueue()
        with patch.object(sc.subprocess,"Popen") as start:
            child = start.return_value.__enter__.return_value
            child.stdout = iter(lines)
            child.wait.return_value = exit_code
            sc._session(path,events,repeat,cue)
            self.assertEqual(start.call_count,1)
            self.assertEqual(start.call_args.args[0],[sc.sys.executable,"-u",str(studio.ROOT/"ArmSession.py"),
                                                      *sc.play_args(path,repeat,cue)])
            self.assertFalse(start.call_args.kwargs.get("shell",False))
        return [events.get_nowait() for _ in range(events.qsize())]

    def test_progress_and_matched_restoration(self):
        path = self.path.with_name("左 右's.json")
        command = studio.command(path)
        self.assertIn("--once",command)
        self.assertIn("左 右''s.json",command)
        events = self.run_mock(path,[self.status.format("pulse",1),"Requested clip once.",
                                     self.status.format(path,72)])
        self.assertEqual([e[0] for e in events],["progress","progress","done"])
        self.assertIn("72",events[-1][1])
        partial = self.run_mock(path,[self.status.format(path,42)])
        self.assertIn("提前结束",partial[-1][1])

    def test_many_takes_need_distinct_proofs(self):
        lines=["Waiting for F6 (60 s). NumPad 0 cancels."]+[
              self.status.format(self.path,72).replace("-7.log",f"-{i}.log") for i in range(7,10)]
        self.assertEqual(sc.play_args(self.path,3,True)[-3:],["--repeat","3","--cue"])
        self.assertTrue(studio.command(self.path,3,True).endswith("--repeat 3 --cue"))
        good=self.run_mock(self.path,lines,repeat=3,cue=True)
        self.assertIn("F6",good[0][1])
        self.assertEqual(good[-1][0],"done")
        self.assertIn("216",good[-1][1])
        partial=self.run_mock(self.path,lines[:2]+["ArmSession.py: error: trial stopped (animation), verified restores 49/49"],2,repeat=2)
        self.assertEqual(partial[-1][0],"error")
        self.assertIn("1/2",partial[-1][1])
        self.assertIn("49/49",partial[-1][1])
        for bad in [lines[:-1],lines[:-1]+lines[1:2],lines[:-1]+[lines[-1].replace("72","50")]]:
            self.assertEqual(self.run_mock(self.path,bad,repeat=3)[-1][0],"error")
        for n in (0,True,7):
            with self.assertRaises(ValueError): sc.play_args(self.path,n)

    def test_intermediate_or_different_action_is_not_success(self):
        for name,n,code in (("steer",72,0),("other.json",72,0),(self.path,0,0),(self.path,72,2)):
            result = self.run_mock(self.path,[self.status.format(name,n)],code)
            self.assertEqual(result[-1][0],"error")
        result = self.run_mock(self.path,["ArmSession.py: error: foreground lost"],2)
        self.assertEqual(result[-1],("error","foreground lost"))

    def test_file_changed_after_preview_is_rejected(self):
        self.obj["keys"][0]["gain"] = .9
        with patch.object(sc,"Thread") as thread:
            with self.assertRaisesRegex(ValueError,"磁盘文件已改变"):
                sc.start_once(self.obj,self.path)
            thread.assert_not_called()

    def test_click_guards_close_and_reentry(self):
        ui = studio.Studio.__new__(studio.Studio)
        ui.path,ui.obj,ui.session = self.path,self.obj,None
        ui.options = Mock(return_value=(1,False))
        ui.root,ui.stop,ui.caption,ui.live_info,ui.message = (Mock() for _ in range(5))
        events = SimpleQueue()
        with patch.object(sc,"start_once",return_value=events) as start:
            for ui.valid,ui.dirty,ui.draft in ((False,False,False),(True,True,False),(True,False,True)):
                ui.live()
            start.assert_not_called()
            ui.valid,ui.dirty,ui.draft = True,False,False
            ui.live()
            ui.live()
            ui.close()
            ui.root.destroy.assert_not_called()
            start.assert_called_once_with(self.obj,self.path,1,False)
            ui.poll()
            self.assertFalse(ui.ready())
            events.put(("done","72 帧逐帧恢复"))
            ui.poll()
            self.assertTrue(ui.ready())
            ui.close()
            ui.root.destroy.assert_called_once()


class Preview(unittest.TestCase):
    def test_fit_live_recording_into_an_unsaved_edit(self):
        path=next(sc.ROOT.glob("F8-*-31868-39.log"),None)
        if not path or not (sc.ROOT.parent/"bin"/"ArmPreview.exe").exists():
            self.skipTest("need recorded reference and preview")
        source=studio.ACTIONS/"landmark-wave.amr"
        with self.assertRaisesRegex(ValueError,"参考日志"): sc.import_recording(source,None)
        ui=studio.Studio.__new__(studio.Studio)
        ui.c=sc.reference(path)
        ui.session=None
        ui.stop,ui.changed,ui.confirm,ui.caption,ui.live_info=(Mock() for _ in range(5))
        ui.history=[1]
        ui.draft=False
        ui.valid=True
        ui.open(source)
        self.assertEqual(ui.obj,sc.load(source.with_suffix(".json")))
        self.assertTrue(ui.dirty)
        self.assertFalse(ui.ready())
        self.assertEqual(ui.history,[])
        self.assertIn("49",ui.live_info.configure.call_args.kwargs["text"])
        self.assertIn("6",ui.live_info.configure.call_args.kwargs["text"])
        ui.open(studio.ACTIONS/"high-wave.json")
        self.assertEqual(ui.live_info.configure.call_args.kwargs["text"],studio.LIVE_HINT)
        self.assertFalse(ui.dirty)

    def test_anatomical_target_is_relative_to_upper_arm(self):
        path = next(sc.ROOT.glob("F8-*-7664-32.log"),None)
        if not path or not (sc.ROOT.parent/"bin"/"ArmPreview.exe").is_file():
            self.skipTest("requires an original .15 capture and the AMK2 preview")
        c = sc.reference(path)
        clip = sc.load(studio.ACTIONS/"hello.json")
        summary,v = sc.preview(clip,c)
        lengths = np.linalg.norm(v[:,0],axis=1)+np.linalg.norm(v[:,1]-v[:,0],axis=1)
        target = np.array([p for p,_ in studio.sample_all(clip)])*lengths[:,None]
        # The shoulder-relative target is fully weighted only in this interval.
        np.testing.assert_allclose(v[17:51,3],target[17:51],rtol=0,atol=5.e-7)
        self.assertGreater(summary["peak"],.3)

    def test_offline_fixture_is_not_a_live_reference(self):
        p = next((sc.ROOT.parent/"bin"/"fixture").glob("F8-*-84.log"),None)
        if not p: self.skipTest("requires a prior offline fixture")
        with self.assertRaises(ValueError): sc.reference(p)

    def test_world_and_body_match_measured_overlay(self):
        if not (sc.ROOT.parent/"bin"/"ArmPreview.exe").is_file():
            self.skipTest("build tests/arm.bat to check the C++ solver")
        for n,space in ((6,"world"),(16,"body")):
            path = next(sc.ROOT.glob(f"F8-*-7664-{n}.log"),None)
            if not path: self.skipTest("requires the original two action traces")
            c = sc.reference(path)
            obj = dict(space=space,keys=[dict(frame=int(k[2]),offset=list(tr.floats(k[3],3)),
                       gain=float(k[4])) for k in c.rows["motion-key"]])
            summary,points = sc.preview(obj,c)
            self.assertEqual(points.shape,(72,4,3))
            standard,rows = motion.preview(c,motion.compile_keys(obj))
            self.assertEqual(rows.shape,(72,13))
            self.assertEqual(standard,summary)
            axes = motion.calibration(c)
            for i,frame in enumerate(sorted(c.ik_apply)):
                expected = np.vstack([motion.arm_points(tr.only(c.frames[frame],phase))
                                      for phase in (tr.B,"IK.Applied")])
                measured = points[i]@axes[frame].T if space=="body" else points[i]
                np.testing.assert_allclose(measured,expected,rtol=0,atol=5.e-7)

    def test_amk2_previews_match_live_hello_and_high_wave(self):
        if not (sc.ROOT.parent/"bin"/"ArmPreview.exe").is_file():
            self.skipTest("requires the AMK2 preview")
        for n in (17,18):
            path = next(sc.ROOT.glob(f"F8-*-31868-{n}.log"),None)
            if not path: self.skipTest("requires original .16 recordings")
            c = sc.reference(path)
            obj = dict(space="shoulder",keys=[dict(frame=int(k[2]),offset=list(tr.floats(k[3],3)),
                       gain=float(k[4])) for k in c.rows["motion-key"]])
            summary,points = sc.preview(obj,c)
            axes = motion.calibration(c)
            self.assertEqual(len(c.ik_apply),72)
            self.assertEqual(summary["first"],min(c.ik_apply))
            for i,f in enumerate(sorted(c.ik_apply)):
                measured = motion.arm_points(tr.only(c.frames[f],"IK.Applied"))
                np.testing.assert_allclose(points[i,2:]@axes[f].T,measured,rtol=0,atol=5.e-7)
