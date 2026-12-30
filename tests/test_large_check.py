"""Closed-form two-link poses, independent of both solver implementations."""
import math
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import ArmMotion as motion
import LargeCheck as lc
import TraceReport as tr


def fixture(weights,upper=-95.,lower=30.):
    # Rotate body axes about X so the world pole lies in the XY plane at +Y.
    radius=math.hypot(.58,.08)
    body=np.array([[1,0,0],[0,-.58/radius,.08/radius],[0,-.08/radius,-.58/radius]])
    parent=np.diag([1.1,.9,.8])
    length=.22
    c=SimpleNamespace(frames={},ik_apply={})
    ops,commands,axes=[],{},{}
    for f,w in enumerate(weights,101):
        # Two equal links. Reaching one length along +X with pole +Y gives
        # +60 and -120 degrees. Each fresh baseline has an independent angle.
        u=upper+f-101
        l=lower-2*(f-101)
        def point(name,a,b):
            p=tr.Point(f,1,4,1,1,name,"pose",parent_basis=tuple(parent.flatten("F")))
            world=np.array([100.,20.,-8.])
            for i,(joint,deg) in enumerate(zip(tr.ARM,(0,0,a,a+b))):
                z=math.radians(deg)
                if i>=2: world=world+parent@np.array([math.cos(z),math.sin(z),0])*length
                rotation=math.radians((0,a,b,0)[i])*.5
                sign=-1 if i==1 and name==tr.B else 1
                q=(0,0,sign*math.sin(rotation),sign*math.cos(rotation))
                p.pose[joint]=((.2 if i>=2 else 0,0,0),q,tuple(world),((1.1,)*3 if i==1 else (1.,)*3))
            return p
        a=u+(60-u)*w
        b=l+(-120-l)*w
        applied=point("IK.Applied",a,b)
        c.frames[f]=[point(tr.B,u,l),applied]
        first,second=np.radians([a,a+b])
        end=parent@np.array([math.cos(first)+math.cos(second),math.sin(first)+math.sin(second),0])*length
        c.ik_apply[f]=[4,1,1,2,6,0,w,applied.pose[tr.ARM[1]][1],applied.pose[tr.ARM[2]][1],tuple(end)]
        ops.append(dict(frame=f,ik_weight=w))
        commands[f]=parent@np.array([length,0,0]),w
        axes[f]=body
    return c,ops,commands,axes


class LargeReach(unittest.TestCase):
    def test_full_and_blended_reach(self):
        summary=lc.verify(*fixture([.01,.2,.68,1.,.08]))
        self.assertEqual(summary["tracking_frames"],5)
        self.assertEqual(summary["full_weight_frames"],1)
        self.assertGreater(summary["min_cosine"],.999999)
        for field in ("max_weighted_error","max_full_target_error","max_measured_target_error",
                      "max_elbow_error","max_joint_error_deg"):
            self.assertLess(summary[field],1.e-10)

    def test_low_weight_is_not_linear_translation(self):
        c,ops,commands,axes=fixture([.2,.22,.25])
        start=lc.solve(c.frames[101][0],commands[101][0],axes[101],.2)[0]
        self.assertGreater(np.linalg.norm(c.ik_apply[101][9]-start-.2*(commands[101][0]-start)),.05)
        result=lc.verify(c,ops,commands,axes)
        self.assertEqual((result["tracking_frames"],result["full_weight_frames"]),(3,0))
        self.assertIsNone(result["max_measured_target_error"])

    def test_reject_wrong_elbow_wrist_weight_and_limit(self):
        c,ops,commands,axes=fixture([.2])
        c.ik_apply[101][9]=(0.,0.,0.)
        with self.assertRaisesRegex(ValueError,"weighted FK"): lc.verify(c,ops,commands,axes)
        with self.assertRaisesRegex(ValueError,"170"): lc.verify(*fixture([.2],upper=-111.))
        c,ops,commands,axes=fixture([1.])
        ops[0]["ik_weight"]=.9
        with self.assertRaisesRegex(ValueError,"envelope"): lc.verify(c,ops,commands,axes)
        ops[0]["ik_weight"]=1.
        # The opposite elbow branch has the same wrist endpoint.
        axes[101]=np.eye(3)
        with self.assertRaises(ValueError): lc.verify(c,ops,commands,axes)

    def test_world_position_is_verified_separately_from_local_fk(self):
        c,ops,commands,axes=fixture([.22])
        lower=tr.ARM[2]
        pose=c.frames[101][1].pose
        p,q,world,scale=pose[lower]
        pose[lower]=p,q,tuple(np.add(world,[0,0,.001])),scale
        with self.assertRaisesRegex(ValueError,"world position"): lc.verify(c,ops,commands,axes)

    @unittest.skipUnless((Path(lc.__file__).parent/"bin"/"ArmPreview.exe").is_file(),"need offline preview")
    def test_3d_preview_with_forearm_twist(self):
        c,_,_,axes=fixture([1.]*72,upper=-35,lower=5)
        for f,pts in c.frames.items():
            p=pts[0]
            p.basis=((1,2,3,4),(0,1,2,3))
            axes[f]=np.eye(3)
            u,l,h=(p.pose[k] for k in tr.ARM[1:])
            t=math.radians(.8*(f-102))/2
            z,w=l[1][2:]
            q=(w*math.sin(t),z*math.sin(t),z*math.cos(t),w*math.cos(t))
            p.pose[tr.ARM[2]]=l[0],q,l[2],l[3]
            p.pose[tr.ARM[3]]=h[0],h[1],tuple(motion.arm_points(p)[1]+u[2]),h[3]
        clip=motion.compile_keys(dict(space="shoulder",keys=[
            dict(frame=0,offset=[.62,.21,.34]),dict(frame=32,offset=[.42,.36,.32]),
            dict(frame=71,offset=[.80,.19,.28])]))
        with patch.object(motion,"calibration",return_value=axes):
            _,rows=motion.preview(c,clip,start=101,raw_steps=True)
        for r in rows:
            f=int(r[0])
            base=c.frames[f][0]
            e0,h0=motion.arm_points(base)
            _,_,rotations,e,h,_=lc.solve(base,r[4:7],axes[f],r[1])
            self.assertLess(np.linalg.norm(e-e0-r[13:16]),1.e-6)
            self.assertLess(np.linalg.norm(h-h0-r[10:13]),1.e-6)
            peak=max(lc.turn(tr.rotmatrix(base.pose[k][1]),a) for k,a in zip(tr.ARM[1:3],rotations))
            self.assertLess(abs(peak-r[2]),.0002)
