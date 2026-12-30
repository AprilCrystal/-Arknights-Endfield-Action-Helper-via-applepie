"""Generate a synthetic Pose Landmarker performance without a camera or model.

From ModMain, run python tests/make_wave.py new.amr, then run
python PoseClip.py new.amr new.json --shoulder --reference captures/F8-20261226-200441-31868-39.log
"""
import argparse
import math
from pathlib import Path
import sys
from types import SimpleNamespace as Point

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import PoseInput as pose


def landmarks(mirrored=False):
    """49 samples over 1.2 seconds, with a moving camera and fixed link lengths."""
    beats = [(0,.57,.14,.38),(18,.37,.61,.31),(31,.73,.41,.26),
             (44,.37,.64,.28),(57,.70,.43,.25),(71,.54,.14,.40)]
    upper,lower = .255,.275
    for i in range(49):
        stamp = i*25 + (0,2,-1)[i%3]
        t = stamp*71/1200
        a,b = next((a,b) for a,b in zip(beats,beats[1:]) if t<=b[0])
        phase = .5-.5*math.cos(math.pi*(t-a[0])/(b[0]-a[0]))
        hand = (np.array(a[1:])*(1-phase)+np.array(b[1:])*phase)*(upper+lower)
        # Place the elbow on the circle fixed by these two link lengths.
        radius = np.linalg.norm(hand)
        axis = hand/radius
        pole = np.array([1.,-.61,-.1])
        bend = pole-axis*(pole@axis)
        along = (radius**2+upper**2-lower**2)/(2*radius)
        elbow = axis*along + bend/np.linalg.norm(bend)*math.sqrt(upper**2-along**2)
        shoulder = np.array([.20,.47,0.])
        landmarks = ([-.20,.47,0.],shoulder,shoulder+elbow,shoulder+hand,[-.14,0,0],[.14,0,0])
        yaw = .32+.07*math.sin(i/12)
        c,s = math.cos(yaw),math.sin(yaw)
        camera = np.array([[-c,0.,-s],[0.,-1.,0.],[s,0.,-c]])
        world,image = [None]*33,[None]*33
        for k,v in zip(pose.INDICES,landmarks):
            x,y,z = camera@v
            if mirrored: x=-x
            world[k] = Point(x=x,y=y,z=z,visibility=.96,presence=.98)
            image[k] = Point(x=.5+.55*x,y=.67+.55*y,z=z,visibility=.94,presence=.99)
        result = Point(pose_world_landmarks=[world],pose_landmarks=[image])
        yield stamp,result


def wave(mirrored=False):
    return b"".join(pose.encode(result,71,i,stamp,mirrored=mirrored)
                    for i,(stamp,result) in enumerate(landmarks(mirrored),1))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("output",type=Path)
    args=p.parse_args()
    with args.output.open("xb") as stream:
        stream.write(wave())
