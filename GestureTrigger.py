"""Print proposed right-arm actions from a recording. No device or game access.

Call Trigger.feed(packet, now_ms) once per AMR1 sample for live recognition.
The optional clock must have the same origin as the capture timestamp.
"""
import argparse
import json
from pathlib import Path

from PoseInput import PACKET


class Trigger:
    def __init__(self):
        self.session = self.seq = self.stamp = 0
        self.latched = None
        self.clear()

    def clear(self):
        # Tracking loss cancels partial gestures. A previously emitted gesture
        # still needs a visible release before it can fire twice.
        self.hold = self.release = self.swing = None

    def feed(self, packet, now_ms=None):
        """Return a proposed action once, or None. Never request playback."""
        if len(packet) != PACKET.size:
            self.clear()
            raise ValueError("expected a 64-byte AMR1 packet")
        tag,session,seq,t,*v = PACKET.unpack(packet)
        x,y,score = v[6:]
        if tag!=b"AMR1" or not session or not seq or not (0<=x<=1 and 0<=y<=1 and 0<=score<=1):
            self.clear()
            raise ValueError("invalid AMR1 sample")
        if now_ms is not None and not 0<=now_ms-t<=125:
            self.clear()
            return None
        same_tick = session==self.session and t==self.stamp
        if session!=self.session:
            self.clear()
            self.latched = None
        elif seq<=self.seq or t<self.stamp:
            return None
        elif t-self.stamp>125:
            self.clear()
        self.session,self.seq,self.stamp = session,seq,t
        if score<.6:
            self.clear()
            return None
        if not all(abs(sum(a*a for a in link)-1)<.002 for link in (v[:3],v[3:6])):
            self.clear()
            raise ValueError("invalid AMR1 link")
        # Two samples can share a clock tick. Consume the sequence and
        # honor explicit loss above, but count at most one pose per tick.
        if same_tick:
            return None

        # Anatomical right and up, normalized by total reach with equal links.
        right,up = (v[0]+v[3])*.5,(v[1]+v[4])*.5
        waving = up>.22 or (up>-.52 and v[5]>.55)
        if self.latched:
            # A lowered hand with the forearm still forward releases a
            # raised-hand hold, but it can still be part of the same sweep.
            if up>.10 or (self.latched=="sweep" and waving):
                self.release = None
            elif self.release is None:
                self.release = t
            elif t-self.release>=150:
                self.latched = None
                self.clear()
            return None

        # A sweep crosses both sides, then comes back toward center.
        if not waving or (self.swing and t-self.swing[1]>750):
            self.swing = None
        side = 1 if v[3]>.30 else -1 if v[3]<-.30 else 0
        if waving and side:
            if self.swing is None:
                self.swing = side,t,right,False
            elif side!=self.swing[0]:
                _,start,old,_ = self.swing
                self.swing = side,t,right,t-start>=100 and side*(right-old)>.25
        if self.swing and self.swing[3] and t-self.swing[1]>=70 and abs(v[3])<.10:
            action = "sweep"
        elif up>=.32:
            if self.hold is None or abs(right-self.hold[1])>.10:
                self.hold = t,right
            if t-self.hold[0]<360:
                return None
            action = "reach"
        else:
            self.hold = None
            return None
        self.clear()
        self.latched = action
        return dict(action=f"actions/{action}.json",sequence=seq,captured_ms=t)


def events(data):
    """Recognize whole packets in capture order, using their recorded clock."""
    if not data or len(data)%PACKET.size:
        raise ValueError("expected complete AMR1 packets")
    trigger = Trigger()
    for i in range(0,len(data),PACKET.size):
        event = trigger.feed(data[i:i+PACKET.size])
        if event:
            yield event


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording",type=Path)
    args = parser.parse_args()
    try:
        for event in events(args.recording.read_bytes()):
            print(json.dumps(event))
    except (OSError,ValueError) as exc:
        parser.error(str(exc))
