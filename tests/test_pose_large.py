"""Synthetic AMR1 input to bounded shoulder targets, without any live request."""
import json
from pathlib import Path
import unittest

import numpy as np

if __package__:
    from .make_wave import wave
else:
    from make_wave import wave
import ArmMotion as motion
import PoseClip as pc
import PoseInput as pose
import TraceReport as tr


ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/"actions"/"landmark-wave.amr"
CLIP=SOURCE.with_suffix(".json")
LOG=ROOT/"captures"/"F8-20261226-200441-31868-39.log"


def reconstruct(compiled,t):
    """Piecewise cubic evaluated directly from integer payload columns."""
    values=np.array([list(map(int,line.split())) for line in compiled.splitlines()[1:]])
    first=values[:,0]
    i=np.searchsorted(first[1:],t)
    u=(t-first[i])/(first[i+1]-first[i])
    v=(3*u**2-2*u**3)[:,None]
    return ((1-v)*values[i,1:4]+v*values[i+1,1:4])/1e6


class ShoulderInput(unittest.TestCase):
    def test_sample_is_reproducible_and_mirror_invariant(self):
        data=wave()
        self.assertEqual(SOURCE.read_bytes(),data)
        self.assertEqual(len(data),49*pose.PACKET.size)
        path,duration=pc.wrist_path(data,.48,shoulder=True)
        self.assertEqual(duration,1200)
        np.testing.assert_allclose(path,pc.wrist_path(wave(True),.48,shoulder=True)[0],atol=1.e-8)
        for i in (0,-1):
            fields=list(pose.PACKET.iter_unpack(data))[i]
            u,v=np.array(fields[4:10]).reshape(2,3)
            np.testing.assert_allclose(path[i],.48*u+.52*v,atol=1.e-8)
        with self.assertRaisesRegex(ValueError,"reference"):
            pc.convert(data,shoulder=True)
        with self.assertRaisesRegex(ValueError,"extent"):
            pc.wrist_path(data,.48,.02,shoulder=True)

    def test_invalid_input_between_resampled_frames_is_not_hidden(self):
        source=next(pose.PACKET.iter_unpack(wave()))[4:]
        def sample(i,coords):
            return pose.PACKET.pack(b"AMR1",3,i+1,i*10,*coords)
        # The 72-frame grid uses even source indices only.
        values=[sample(i,source) for i in range(143)]
        for bad in ((1,0,0,1,0,0,.4,.7,.9),(*source[:-1],.59)):
            values[71]=sample(71,bad)
            with self.assertRaises(ValueError):
                pc.wrist_path(b"".join(values),.46,shoulder=True)

    def test_rejects_limits_instead_of_clipping(self):
        steady=np.tile([.4,.3,.3],(72,1))
        for p in ([.18,.5,.3],[.8,.6,.4],[.25,.05,.13],[.7,-.45,.10],[.6,.3,.3]):
            path=steady.copy()
            path[30]=p
            with self.assertRaises(ValueError): pc.fit(path,.01,shoulder=True)
        fast=steady.copy()
        fast[1::2,0]+=.04
        with self.assertRaisesRegex(ValueError,"12-key"): pc.fit(fast,.005,shoulder=True)

    @unittest.skipUnless(LOG.is_file() and (ROOT/"bin"/"ArmPreview.exe").is_file(),
                         "requires the original #39 trace and C++ preview")
    def test_quantized_targets_and_cpp_preview(self):
        c=tr.read_logs([LOG])[0][0]
        data=SOURCE.read_bytes()
        clip,info=pc.convert(data,c,shoulder=True)
        self.assertEqual(clip,json.loads(CLIP.read_text(encoding="utf-8")))
        self.assertEqual((clip["space"],info["samples"],info["keys"]),("shoulder",49,6))
        body,wire=motion.compile_keys(clip)
        self.assertTrue(body and wire.startswith(b"AMK2 1 6\n"))
        original=np.array([motion.arm_points(tr.only(c.frames[f],tr.B)) for f in range(c.start,c.end)])
        upper=np.linalg.norm(original[:,0],axis=1)
        lengths=upper+np.linalg.norm(original[:,1]-original[:,0],axis=1)
        ratio=np.median(upper/lengths)
        self.assertAlmostEqual(info["upper_ratio"],ratio)
        rows=list(pose.PACKET.iter_unpack(data))
        samples=np.array([r[3] for r in rows],float)
        samples=(samples-samples[0])*71/(samples[-1]-samples[0])
        observed=np.array([r[4:10] for r in rows])
        targets=ratio*observed[:,:3]+(1-ratio)*observed[:,3:]
        grid=np.arange(72)
        resampled=np.column_stack([np.interp(grid,samples,v) for v in targets.T])
        for time,points,field in ((samples,targets,"max_sample_error"),(grid,resampled,"max_fit_error")):
            error=np.linalg.norm(reconstruct(wire,time)-points,axis=1).max()
            self.assertAlmostEqual(error,info[field])
            self.assertLess(error,.01)
        proof,trajectory=motion.preview(c,(body,wire))
        self.assertEqual(proof["clamped"],0)
        self.assertGreater(proof["peak"],.60)
        self.assertLess(proof["max_weighted_error"],1.e-6)
        axes=motion.calibration(c)
        expected=reconstruct(wire,grid)
        for i,row in enumerate(trajectory):
            if row[1]<.999999: continue
            f=int(row[0])
            actual=original[f-c.start,1]+row[10:13]
            predicted=axes[f]@expected[i]*lengths[f-c.start]
            np.testing.assert_allclose(actual,predicted,rtol=0,atol=1.e-6)
