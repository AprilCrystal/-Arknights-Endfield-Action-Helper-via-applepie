"""Offline FK replay of default Blend / Steer using recorded BipedIK.after poses.

Run with python -B tests/tangent_probe.py. Pass --holdout for the two older runs.
These are numerical stress cases, including incomplete trials, never live approvals.
"""
import argparse
from pathlib import Path
import sys

import numpy as np
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
import ArmMotion as motion
import TraceReport as tr


def dot(a,b): return np.sum(a*b,axis=-1,keepdims=True)
def length(a): return np.sqrt(dot(a,a))
def unit(a): return a/np.maximum(length(a),1.e-15)
def proj(a,axis): return a-dot(a,axis)*axis
def mul(m,v): return (m@v[...,None])[...,0]
def ease(t): return np.square(np.clip(t,0,1))*(3-2*np.clip(t,0,1))


def softened(v,threshold):
    """Bound the gain at the pole, matching the old unit tangent above 1.25 tau."""
    size=length(v)
    width=threshold*.25
    denom=np.where(size>=threshold+width,size,
                   threshold+np.maximum(0.,size-threshold+width)**2/(4*width))
    return v/denom


# Represent a shortest swing by its axis times the angle in radians.
def swing(a,b):
    a,b=unit(a),unit(b)
    v=np.cross(a,b)
    n=length(v)
    if np.any((n<1.e-6)&(dot(a,b)<0)): raise ValueError("antipodal swing")
    return np.where(n<1.e-6,0.,unit(v)*np.arctan2(n,dot(a,b)))


def rotate(r,v):
    n=length(r)
    d=np.cross(unit(r),v)
    return v+d*np.sin(n)+np.cross(unit(r),d)*(1-np.cos(n))


def blend(r,t):
    half=length(r)*.5
    # Match ArmIK.h's normalized linear interpolation for tiny angles.
    angle=np.where(np.cos(half)<.9995,t*half,np.arctan2(t*np.sin(half),1-t+t*np.cos(half)))
    return unit(r)*(2*angle)


def transport(axis,goal,cap,previous=None):
    """Move the previous reference to the new tangent plane and limit its turn."""
    result=np.empty_like(axis)
    for t in range(axis.shape[1]):
        a=axis[:,t]
        v=goal[:,t]
        if t:
            old=unit(proj(rotate(swing(axis[:,t-1],a),result[:,t-1]),a))
            if previous is not None: v=np.where(previous[:,t],v,old)
            angle=np.arctan2(dot(a,np.cross(old,v)),dot(old,v))
            angle=np.clip(angle,-cap,cap)
            v=old*np.cos(angle)+np.cross(a,old)*np.sin(angle)
        result[:,t]=unit(proj(v,a))
    return result


def poses(paths):
    data=[]
    live={}
    for c in tr.segments(paths):
        rows=[]
        for f in range(c.start,c.start+120):
            p=tr.only(c.frames[f],tr.B)
            if not p or not p.valid or not p.parent_basis: raise ValueError((c.cid,f))
            a,b,h=(p.pose[k] for k in tr.ARM[1:])
            parent=np.array(p.parent_basis).reshape(3,3,order="F")
            upper=tr.rotmatrix(a[1])@np.diag(a[3])
            rows.append([*parent.flat,*(upper@b[0]),*(upper@tr.rotmatrix(b[1])@np.diag(b[3])@h[0])])
        cid=int(c.cid)
        data.append((cid,c.start,rows))
        if len(c.ik_apply)==72 and not c.rows["motion"] and not c.rows["pose-source"]:
            measured=[]
            for f in sorted(c.ik_apply):
                measured.append(motion.arm_points(tr.only(c.frames[f],"IK.Applied"))-
                                motion.arm_points(tr.only(c.frames[f],tr.B)))
            live[cid]=(min(c.ik_apply)-c.start,int(c.rows["trial-end"][0][2])==3,np.array(measured))
    return data,live


class Replay:
    def __init__(self,data,reference=False):
        self.reference=reference
        self.cid,self.first,start,self.steer=np.array([(cid,f+s,s,mode) for cid,f,_ in data
                                                       for s in range(16,30) for mode in range(2)]).T
        t=np.arange(72)
        rows=np.array([v for _,_,v in data])
        window=rows[np.arange(len(data)).repeat(28)[:,None],start[:,None]+t]
        self.parent=window[:,:,:9].reshape(*window.shape[:2],3,3)
        self.inv=np.linalg.inv(self.parent)
        self.elbow=elbow=window[:,:,9:12]
        self.lower=lower=window[:,:,12:15]
        self.l,self.r=length(elbow),length(lower)
        self.hand=mul(self.parent,elbow+lower)
        self.axis=unit(self.hand)
        self.raw=proj(unit(np.array([.25,1.,.35])),self.axis)
        keys=np.array([0,.01,-.01,.01,0])
        k=t//18
        self.input=(self.steer[:,None,None]*(keys[k]+np.diff(keys)[k]*ease((t%18)/18))[None,:,None]
                    *np.array([1.,0.,0.]))
        self.weight=(ease((t+1)/18)*ease((72-t)/22))[None,:,None]
        theta=np.arctan2(length(np.cross(elbow,lower)),dot(elbow,lower))+.04
        self.radius=np.sqrt(self.l**2+self.r**2+2*self.l*self.r*np.cos(theta))
        self.ref=unit(elbow+lower)
        self.rest=proj(elbow,self.ref)

    def solve(self,tangent,aim_first=False):
        """Replicate the shipping two-bone solve, independent of the stored overlay."""
        # Only the automatic sideways sweep is replayed here. Radial commands
        # from manual control would need separate handling during handoff.
        aim=self.hand+.026*tangent
        if aim_first: aim+=self.input
        local=unit(mul(self.inv,aim))*self.radius
        offset=mul(self.parent,local)-self.hand
        if not aim_first: offset+=self.input
        offset/=np.maximum(1.,length(offset)/.033)
        target=mul(self.inv,self.hand+offset)
        d=np.clip(length(target),np.abs(self.l-self.r),self.l+self.r)
        axis=unit(target)
        hand=axis*d
        wanted=mul(self.parent,hand)-self.hand
        use=length(self.rest)>.005*self.l
        fallback=unit(np.cross(axis,np.where(np.abs(axis[...,1:2])<.8,[0.,1.,0.],[0.,0.,1.])))
        pole=np.where(use,rotate(swing(self.ref,axis),unit(self.rest)),fallback)
        pole=transport(axis,pole,.24,use)
        x=np.clip((d*d+(self.l-self.r)*(self.l+self.r))/(2*d),-self.l,self.l)
        elbow=axis*x+pole*np.sqrt(np.maximum(0.,(self.l-x)*(self.l+x)))
        # Conjugate the two shortest local swings into the shoulder frame.
        up=swing(self.elbow,elbow)
        lo=swing(self.lower,rotate(-up,hand-elbow))
        turn=2*np.sin(np.maximum(length(up),length(lo))*.25)
        w=self.weight*np.minimum(1.,.052/np.maximum(turn,1.e-12))
        up,lo=blend(up,w),blend(lo,w)
        e=rotate(up,self.elbow)
        h=e+rotate(up,rotate(lo,self.lower))
        residual=np.stack([mul(self.parent,e-self.elbow),mul(self.parent,h)-self.hand],axis=2)
        return residual,wanted,np.maximum(length(up),length(lo))

    def report(self,name,result,old):
        residual,wanted,turn=result
        wrist=residual[:,:,1]
        step=np.linalg.norm(np.diff(np.pad(residual,((0,0),(1,1),(0,0),(0,0))),axis=1),axis=-1)
        i,t=np.unravel_index(step[:,:,1].argmax(),step.shape[:2])
        def cosine(target):
            mask=(self.weight>.3)&(length(target)>.0005)
            return dot(unit(target),unit(wrist))[mask].min()
        rel=length(wrist)/np.maximum(length(old[0][:,:,1]),1.e-10)
        orig=length(wrist-old[0][:,:,1])
        detail=""
        if self.reference:
            sample=(self.cid==4)&(self.first==4208)&(self.steer==0)
            detail=(f"#4={step[sample,:,1].max():.7f} "
                    f"outside_4_11={step[(self.cid!=4)&(self.cid!=11),:,1].max():.7f} ")
        print(f"{name:14s} elbow={step[:,:,0].max():.7f} wrist={step[:,:,1].max():.7f} "
              f"#{self.cid[i]}/{self.first[i]+t}/{'S' if self.steer[i] else 'B'} "
              f"{detail}blend={step[self.steer==0,:,1].max():.7f} "
              f"cos={cosine(wanted):.5f} old_cos={cosine(old[1]):.5f} mean_ratio={rel.mean():.5f} "
              f"max_diff={orig.max():.6f} max_turn={np.degrees(turn.max()):.5f} "
              f"tiny={int((turn<6.33e-6).sum())}")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--holdout",action="store_true")
    args=parser.parse_args()
    paths=sorted(p for p in (root/"captures").glob("F8-*-7664-*.log") if int(p.stem.split("-")[-1])<=22)
    data,live=poses(paths)
    assert [x[0] for x in data]==list(range(1,23))
    r=Replay(data,True)
    raw=r.raw
    size=length(raw)
    print(len(data),"captures",len(r.cid),"windows",len(r.cid)*72,"planner samples")
    assert size.min()>1.e-7
    old=r.solve(unit(raw))
    for cid,(s,steer,measured) in live.items():
        i,=np.flatnonzero((r.cid==cid)&(r.steer==steer)&(r.first==data[cid-1][1]+s))
        err=np.linalg.norm(measured-old[0][i],axis=-1).max(axis=0)
        print(f"#{cid} live FK errors {err[0]:.7g} / {err[1]:.7g}")
        assert max(err)<1.e-5
    r.report("deployed",old,old)
    for threshold in (.15,.2,.25,.3,.35):
        r.report(f"soft {threshold}",r.solve(softened(raw,threshold)),old)
    for cap in (.11,.18):
        r.report(f"carry {cap}",r.solve(transport(r.axis,unit(raw),cap)),old)
    for threshold in (.18,.20,.22,.25):
        r.report(f"aim {threshold}",r.solve(softened(raw,threshold),True),old)
    if args.holdout:
        for pid in (17580,29424):
            data,_=poses(sorted((root/"captures").glob(f"F8-*-{pid}-*.log")))
            print(pid,len(data),"holdout captures")
            held=Replay(data)
            old=held.solve(unit(held.raw))
            held.report("deployed",old,old)
            held.report("aim 0.2",held.solve(softened(held.raw,.2),True),old)


if __name__=="__main__":
    main()
