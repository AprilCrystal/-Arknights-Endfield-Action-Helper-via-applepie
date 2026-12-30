"""Produce numeric C++ fixtures from one fresh reference pose per game frame."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from TraceReport import ARM, B, only, rotmatrix, unique_segments, floats
import ArmMotion
from landmarks import packets


def unit(v):
    length=np.linalg.norm(v)
    if length<1.e-6: raise ValueError("degenerate basis")
    return v/length


def frame(a,b):
    x=unit(a)
    z=unit(np.cross(a,b))
    return np.stack((x,np.cross(z,x),z),axis=1)


def render_fixture(paths,out):
    """Save measured values for the C++ online palette check, without reconstructing any poses."""
    count=0
    with (open(out,"w",encoding="ascii") as stream,
          open("bin/stream-replay.txt","w",encoding="ascii") as tracking,
          open("bin/body-replay.txt","w",encoding="ascii") as bodies):
        for c in unique_segments(paths):
            if c.healthy and len(c.rows["actor"])==1 and len(c.rows["body-axes"])==120:
                stream_fixture(c,tracking)
                body_fixture(c,bodies)
            if c.version!="0.0.11" or not c.healthy: continue
            for f,pts in sorted(c.frames.items()):
                p=only(pts,B)
                stages=[only(pts,s) for s in ("Loop.UpdateAllRenderers.before","SRP.RenderLoop.after",
                                             "Loop.FinishFrameRendering.after")]
                if not p or not p.valid or not p.basis or not p.parent_basis or not all(stages): continue
                k=[t for t in c.skins if t.frame==f and t.gen==p.gen]
                if not k or any(t.mapping!=2 or not t.full_pack for t in k): continue
                events=[t for t in c.natives if t[0]==f and t[6]!="Animator.Stage"]
                stores=[w for w in c.stores if w.frame==f]
                if len(stores)!=4 or len(events)!=2: continue
                print(f,p.gen,p.tid,p.tick,*(s.tick for s in stages),c.freq,c.start,*p.parent_basis,file=stream)
                for i,role in enumerate(ARM):
                    pos,q,w,scale=p.pose[role]
                    print(p.basis[0][i],p.basis[1][i],*pos,*q,*w,*scale,file=stream)
                for w in stores: print(w.tid,w.start,w.end,w.caller,w.mask,w.channels,w.changed,file=stream)
                for t in events: print(int(t[6]=="Animator.MorphStream"),t[5],file=stream)
                print(len(k),file=stream)
                for t in k:
                    print(t.mesh,t.tick,t.began,t.packed,t.returned,*t.slots,file=stream)
                    for i in range(4):
                        key=f,p.gen,t.index,t.mesh,i
                        print(*c.matrices[key].flatten("F"),*c.live_binds[key].flatten("F"),file=stream)
                count+=1
    print(f"Palette replay: {count} frames")


# Feed the shipping trial planner original FK poses, measured time steps and
# a second implementation of the anatomical basis. Older logs may lack it.
def stream_fixture(c,stream):
    poses=[only(c.frames[f],B) for f in range(c.start,c.start+120)]
    if not all(p and p.valid and p.basis and p.parent_basis for p in poses): return
    try:
        axes=ArmMotion.calibration(c,refit=True)
    except ValueError as e:
        print(f"Skipped stream rehearsal on {c.path.name}: {e}")
        return
    if len(axes)!=120: return
    print(c.start,c.freq,poses[0].gen,file=stream)
    for f,p in enumerate(poses,c.start):
        print(f,p.tick,*p.parent_basis,*axes[f].flatten("F"),file=stream)
        for i,role in enumerate(ARM):
            pos,q,w,scale=p.pose[role]
            print(p.basis[0][i],p.basis[1][i],*pos,*q,*w,*scale,file=stream)


def body_fixture(c,stream):
    groups={}
    for r in c.rows["body-joint"]:
        groups.setdefault(int(r[2]),{})[int(r[5])]=floats(r[8],3)
    for f,joints in sorted(groups.items()):
        if set(joints)!=set(range(21))|{54}: continue
        coords={k:np.array(v) for k,v in joints.items()}
        try:
            basis=ArmMotion.refit_axes(coords)
        except ValueError:
            continue
        print(f,*basis.flatten("F"),*(v for k in sorted(joints) for v in joints[k]),file=stream)


def export(paths,out):
    errors=[]
    with open(out,"w",encoding="ascii") as stream:
        for ix,c in enumerate(unique_segments(paths)):
            previous=None
            for f,pts in sorted(c.frames.items()):
                b=only(pts,B)
                p=b if b and b.valid else only(pts,"SMC.CompleteJob.after")
                if not p or not p.valid: continue
                u,v,h=(p.pose[k] for k in ARM[1:])
                a=np.subtract(v[2],u[2])
                b=np.subtract(h[2],v[2])
                ru,rv=rotmatrix(u[1]),rotmatrix(v[1])
                su,sv=(s[3] or (1,1,1) for s in (u,v))
                au=ru @ (np.asarray(su)*v[0])
                bv=ru @ (np.asarray(su)*(rv @ (np.asarray(sv)*h[0])))
                if p.basis:
                    if p.basis[1][2:]!=p.basis[0][1:3]: continue
                    parent=(np.array(p.parent_basis).reshape(3,3,order="F") if p.parent_basis
                            else rotmatrix(p.parent_q))
                else:
                    # 0.0.7 omitted parent rotation & scales. Fit an orthonormal
                    # reference frame only for this offline replay.
                    parent=frame(a,b) @ frame(au,bv).T
                err=np.linalg.norm(parent@(au+bv)-(a+b))
                errors.append(err)
                dt=(p.tick-previous.tick)/c.freq if previous and previous.gen==p.gen else 0
                previous=p
                print((ix+1)*1000+p.gen, f, dt, *u[1], *v[1], *v[0], *h[0], *su, *sv,
                      *parent.flatten("F"), *(a+b), file=stream)
    if not errors: raise ValueError("no suitable pose")
    packets(out)
    print(f"Replay: {len(errors)} reference poses, reconstructed original wrist error median/max "
          f"{np.median(errors):.6g}/{max(errors):.6g} units")
    return errors


if __name__=="__main__":
    export(sys.argv[1:] or ["dbgview.log","DESKTOP-NH4LPKQ.log"],"bin/replay.txt")
    if len(sys.argv)==1:
        live=sorted(p for p in Path("captures").glob("F8-*.log")
                    if p.stat().st_size and b"[ActionMod Skeleton] end|" in p.read_bytes()[-1024:])
        if live:
            export(live,"bin/live-poses.txt")
            render_fixture(live,"bin/live-render.txt")
        else:
            Path("bin/live-poses.txt").unlink(missing_ok=True)
            Path("bin/live-render.txt").unlink(missing_ok=True)
            Path("bin/body-replay.txt").unlink(missing_ok=True)
            Path("bin/stream-replay.txt").unlink(missing_ok=True)
