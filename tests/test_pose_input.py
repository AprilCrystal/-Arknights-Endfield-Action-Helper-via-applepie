import unittest
from copy import deepcopy
import numpy as np
from types import SimpleNamespace as Obj
import PoseInput as pose
import PoseClip
import ArmMotion


def gesture(mirrored=False):
    frames=[]
    for i in range(37):
        angle=np.sin(2*np.pi*i/36)*.45
        upper=ArmMotion.unit(np.array([.16,-.94,.28]))
        lower=ArmMotion.unit(np.array([np.sin(angle),.12,np.cos(angle)]))
        s=np.array([-.21,-.54,0.])
        e=s-.29*upper
        wrist=e-.245*lower
        points=([.21,-.54,0.],s,e,wrist,[.14,0,0],[-.14,0,0])
        row=Obj(x=.34,y=.41,presence=.95,visibility=.94)
        world=[row]*33
        for k,(x,y,z) in zip(pose.INDICES,points):
            world[k]=Obj(x=-x if mirrored else x,y=y,z=z,presence=.9,visibility=.9)
        result=Obj(pose_world_landmarks=[world],pose_landmarks=[[row]*33])
        frames.append(pose.encode(result,1,i+1,i*33+i%3,mirrored=mirrored))
    return b"".join(frames)


class Mapping(unittest.TestCase):
    def setUp(self):
        self.points=np.array([[.2,-.5,0],[-.2,-.5,0],[-.5,-.5,0],[-.5,-.5,-.36],
                              [.12,0,0],[-.12,0,0]])
        row=Obj(x=.34,y=.41,presence=.95,visibility=.94)
        self.world=[row]*33
        for i,(x,y,z) in zip(pose.INDICES,self.points):
            self.world[i]=Obj(x=x,y=y,z=z,presence=.9,visibility=.8)
        self.result=Obj(pose_world_landmarks=[self.world],pose_landmarks=[[row]*33])

    def read(self,mirrored=False):
        return pose.PACKET.unpack(pose.encode(self.result,17,5,2142,mirrored=mirrored))

    def test_orientation_scale_mirror(self):
        p=self.read()
        self.assertEqual(p[:4],(b"AMR1",17,5,2142))
        np.testing.assert_allclose(p[4:],[1,0,0,0,0,1,.34,.41,.8],atol=1e-6)
        for i in pose.INDICES: self.world[i].x*=-1
        np.testing.assert_allclose(self.read(True)[4:],[1,0,0,0,0,1,.66,.41,.8],atol=1e-6)
        a,b=pose.directions(2.4*self.points+np.array([4,5,-6]))
        np.testing.assert_allclose([a,b],[[1,0,0],[0,0,1]],atol=1e-6)

    def test_loss(self):
        self.assertEqual(len(pose.encode(None,2,1,21)),64)
        self.world[16].visibility=.3
        self.assertEqual(self.read()[4:],(0,)*9)
        self.world[16].visibility=1
        self.world[16].z=float("nan")
        self.assertEqual(self.read()[4:],(0,)*9)
        self.result.pose_world_landmarks.append(self.world)
        self.assertEqual(self.read()[4:],(0,)*9)
        with self.assertRaises(ValueError): pose.directions(np.ones((6,3)))
        with self.assertRaises(ValueError): pose.encode(None,0,1,21)

    def test_malformed_result_emits_loss_with_the_same_metadata(self):
        expected=pose.encode(None,17,5,2142)
        for result in (Obj(),Obj(pose_world_landmarks=None,pose_landmarks=[]),
                       Obj(pose_world_landmarks=[self.world],pose_landmarks=[None]),
                       Obj(pose_world_landmarks=[self.world],pose_landmarks=[{}])):
            with self.subTest(result=type(result)):
                self.assertEqual(pose.encode(result,17,5,2142),expected)
        for source,name,value in (("pose_landmarks","x",None),("pose_landmarks","presence","?"),
                                  ("pose_landmarks","y",float("nan")),("pose_world_landmarks","x","0.1"),
                                  ("pose_world_landmarks","z",10**500),("pose_world_landmarks","visibility",[]),
                                  ("pose_world_landmarks","presence",True)):
            with self.subTest(source=source,name=name):
                result=deepcopy(self.result)
                setattr(getattr(result,source)[0][16],name,value)
                self.assertEqual(pose.encode(result,17,5,2142,mirrored=True),expected)
        self.world[14]=None
        self.assertEqual(pose.encode(self.result,17,5,2142),expected)
        for identity in ((0,5,2142),(17,0,2142),(17,5,-1)):
            with self.assertRaises(ValueError): pose.encode(self.result,*identity)

    def test_gesture_fit(self):
        path,duration=PoseClip.wrist_path(gesture())
        self.assertEqual(duration,1188)
        other,_=PoseClip.wrist_path(gesture(True))
        np.testing.assert_allclose(path,other)
        obj,stats=PoseClip.convert(gesture())
        self.assertEqual(obj["space"],"body")
        self.assertTrue(2<len(obj["keys"])<=12)
        self.assertLessEqual(stats["max_fit_error"],.0008)
        self.assertTrue(ArmMotion.compile_keys(obj)[0])
        keys=[(k["frame"],np.array(k["offset"]),1.) for k in obj["keys"]]
        errors=[np.linalg.norm(ArmMotion.sample(keys,i)[0]-position) for i,position in enumerate(path)]
        self.assertAlmostEqual(max(errors),stats["max_fit_error"])

    def test_one_continuous_stream_only(self):
        data=gesture()
        first=data[:64]
        for sample in [data[:-1],data[:64],data[:128]+data[64:],data[:64]+data[64*6:],
                       data[:64]+pose.encode(None,1,2,33)+data[128:]]:
            with self.assertRaises(ValueError): PoseClip.wrist_path(sample)
        fields=list(pose.PACKET.unpack(data[64:128]))
        for i,bad in ((0,b"FILE"),(1,7),(4,1.4),(8,float("nan")),(11,2),(12,.59)):
            modified=fields[:]
            modified[i]=bad
            with self.assertRaises(ValueError):
                PoseClip.wrist_path(first+pose.PACKET.pack(*modified))

    def test_overspeed_or_folded_arm(self):
        for points in [np.zeros((72,3)),np.tile([[.01,0,0],[-.01,0,0]],(36,1)),
                       np.tile([.04,.001,0.],(72,1))]:
            with self.assertRaises(ValueError): PoseClip.fit(points)
        keys,error=PoseClip.fit(np.tile([.004,-.01,0.],(72,1)))
        self.assertEqual((len(keys["keys"]),error),(2,0.))

    def test_calibrated_cpp_preview(self):
        from pathlib import Path
        folder=Path(__file__).resolve().parents[1]/"bin"/"fixture"
        path=max(folder.glob("F8-*-84.log"),key=lambda x:x.stat().st_mtime_ns,default=None)
        if not path: self.skipTest("Run test.bat for the offline body recording")
        c=ArmMotion.tr.read_logs([path])[0][0]
        obj,stats=PoseClip.convert(gesture(),c)
        self.assertAlmostEqual(stats["upper_ratio"],.28/(.28+np.hypot(.22,.1)),places=5)
        preview=stats["preview"]
        self.assertGreater(preview["min_cosine"],.99)
        self.assertLess(preview["max_angle"],6.)
        self.assertLess(preview["peak"],.018)
        self.assertEqual(ArmMotion.compile_keys(obj)[1].splitlines()[0],b"AMK1 1 4")

