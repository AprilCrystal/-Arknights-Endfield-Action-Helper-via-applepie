"""Run the real submission and verification steps against SDK fixture traces."""
from contextlib import ExitStack
from copy import copy,deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ArmSession as runner
import ArmTest as arm

root=Path(__file__).resolve().parents[1]
fixture=root/"bin"/"fixture"
logs=[max(fixture.glob(f"F8-*-{i}.log"),key=lambda p:p.stat().st_mtime_ns,default=None)
      for i in range(80,85)]
action=root/"actions"/"reach.json"


class Cue(unittest.TestCase):
    def test_interruption_message_counts_only_confirmed_restores(self):
        path=next((root/"captures").glob("F8-*-6948-19.log"),None)
        if not path: self.skipTest("need interrupted wave")
        c=arm.tr.read_logs([path])[0][0]
        with self.assertRaisesRegex(ValueError,"trial stopped"): arm.inspect(c)
        self.assertEqual(runner.stopped_trial(c),"trial stopped (animation), verified restores 49/49")
        c.ik_undo.pop(max(c.ik_undo))
        self.assertTrue(runner.stopped_trial(c).endswith("48/49"))

    def test_f6_must_be_pressed_after_arming(self):
        state=iter([True,True,False,True])
        def key(vk):
            return 0x8000 if vk==0x75 and next(state) else 0
        with patch.object(runner.server,"held",side_effect=key),patch("builtins.print"), \
             patch.object(runner.server,"game",return_value=(4,7)),patch.object(runner.time,"sleep") as pause, \
             patch.object(runner.server,"active",return_value=(4,7)):
            runner.await_cue(7)
            self.assertEqual(pause.call_count,3)

    def test_cancel_focus_and_timeout(self):
        with patch("builtins.print"),patch.object(runner.server,"game",return_value=(4,7)), \
             patch.object(runner.server,"active",return_value=(4,7)) as active, \
             patch.object(runner.server,"held",return_value=0x8000):
            with self.assertRaisesRegex(ValueError,"withdrawn"): runner.await_cue(7)
            active.return_value=(4,8)
            with self.assertRaisesRegex(ValueError,"focus"): runner.await_cue(7)
            with patch.object(runner.time,"monotonic",side_effect=[0,61]):
                with self.assertRaisesRegex(ValueError,"timed out"): runner.await_cue(7)


@unittest.skipUnless(all(logs),"run test.bat to create SDK recordings")
class Session(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.takes,_=arm.tr.read_logs(logs)

    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.folder=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.current=None
        self.incoming=iter(self.takes)
        self.sent=[]
        def completed(pid,known):
            self.current=next(self.incoming)
            self.sent.append((self.folder/("IK.request" if self.sent or self.current.cid!="80"
                                           else "F8.request")).read_bytes())
            return self.current.path
        stack.enter_context(patch.object(arm,"ROOT",self.folder))
        stack.enter_context(patch.object(arm,"activation",return_value=("0.0.15",1,42)))
        stack.enter_context(patch.object(arm,"session",side_effect=lambda:self.current))
        stack.enter_context(patch.object(runner,"foreground"))
        stack.enter_context(patch.object(runner,"completed",side_effect=completed))
        stack.enter_context(patch("builtins.print"))

    def test_withdrawal_stops_batch_then_explicit_resume(self):
        # The simulated keyboard user withdraws in 83. Never auto-play 84.
        self.assertIs(runner.execute("steer",[action]),self.takes[3])
        self.assertEqual([data.split(b" ")[0] for data in self.sent],[b"",b"1",b"2",b"3"])
        self.assertIs(runner.execute(clips=[action],resume=True),self.takes[4])
        self.assertTrue(self.sent[-1].endswith(arm.motion.compile_clip(action)[1]))

    def test_changed_character_stops_batch(self):
        changed=copy(self.takes[1])
        changed.rows=changed.rows.copy()
        changed.rows["actor"]=deepcopy(changed.rows["actor"])
        changed.rows["actor"][0][4]="584"
        self.incoming=iter([self.takes[0],changed])
        with self.assertRaisesRegex(ValueError,"target or capture"):
            runner.execute("steer",[action])
        self.assertEqual(len(self.sent),2)

    def test_bad_clip_does_not_request_even_a_passive_capture(self):
        with self.assertRaises(OSError): runner.execute("steer",[self.folder/"absent.json"])
        self.assertEqual(list(self.folder.iterdir()),[])

    def test_oneshot_play_on_verified_large_steer(self):
        logs=[max(fixture.glob(f"F8-*-{i}.log"),key=lambda p:p.stat().st_mtime_ns) for i in (93,94)]
        previous,played=arm.tr.read_logs(logs)[0]
        self.current=previous
        self.incoming=iter([played])
        path=root/"actions/hello-light.json"
        with patch.object(arm,"activation",return_value=("0.0.16",1,42)):
            self.assertIs(runner.execute(clips=[path],once=True),played)
        self.assertEqual(len(self.sent),1)
        self.assertTrue(self.sent[-1].endswith(arm.motion.compile_clip(path)[1]))

    def test_oneshot_wont_continue_after_withdrawal(self):
        self.current=self.takes[3]
        with self.assertRaisesRegex(ValueError,"withdrawn"):
            runner.execute(clips=[action],once=True)
        self.assertEqual([data.split(b" ")[0] for data in self.sent],[b"",b"1",b"2",b"3"])

    def test_clean_passive_reused_without_skipping_pulse_blend_or_steer(self):
        files=[next((root/"captures").glob(f"F8-*-6948-{i}.log"),None) for i in range(25,30)]
        if not all(files): self.skipTest("need .17 high wave sequence")
        self.current,*following=arm.tr.read_logs(files)[0]
        self.incoming=iter(following)
        path=root/"actions"/"high-wave.json"
        with patch.object(arm,"activation",return_value=("0.0.17",6948,1)), \
             patch.object(runner,"request_read",side_effect=AssertionError("duplicate passive request")), \
             patch.object(arm.motion,"preview",wraps=arm.motion.preview) as preview:
            self.assertIs(runner.execute(clips=[path],once=True),following[-1])
            self.assertEqual([c.args[0].cid for c in preview.call_args_list],["25","28"])
        self.assertEqual([data.split(b" ")[0] for data in self.sent],[b"1",b"2",b"3",b"3"])
        self.assertTrue(self.sent[-1].endswith(arm.motion.compile_clip(path)[1]))

    def test_f8_bad_target_never_issues_calibration_pulse(self):
        file=next((root/"captures").glob("F8-*-6948-25.log"),None)
        if not file: self.skipTest("need verified .17 passive")
        self.current=next(arm.tr.segments([file]))
        self.current.rows["trigger"][0][2]="F8"
        with patch.object(arm,"activation",return_value=("0.0.17",6948,1)), \
             patch.object(arm.motion,"preview",return_value=({"min_cosine":.1},[])), \
             patch.object(arm,"submit") as submit:
            with self.assertRaisesRegex(ValueError,"passive preview"):
                runner.execute(clips=[root/"actions"/"high-wave.json"],once=True)
            submit.assert_not_called()
            self.assertEqual(list(self.folder.iterdir()),[])

    def test_repeat_limits(self):
        for n in (-1,True,7,2.5):
            with self.assertRaisesRegex(ValueError,"repeat"):
                runner.execute(clips=[action],once=True,repeat=n)
        with self.assertRaisesRegex(ValueError,"repeat"):
            runner.execute(clips=[action],resume=True,repeat=2)
        self.assertEqual(self.sent,[])

    def test_repeat_with_one_cue_requires_each_new_proof(self):
        files=[next((root/"captures").glob(f"F8-*-31868-{n}.log"),None) for n in (36,37)]
        if not all(files): self.skipTest("need the .16 game captures")
        before,take=arm.tr.read_logs(files)[0]
        self.current=before
        # The second receipt repeats the first capture. Never issue a third request.
        self.incoming=iter([take,take])
        with patch.object(arm,"activation",return_value=("0.0.16",1,42)),patch.object(runner,"await_cue") as cue:
            with self.assertRaisesRegex(ValueError,"capture sequence"):
                runner.execute(clips=[root/"actions"/"high-wave.json"],once=True,repeat=3,cue=True)
            cue.assert_called_once_with(1)
        self.assertEqual(len(self.sent),2)
        self.assertNotEqual(self.sent[0],self.sent[1])

    def test_rebuilt_passive_can_only_retry_once_on_same_character(self):
        paths=[next((root/"captures").glob(f"F8-*-6948-{n}.log"),None) for n in (2,3,4)]
        if not all(paths): self.skipTest("need .17 rebuild observations")
        first,rebuilt,clean=arm.tr.read_logs(paths)[0]
        self.current=first
        def completed(pid,known):
            self.current=next(self.incoming)
            self.sent.append((self.folder/"F8.request").read_bytes())
            return self.current.path
        with patch.object(runner,"completed",side_effect=completed), \
             patch.object(arm,"activation",return_value=("0.0.17",1,42)), \
             patch.object(arm,"submit",side_effect=RuntimeError("reached pulse")) as submit:
            self.incoming=iter([first,rebuilt,clean])
            with self.assertRaisesRegex(ValueError,"target change"):
                runner.execute(clips=[action],once=True)
            self.assertEqual(self.sent,[b"",b""])
            submit.assert_not_called()
            self.incoming=iter([rebuilt,clean])
            with self.assertRaisesRegex(RuntimeError,"reached pulse"):
                runner.execute(clips=[action],once=True)
            self.assertEqual(submit.call_count,1)
            self.assertEqual(submit.call_args.args[0],"pulse")
            self.assertEqual(submit.call_args.kwargs["expected"],clean.digest)
            for table,col,value in [("actor",4,"999"),("trigger",2,"F8"),("trial-end",4,"1")]:
                changed=copy(rebuilt)
                changed.rows=rebuilt.rows.copy()
                changed.rows[table]=deepcopy(changed.rows[table])
                changed.rows[table][-1][col]=value
                self.assertFalse(runner.retryable_rebuild(changed))

    def test_replaced_motion_and_lost_focus_do_not_submit(self):
        self.current=self.takes[3]
        expected=arm.motion.compile_clip(root/"actions/sweep.json")
        with self.assertRaisesRegex(ValueError,"changed before playback"):
            arm.submit("play",action,planned_clip=expected)
        def switched():
            raise RuntimeError("lost focus")
        with self.assertRaisesRegex(RuntimeError,"lost focus"):
            arm.submit("play",action,before_request=switched)
        self.assertEqual(list(self.folder.iterdir()),[])

    def test_player_lock_released_on_exit(self):
        with runner.exclusive(),self.assertRaisesRegex(RuntimeError,"already|another"),runner.exclusive():
            self.fail("lock was not exclusive")
        with runner.exclusive():
            pass

    def test_recognized_action_and_ambiguous_input(self):
        from PoseInput import PACKET
        f=self.folder/"sample.amr"
        def hold(source):
            return b"".join(PACKET.pack(b"AMR1",source,1+i,i*60,
                            0.,0.,1.,0.,1.,0.,.5,.2,.96) for i in range(8))
        f.write_bytes(hold(1))
        self.assertEqual(runner.gesture_clip(f),action)
        self.assertEqual(runner.gesture_clip(f,True),root/"actions/raise.json")
        self.assertEqual(runner.gesture_clip(root/"actions/sweep.amr",True),root/"actions/hello.json")
        self.current=self.takes[3]
        self.incoming=iter(self.takes[4:])
        self.assertIs(runner.execute(clips=[runner.gesture_clip(f)],resume=True),self.takes[4])
        self.assertEqual(len(self.sent),1)
        f.write_bytes(hold(1)+hold(2))
        with self.assertRaisesRegex(ValueError,"exactly one"): runner.gesture_clip(f)
        self.assertEqual(len(self.sent),1)
