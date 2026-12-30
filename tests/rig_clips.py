"""Replay an AMK2 clip on each observed arm, without opening the game.

The old logs have arm rotations but no torso frame. Hold each original arm
relative to UpperChest for one complete clip. Only the reference supplies
the moving torso and anatomical axes. These are numerical stress cases.
"""
import argparse
from collections import defaultdict
from pathlib import Path
import sys

import numpy as np
from numpy.linalg import norm

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
import ArmMotion as motion
from ArmMotion import check
import ArmTest
import RigMap
import RigSwitch
import TraceReport as tr


def original_arms(path):
    for c in tr.segments([path]):
        for actor in RigMap.actors(c):
            tree,arm,ids=RigSwitch.chain(c,actor)
            parents=tuple(tree.parents[i] for i in arm)
            check(tree.instances[parents[0]]==ids["UpperChest"],"unexpected clavicle parent")
            for p in c.points.values():
                if p.name!="SMC.CompleteJob.after" or not p.valid or p.gen!=int(actor[2]): continue
                if any(t.gen!=p.gen for t in c.frames[p.frame]): continue
                yield actor[8].rsplit("_",1)[0],p,(arm,parents)


def torso(reference):
    c,=tr.segments([reference])
    check(ArmTest.inspect(c)["verified"]==120,"need a complete reference")
    axes=motion.calibration(c)
    chest={}
    for t in range(72):
        f=c.start+16+t
        p=tr.only(c.frames[f],tr.B)
        shoulder=p.pose[tr.ARM[0]]
        parent=np.array(p.parent_basis).reshape(3,3,order="F")
        chest[t]=parent@np.linalg.inv(tr.rotmatrix(shoulder[1])@np.diag(shoulder[3]))
        check(norm(chest[t].T@chest[t]-np.eye(3))<.0001,"reference chest scale")
    return chest,{t:axes[c.start+16+t] for t in range(72)}


def transplant(p,indices,chest):
    """Rebuild each world chain by FK from the measured local poses."""
    out={}
    for t,basis in chest.items():
        q=tr.Point(t,0,p.gen,0,0,"offline-proxy","pose",basis=indices)
        world=np.zeros(3)
        for i,key in enumerate(tr.ARM):
            pos,rot,_,scale=p.pose[key]
            if i==1: q.parent_basis=tuple(basis.flatten("F"))
            world=world+basis@pos
            scale=scale or (1.,1.,1.)
            q.pose[key]=(pos,rot,tuple(world),scale)
            basis=basis@tr.rotmatrix(rot)@np.diag(scale)
        out[t]=q
    return out


def run(clip,reference,source):
    compiled=motion.compile_clip(clip)
    wire=compiled[1]
    check(wire.startswith(b"AMK2 "),"expected a shoulder-space clip")
    keys=[]
    for line in wire.splitlines()[1:]:
        f,x,y,z,g=map(int,line.split())
        keys.append((f,np.array([x,y,z])/1.e6,g/1000))
    target,gain=zip(*(motion.sample(keys,t) for t in range(72)))
    weights=np.array([motion.ease((t+1)/18)*motion.ease((72-t)/22)*g for t,g in enumerate(gain)])
    chest,axes=torso(reference)
    report=defaultdict(list)
    for name,p,indices in original_arms(source):
        poses=transplant(p,indices,chest)
        try:
            proof,rows=motion._preview_poses(poses,axes,compiled,0,raw_steps=True)
            check(max(abs(rows[:,1]-weights))<.000002,"blend weights")
            elbow,hand=np.moveaxis(np.array([motion.arm_points(poses[t]) for t in range(72)]),1,0)
            length=norm(elbow,axis=1)+norm(hand-elbow,axis=1)
            goal=np.array([axes[t]@target[t] for t in range(72)])*length[:,None]
            check(max(norm(rows[:,4:7]-goal,axis=1))<.000002,"arm-length scaling")
            e=elbow+rows[:,13:16]
            h=hand+rows[:,10:13]
            for a,b in ((elbow,e),(hand-elbow,h-e)):
                check(max(abs(norm(a,axis=1)-norm(b,axis=1)))<tr.LOCAL_EPS,"link length changed")
            full=weights==1
            residual=norm(h-goal,axis=1)/length
            check(np.all(residual[full]<.00001),"full-weight wrist missed target")
            # Each of the two joints rotates by no more than 170 degrees
            # times the envelope. Apply the arc length bound at both edges.
            edge=norm(h-hand,axis=1)/length
            for i in (0,71):
                check(edge[i]<=2*np.deg2rad(170)*weights[i]+.00001,"blend boundary")
            report[name].append((proof["max_angle"],proof["max_weighted_error"],
                                 max(residual[full],default=0.),edge[0],edge[-1]))
        except ValueError as exc:
            raise ValueError(f"{clip.name} {name} frame {p.frame}: {exc}") from exc
    check(report,"no usable arms")
    nfull=int(np.count_nonzero(weights==1))
    print(f"{clip.name} proxy torso={reference.name}, full-weight steps per pose={nfull}")
    for name,values in sorted(report.items()):
        turn,error,full,first,last=np.max(values,axis=0)
        relative=f"{full:.3g}" if nfull else "n/a"
        print(f"{name} poses={len(values)} frames={72*len(values)} peak={turn:.3f}deg "
              f"wrist_error={error:.3g} full_relative={relative} edges={first:.3%}/{last:.3%}")
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips",type=Path,nargs="*")
    parser.add_argument("--reference",type=Path,default=root/"captures"/"F8-20261226-205333-6948-29.log")
    args=parser.parse_args()
    source=root/"dbgview.log"
    for clip in args.clips or [root/"actions"/"high-wave.json"]:
        run(clip,args.reference,source)
