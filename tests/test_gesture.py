import math
from types import SimpleNamespace as Point
import unittest

from GestureTrigger import Trigger, events
import PoseInput as pose


def sample(t, *, low=False, session=9, score=.95, right=0., seq=None):
    y = math.sqrt(1-right**2)
    return pose.PACKET.pack(b"AMR1",session,t+1 if seq is None else seq,t,
                            0,0,1,right,-y if low else y,0,.5,.2,score)


def sweep(mirrored=False):
    packets = []
    for i in range(37):
        angle = .45*math.sin(2*math.pi*i/36)
        # Upper arm nearly vertical, forearm forward, matching sweep.json.
        e = (-.21-.04,-.54+.27,-.08)
        wrist = (e[0]-.24*math.sin(angle),e[1]-.03,e[2]-.24*math.cos(angle))
        points = ((.21,-.54,0),(-.21,-.54,0),e,wrist,(.14,0,0),(-.14,0,0))
        world = [None]*33
        for k,(x,y,z) in zip(pose.INDICES,points):
            world[k] = Point(x=-x if mirrored else x,y=y,z=z,presence=1,visibility=.9)
        image = [Point(x=.4,y=.25,presence=1,visibility=1)]*33
        result = Point(pose_world_landmarks=[world],pose_landmarks=[image])
        packets.append(pose.encode(result,3,i+1,33*i,mirrored=mirrored))
    return packets


class Gesture(unittest.TestCase):
    def test_loss_on_same_clock_tick_cancels_hold_and_sweep(self):
        for lost in (pose.encode(None,9,5,1300),sample(1300,seq=5,score=.59)):
            d = Trigger()
            for i,t in enumerate((1000,1100,1200,1300),1):
                self.assertIsNone(d.feed(sample(t,seq=i)))
            self.assertIsNone(d.feed(lost))
            self.assertIsNone(d.feed(sample(1300,seq=6)))
            self.assertEqual(d.seq,6)
            for i,t in enumerate((1400,1500,1600,1700),7):
                self.assertIsNone(d.feed(sample(t,seq=i)))
            self.assertEqual(d.feed(sample(1760,seq=11))["action"],"actions/reach.json")
        packets = sweep()
        packets[27] = pose.encode(None,3,28,26*33)
        self.assertEqual(list(events(b"".join(packets))),[])

    def test_replayed_loss_does_not_cancel_a_newer_hold(self):
        d = Trigger()
        for i,t in enumerate((0,100,200,300),1):
            self.assertIsNone(d.feed(sample(t,seq=i)))
        self.assertIsNone(d.feed(pose.encode(None,9,4,300)))
        self.assertIsNone(d.feed(pose.encode(None,9,5,299)))
        self.assertEqual(d.feed(sample(360,seq=6))["action"],"actions/reach.json")

    def test_forward_rest_releases_hold_but_keeps_sweep_latched(self):
        def forward(session,t):
            return pose.PACKET.pack(b"AMR1",session,t+1,t,0,-.8,.6,0,0,1,.5,.7,.95)
        packets = [sample(t) for t in range(0,401,80)]
        packets.extend(forward(9,t) for t in (480,560,630))
        packets.extend(sample(t) for t in range(700,1080,60))
        self.assertEqual([e["captured_ms"] for e in events(b"".join(packets))],[400,1060])
        packets = sweep()
        packets.extend(forward(3,t) for t in (1200,1280,1350))
        for raw in sweep():
            tag,owner,_,t,*v = pose.PACKET.unpack(raw)
            packets.append(pose.PACKET.pack(tag,owner,1401+t,1400+t,*v))
        self.assertEqual([e["action"] for e in events(b"".join(packets))],["actions/sweep.json"])

    def test_loss_interrupts_visible_release(self):
        packets = [sample(t) for t in range(0,401,80)]
        packets.extend([sample(480,low=True),sample(560,low=True),pose.encode(None,9,562,560),
                        sample(630,low=True)])
        packets.extend(sample(t) for t in range(700,1180,60))
        self.assertEqual([e["captured_ms"] for e in events(b"".join(packets))],[400])

    def test_hold_release_and_rearm(self):
        packets = [sample(t) for t in range(0,601,60)]
        packets.extend(sample(t,low=True) for t in (660,720,780))  # brief dip
        packets.extend(sample(t) for t in range(840,1300,60))
        packets.extend(sample(t,low=True) for t in (1320,1410,1470))
        packets.extend(sample(t) for t in range(1500,1920,60))
        results = list(events(b"".join(packets)))
        self.assertEqual([e["captured_ms"] for e in results],[360,1860])
        self.assertEqual({e["action"] for e in results},{"actions/reach.json"})

    def test_gap_stale_and_tracking_loss(self):
        for lost in (None,sample(280,score=.59),pose.encode(None,9,281,280),"stale"):
            d = Trigger()
            for t in (0,100,200):
                self.assertIsNone(d.feed(sample(t)))
            if lost=="stale":
                self.assertIsNone(d.feed(sample(280),406))
            elif lost:
                self.assertIsNone(d.feed(lost))
            for t in (360,460,560,660):
                self.assertIsNone(d.feed(sample(t)))
            self.assertEqual(d.feed(sample(720))["captured_ms"],720)
            for t in range(1000,1600,60):  # still held after dropout
                self.assertIsNone(d.feed(sample(t)))

    def test_mirrored_sweep_and_interruptions(self):
        normal = sweep()
        result = list(events(b"".join(normal)))
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["action"],"actions/sweep.json")
        self.assertEqual(result,list(events(b"".join(sweep(True)))))
        reduced = list(events(b"".join(normal[::2])))
        self.assertEqual([e["action"] for e in reduced],["actions/sweep.json"])
        self.assertIn(reduced[0]["captured_ms"]-result[0]["captured_ms"],range(0,67))
        self.assertEqual([],list(events(b"".join(normal[:14]+normal[21:]))))
        self.assertEqual([],list(events(b"".join(normal[:22]+[pose.encode(None,3,23,726)]+normal[23:]))))

    def test_packet_order_and_source(self):
        d = Trigger()
        for t in (0,100,200,300):
            self.assertIsNone(d.feed(sample(t)))
        self.assertIsNone(d.feed(sample(380,seq=301)))
        self.assertIsNone(d.feed(sample(250)))
        for t in (400,490,580,670):
            self.assertIsNone(d.feed(sample(t,session=21)))
        self.assertEqual(d.feed(sample(760,session=21))["action"],"actions/reach.json")
        for bad in (b"",sample(30)[:-1],b"bad!"+sample(1)[4:],sample(3,score=float("nan"))):
            with self.assertRaises(ValueError): list(events(bad))

    def test_too_fast_and_one_sided(self):
        for signs in ((1,-1,0,0,0),(1,0,1,0,1)):
            packets = [sample(i*40,right=.6*side) for i,side in enumerate(signs)]
            self.assertEqual([],list(events(b"".join(packets))))
