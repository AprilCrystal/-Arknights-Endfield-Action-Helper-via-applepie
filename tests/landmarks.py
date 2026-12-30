"""Round-trip known poses through synthetic landmarks and the real binary reader."""
from pathlib import Path
from types import SimpleNamespace as Obj
import numpy as np
import PoseInput
from TraceReport import rotmatrix


def landmark_result(points,mirror=False):
    image = [Obj(x=.36,y=.6,presence=.9,visibility=.95) for _ in range(33)]
    world = image.copy()
    for k,p in zip(PoseInput.INDICES,points):
        x,y,z = p
        world[k] = Obj(x=-x if mirror else x,y=y,z=z,presence=.98,visibility=1.)
    return Obj(pose_world_landmarks=[world],pose_landmarks=[image])


def packets(source):
    actor = np.array([[0,0,1],[0,1,0],[-1,0,0]])
    with Path(source).with_suffix(".amr").open("wb") as out:
        for i,line in enumerate(Path(source).read_text().splitlines(),1):
            v = np.fromstring(line,sep=" ")
            parent = v[23:32].reshape(3,3,order="F")
            ru,rl = rotmatrix(v[3:7]),rotmatrix(v[7:11])
            upper = parent @ ru @ (v[17:20]*v[11:14])
            lower = parent @ ru @ (v[17:20]*(rl @ (v[20:23]*v[14:17])))
            a,b = actor.T @ upper,actor.T @ lower
            # Different proportions from the target character, rotated camera,
            # shifted origin, alternating horizontal reflection.
            s = np.array([.18,.46,0])
            e = s+a*(.32/np.linalg.norm(a))
            w = e+b*(.27/np.linalg.norm(b))
            c,t = np.cos(.02*i),np.sin(.02*i)
            camera = -np.array([[c,0,t],[0,1,0],[-t,0,c]])
            body = np.array([[-.18,.46,0],s,e,w,[-.14,0,0],[.14,0,0]])
            points = body @ camera.T+[.3,-.1,.25]
            result = landmark_result(points,i%2)
            out.write(PoseInput.encode(result,int(v[0]),i,i*17,mirrored=bool(i%2)))

