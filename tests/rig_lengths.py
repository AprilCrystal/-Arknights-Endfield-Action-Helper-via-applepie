"""Replay measured arm lengths against .17 shoulder targets, without game access.

First substitute bone offsets alone. Then pair each observed old arm pose with
modern targets in UpperChest coordinates. Neither verifies another rig's skinning.
"""
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
import sys

import numpy as np
from numpy.linalg import norm

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
import ArmMotion as motion
import ArmTest
import LargeCheck as large
import RigMap
import RigSwitch
import TraceReport as tr


def check_chest(c,actor):
    tree,arm,ids=RigSwitch.chain(c,actor)
    assert len(ids)==52 and tree.instances[tree.parents[arm[0]]]==ids["UpperChest"]


def measurements(clips):
    observed=defaultdict(list)
    poses=defaultdict(list)
    for c in clips:
        for actor in RigMap.actors(c):
            name=actor[8].rsplit("_",1)[0]
            check_chest(c,actor)
            for p in c.points.values():
                if p.gen!=int(actor[2]) or p.name!="SMC.CompleteJob.after" or not p.valid: continue
                shoulder,upper,lower,hand=(p.pose[r] for r in tr.ARM)
                a,b=lower[0],hand[0]
                # Legacy logs lack a parent basis. Compare three rotation-invariant
                # distances independently against the actual world positions.
                e=np.subtract(lower[2],upper[2])
                v=np.subtract(hand[2],lower[2])
                error=max(abs(norm(a)-norm(e)),abs(norm(b)-norm(v)),
                          abs(norm(a+tr.rotmatrix(lower[1])@b)-norm(e+v)))
                # Fit all three links to a single rotation and uniform scale.
                # This is a consistency residual, not a measured torso basis.
                ru=tr.rotmatrix(upper[1])
                local=np.column_stack((upper[0],ru@a,ru@tr.rotmatrix(lower[1])@b))
                world=np.column_stack((np.subtract(upper[2],shoulder[2]),e,v))
                u,_,vt=np.linalg.svd(world@local.T)
                rot=u@np.diag([1,1,np.linalg.det(u@vt)])@vt
                scale=np.sum((rot@local)*world)/np.sum(local*local)
                residual=norm((scale*rot@local-world)[:,1:].sum(axis=1))
                assert max(error,residual)<tr.WORLD_EPS,(name,p.frame,error,residual)
                mixed=any(t.gen!=p.gen for t in c.frames[p.frame])
                observed[name].append(((a,b),error,mixed,residual))
                if not mixed: poses[name].append((tr.rotmatrix(shoulder[1])@local[:,1:]).T)
    rigs={}
    for name,rows in observed.items():
        offsets={r[0] for r in rows if not r[2]}
        assert len(offsets)==1 and all(r[0] in offsets for r in rows)
        rigs[name]=offsets.pop()
        a,b=map(norm,rigs[name])
        # Flexion is monotone in radius for the two measured, unscaled links.
        radii=np.array([.955,.38])*(a+b)
        lo,hi=np.degrees(np.arccos((radii**2-a*a-b*b)/(2*a*b)))
        assert 20<=lo<=hi<=140
        print(f"{name} samples={len(rows)} mixed={sum(r[2] for r in rows)} "
              f"links={a:.6f}+{b:.6f} length={a+b:.6f} flexion={lo:.2f}..{hi:.2f}deg "
              f"max_distance_error={max(r[1] for r in rows):.3g} fit_wrist={max(r[3] for r in rows):.3g}")
    assert len(rigs)==4
    return rigs,poses


def substitute(p,offsets):
    # Keep the .17 shoulder pivot and current joint rotations. Rebuild the
    # baseline wrist and elbow so the solver also checks the substituted FK.
    pose=p.pose.copy()
    for role,offset in zip(tr.ARM[2:],offsets):
        _,q,w,s=pose[role]
        pose[role]=(offset,q,w,s)
    result=replace(p,pose=pose)
    e,h=motion.arm_points(result)
    for role,relative in zip(tr.ARM[2:],(e,h)):
        local,q,_,scale=pose[role]
        pose[role]=(local,q,pose[tr.ARM[1]][2]+relative,scale)
    return result,norm(e)+norm(h-e)


def chest_proxy(name,poses,targets):
    # Full-weight angle stress only. Old logs lack feet/knees, so the relative
    # body-to-chest orientation is borrowed from each corresponding modern frame.
    def size(x): return norm(x,axis=-1,keepdims=True)
    def dot(a,b): return (a*b).sum(axis=-1,keepdims=True)
    def unit(x): return x/size(x)
    def angle(x): return np.degrees(np.arccos(np.clip(x,-1,1)))
    a,b=map(norm,poses[0])
    upper,lower=np.moveaxis(unit(np.array(poses)),1,0)[:,:,None,:]
    goal,pole=np.moveaxis(np.array(targets),1,0)
    goal=goal*(a+b)
    x,d=unit(goal),size(goal)
    y=unit(pole-x*dot(x,pole))
    along=(a*a-b*b+d*d)/(2*d)
    joint=x*along+y*np.sqrt(a*a-along*along)
    axis=np.cross(upper,unit(joint))
    cosine=dot(upper,unit(joint))
    # Carry the forearm through the shortest upper swing before measuring it.
    moved=lower+np.cross(axis,lower)+np.cross(axis,np.cross(axis,lower))/(1+cosine)
    turn=np.maximum(angle(cosine),angle(dot(moved,unit(goal-joint))))
    flex=angle(dot(upper,lower))
    assert np.max(turn)<=170 and turn.size==len(poses)*len(targets)
    print(f"{name} observed_flexion={flex.min():.2f}..{flex.max():.2f}deg "
          f"chest_proxy_pairs={turn.size} max_full_turn={turn.max():.3f}deg")


def replay(clips,rigs,poses):
    stats=defaultdict(list)
    targets=[]
    for c in clips:
        proof=ArmTest.inspect(c)
        assert c.version=="0.0.17" and proof["clip_space"]=="shoulder"
        check_chest(c,next(RigMap.actors(c)))
        axes=motion.calibration(c)
        controls={int(r[2]):np.array(tr.floats(r[8],3)) for r in c.rows["ik-control"]}
        for f,record in c.ik_apply.items():
            base=tr.only(c.frames[f],tr.B)
            e,h=motion.arm_points(base)
            goal,weight=controls[f],record[6]
            normalized=goal/(norm(e)+norm(h-e))
            parent=np.array(base.parent_basis).reshape(3,3,order="F")
            chest=tr.rotmatrix(base.pose[tr.ARM[0]][1])@np.linalg.inv(parent)
            targets.append((chest@normalized,chest@axes[f]@[.9,-.58,.08]))
            for name,offsets in rigs.items():
                p,length=substitute(base,offsets)
                start,_,rotations,elbow,wrist,error=large.solve(p,normalized*length,axes[f],weight)
                angle=max(large.turn(tr.rotmatrix(p.pose[k][1]),r) for k,r in zip(tr.ARM[1:3],rotations))
                move=norm(wrist-start)
                assert angle<=170*weight+.002 and move<=1.95*length and move<1.2,(name,c.cid,f)
                assert max(abs(norm(x)-norm(y)) for x,y in zip((elbow,wrist-elbow),offsets))<tr.LOCAL_EPS
                if weight==1: assert norm(wrist-normalized*length)<tr.LOCAL_EPS
                raw=norm(goal)/length
                stats[name].append((angle,move,error,weight==1,not .3799<=raw<=.9551,raw>1))
    assert stats.keys()==rigs.keys()
    for name,values in stats.items():
        angle,move,error,full,outside,unreachable=np.array(values).T
        print(f"{name} replay={len(values)} full={int(sum(full))} max_turn={max(angle):.3f}deg "
              f"max_move={max(move):.6f} full_FK_error={max(error):.3g} "
              f"without_rescaling_outside={int(sum(outside))} unreachable={int(sum(unreachable))}")
        assert len(values)==379 and sum(full)==172
        chest_proxy(name,poses[name],targets)


if __name__=="__main__":
    fixtures=[root/"captures"/f"F8-20261226-{clock}-6948-{i}.log" for i,clock in
              enumerate(("203957","204001","204019","204052","204111","204444"),8)]
    legacy=root/"dbgview.log"
    if legacy.is_file() and all(p.is_file() for p in fixtures):
        replay(tr.segments(fixtures),*measurements(tr.segments([legacy])))
    else:
        print("Skipped rig lengths, need original dbgview.log and .17 captures 8 through 13")
