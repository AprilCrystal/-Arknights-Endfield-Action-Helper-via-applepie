"""One bounded live trial. AMR1 offsets the wrist, AMR2 targets the shoulder-relative reach.

Call clock_ms() at image capture, then publisher.send(result, captured_ms)
inside 'with Publisher() as publisher'. No camera is opened by this module.
"""
import argparse
import ctypes
import math
import mmap
from pathlib import Path
import time

import ArmTest
from PoseInput import PACKET, encode

_tick=ctypes.WinDLL("kernel32").GetTickCount64
_tick.argtypes=[]
_tick.restype=ctypes.c_uint64


def clock_ms():
    return _tick()


class Publisher:
    def __init__(self,*,shoulder=False):
        self.shoulder=shoulder
        self.slot=None
        self.sequence=0
        self.previous=0

    def open(self,pid,serial,cid):
        self.pid,self.session,self.capture=pid,serial,cid+1
        name=f"Local\\ActionModArm-{pid}-{serial}"
        self.slot=mmap.mmap(-1,72,tagname=name,access=mmap.ACCESS_WRITE)
        if self.slot[:]!=bytes(72):
            self.close()
            raise ValueError("slot already in use")

    def __enter__(self):
        try:
            from ArmSession import foreground
            activation=ArmTest.activation()
            def check():
                ArmTest.require(ArmTest.activation()==activation,"activation changed before pose stream")
                foreground(activation[1],0)
            ArmTest.submit("stream",publisher=self,before_request=check)
            return self
        except BaseException:
            self.close()
            raise

    def __exit__(self,*exc):
        self.close()

    def close(self):
        if self.slot is not None:
            self.slot.close()
            self.slot=None

    def finished(self):
        from ArmSession import complete
        return any(complete(p) for p in ArmTest.ROOT.glob(f"F8-*-{self.pid}-{self.capture}.log"))

    def send(self,result,captured_ms,*,mirrored=False):
        packet=encode(result,self.session,self.sequence+1,captured_ms,mirrored=mirrored)
        self.write(packet)

    def write(self,packet):
        tag,session,seq,stamp,*values=PACKET.unpack(packet)
        if (self.slot is None or tag!=b"AMR1" or session!=self.session or seq!=self.sequence+1 or
                stamp<self.previous or not 0<=clock_ms()-stamp<=125 or not all(map(math.isfinite,values)) or
                not all(0<=v<=1 for v in values[6:]) or
                (values[8]>=.6 and any(abs(sum(v*v for v in link)-1)>=.002
                                      for link in (values[:3],values[3:6])))):
            raise ValueError("invalid or stale sample")
        # Aligned 64-bit sequence on Windows x64. A reader seeing an odd
        # tag or a changed tag skips the sample, without spinning.
        counter=ctypes.c_uint64.from_buffer(self.slot)
        counter.value=2*seq-1
        self.slot[8:]=packet
        counter.value=2*seq
        del counter
        self.sequence,self.previous=seq,stamp


def demo(seconds):
    """A small continuous motion in anatomical axes, with no device input."""
    a=.4*math.sin(2*math.pi*seconds)
    return (0.,-.8,.6,math.sin(a),0.,math.cos(a),.5,.45,.95)


def reach_demo(seconds):
    """Anatomical, shoulder-relative movement using two unit link directions."""
    def unit(v):
        n=math.hypot(*v)
        return tuple(x/n for x in v)
    return (*unit((.87,-.22,.44)),*unit((.24+.15*math.sin(2*math.pi*seconds),.94,.24)),.6,.35,.97)


def play(samples,drop_after=None,loss_at=None,*,shoulder=False):
    from ArmSession import foreground
    foreground(ArmTest.activation()[1],20)
    with Publisher(shoulder=shoulder) as sender:
        started=time.monotonic()
        while not sender.finished():
            dt=time.monotonic()-started
            if dt>10: raise ValueError("no completed trial within ten seconds")
            if loss_at is not None and loss_at<=dt<loss_at+.16:
                # Deliver an explicit loss, then keep publishing valid frames
                # so a mistaken reactivation can be observed in the trace.
                sender.send(None,clock_ms())
            elif drop_after is None or dt<drop_after:
                v=samples(dt)
                sender.write(PACKET.pack(b"AMR1",sender.session,sender.sequence+1,clock_ms(),*v))
            time.sleep(1/30)
    print("Published",sender.sequence,"samples.")
    result=ArmTest.session()
    ArmTest.require(int(result.cid)==sender.capture,"capture sequence changed")
    proof=ArmTest.inspect(result)
    ArmTest.require(proof.get("stream")==("AMR2" if shoulder else "AMR1"),"unexpected pose stream")
    print(result.path.name,proof["stream"],"verified",proof["verified"],"applied and restored",
          proof["applied"],"new samples",proof["fresh_sequences"],"oldest ms",proof["max_age_ms"],
          "withdrawn",proof["withdrawn"])
    return proof


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shoulder",action="store_true",help="use AMR2 after a verified full-weight shoulder motion on 0.0.17")
    source=parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo",action="store_true",help="generate numerical directions at about 30 Hz")
    source.add_argument("--recording",type=Path,help="loop a continuous AMR1 recording")
    loss=parser.add_mutually_exclusive_group()
    loss.add_argument("--drop-after",type=float,help="stop publishing after this many seconds to exercise withdrawal")
    loss.add_argument("--loss-at",type=float,help="send 160 ms of lost tracking, then resume publishing")
    opt=parser.parse_args()
    try:
        sample=reach_demo if opt.shoulder else demo
        if any(t is not None and not 0<t<=10 for t in (opt.drop_after,opt.loss_at)):
            raise ValueError("expected a loss time between 0 and 10 seconds")
        if opt.recording:
            import bisect
            import PoseClip
            raw=opt.recording.read_bytes()
            if opt.shoulder:
                # Reject out-of-workspace poses before the first request, including
                # any original sensor samples between the resampled points.
                _,summary=PoseClip.convert(raw,ArmTest.session(),shoulder=True)
                duration=summary["duration_ms"]
            else:
                _,duration=PoseClip.wrist_path(raw)
            frames=list(PACKET.iter_unpack(raw))
            ticks=[x[3]-frames[0][3] for x in frames]
            if math.dist(frames[0][4:10],frames[-1][4:10])>.25:
                raise ValueError("recording endpoints are too far apart to loop")
            def sample(dt):
                return frames[bisect.bisect_right(ticks,int(dt*1000)%(duration+1))-1][4:]
        from ArmSession import exclusive
        with exclusive():
            play(sample,opt.drop_after,opt.loss_at,shoulder=opt.shoulder)
    except (OSError,ValueError,IndexError,KeyError,RuntimeError) as exc:
        parser.error(str(exc))
