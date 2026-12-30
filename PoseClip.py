"""Turn a continuous AMR1 recording or verified live take into an editable gesture.

By default a small body-space displacement is added to the original wrist.
With --shoulder and --reference the output is a full shoulder-relative
target in units of the measured arm length, suitable for AMK2.
For a .log, recover only the user's own keyframes or filtered shoulder targets.
No original animation, game identifiers or playback receipts enter the action.
No device, plugin or request file is opened.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from ArmMotion import arm_points, calibration, check, compile_keys, preview, sample
from PoseInput import PACKET
import TraceReport as tr


def arm_ratio(recording):
    """Use the avatar's measured proportions, independent of camera scale."""
    ratios=[]
    for points in recording.frames.values():
        p=tr.only(points,tr.B)
        if not (p and p.valid and p.parent_basis): continue
        u,l,h=(p.pose[k] for k in tr.ARM[1:])
        if not u[3] or not l[3]: continue
        parent=np.array(p.parent_basis).reshape(3,3,order="F")
        a=parent@tr.rotmatrix(u[1])@np.diag(u[3])
        upper=np.linalg.norm(a@l[0])
        lower=np.linalg.norm(a@tr.rotmatrix(l[1])@np.diag(l[3])@h[0])
        if min(upper,lower)>.01: ratios.append(upper/(upper+lower))
    check(len(ratios)>=72 and len(recording.rows["actor"])==1,"need one continuous reference rig")
    return float(np.median(ratios))


def _within_shoulder(points,step=True):
    radius=np.linalg.norm(points,axis=1)
    if not (np.all((radius>=.38)&(radius<=.955)) and
            np.all(points>=(.22,-.55,.10)) and np.all(points<=(.92,.75,.75))):
        return False
    cross=np.cross(points/radius[:,None],(.9,-.58,.08))
    return bool(np.all(np.linalg.norm(cross,axis=1)>=.1) and
                (not step or np.all(np.linalg.norm(np.diff(points,axis=0),axis=1)<=.055)))


def _read(data,ratio,extent,shoulder):
    check(0<ratio<1 and .003<=extent<=.03,"invalid proportions or extent")
    check(not shoulder or extent==.018,"a shoulder target cannot use an offset extent")
    check(len(data)>=2*PACKET.size and len(data)%PACKET.size==0,"expected at least two complete AMR1 packets")
    times,reach=[],[]
    owner=previous=0
    for tag,session,seq,stamp,*values in PACKET.iter_unpack(data):
        check(tag==b"AMR1" and session and (not owner or owner==session) and seq>previous,"session or ordering")
        check(not times or 0<stamp-times[-1]<=125,"timestamp gap or replay")
        u,v=np.array(values[:6]).reshape(2,3)
        x,y,score=values[6:]
        check(0<=x<=1 and 0<=y<=1 and .6<=score<=1,"tracking lost")
        check(abs(u@u-1)<.002 and abs(v@v-1)<.002,"invalid arm direction")
        reach.append((u*ratio+v*(1-ratio))*(1. if shoulder else extent))
        times.append(stamp)
        owner,previous=session,seq
    # Preserve relative timing even with irregular frame delivery.
    reach=np.array(reach)
    if shoulder:
        # A bad sample can fall between output frames. Do not silently
        # project it into the playable range or hide it by resampling.
        check(_within_shoulder(reach,False),"source exceeds shoulder workspace")
    ticks=np.array([t-times[0] for t in times],float)
    grid=np.linspace(0,ticks[-1],72)
    path=np.array([np.interp(grid,ticks,axis) for axis in reach.T]).T
    return path,int(ticks[-1]),ticks*71/ticks[-1],reach


def wrist_path(data,ratio=.5,extent=.018,*,shoulder=False):
    return _read(data,ratio,extent,shoulder)[:2]


def _wire_error(wire,ticks,positions):
    # Unpack the quantized payload, then evaluate it with the independent
    # per-frame sampler used for verifying game captures.
    keys=[]
    for row in wire.splitlines()[1:]:
        f,x,y,z,g=map(int,row.split())
        keys.append((f,np.array([x,y,z])/1e6,g/1000))
    out=np.array([sample(keys,t)[0] for t in ticks])
    return float(np.linalg.norm(out-positions,axis=1).max())


def fit(path,tolerance=.0008,*,shoulder=False):
    """Fewest bounded smoothstep segments within a worst-frame error budget."""
    check(path.shape==(72,3) and np.isfinite(path).all() and tolerance>0,"invalid path")
    if shoulder:
        check(_within_shoulder(path),"shoulder workspace or speed")
    keys=np.round(path,6)
    best=[None]*72
    best[0]=(1,0.,[0])
    for end in range(1,72):
        for start,state in enumerate(best[:end]):
            if state is None or (best[end] and state[0]+1>best[end][0]): continue
            t=np.linspace(0,1,end-start+1)[:,None]
            segment=keys[start]+(keys[end]-keys[start])*t*t*(3-2*t)
            error=float(np.linalg.norm(path[start:end+1]-segment,axis=1).max())
            if error>tolerance: continue
            if shoulder:
                if not _within_shoulder(segment): continue
            else:
                length=np.linalg.norm(segment,axis=1)
                if length.min()<.003 or length.max()>.030001 or np.linalg.norm(np.diff(segment,axis=0),axis=1).max()>.006:
                    continue
            candidate=(state[0]+1,max(error,state[1]),state[2]+[end])
            if not best[end] or candidate<best[end]: best[end]=candidate
    check(best[-1] and best[-1][0]<=12,"gesture exceeds the offset, speed or 12-key limit")
    _,_,indices=best[-1]
    clip={"space":"shoulder" if shoulder else "body","keys":[{"frame":i,"offset":keys[i].tolist()} for i in indices]}
    _,wire=compile_keys(clip)
    error=_wire_error(wire,range(72),path)
    check(error<=tolerance,"quantized keyframes exceed fitting tolerance")
    return clip,error


def convert(data,reference=None,extent=.018,*,shoulder=False):
    check(not shoulder or reference is not None,"--shoulder needs a measured --reference")
    ratio=arm_ratio(reference) if reference is not None else .5
    path,ms,ticks,source=_read(data,ratio,extent,shoulder)
    tolerance=.01 if shoulder else .0008
    clip,error=fit(path,tolerance,shoulder=shoulder)
    metrics=dict(samples=len(data)//PACKET.size,duration_ms=ms,upper_ratio=ratio,
                 keys=len(clip["keys"]),max_fit_error=error)
    compiled=compile_keys(clip)
    if shoulder:
        metrics["max_sample_error"]=_wire_error(compiled[1],ticks,source)
        check(metrics["max_sample_error"]<=tolerance,"gesture misses original samples after quantization")
    if reference is not None:
        metrics["preview"]=preview(reference,compiled)[0]
    return clip,metrics


def recover(path):
    """Recover a complete action without turning a failed take into a new command."""
    import ArmTest
    clips,duplicates=tr.read_logs([Path(path)])
    check(len(clips)==1 and not duplicates,"select one complete action log")
    c=clips[0]
    check(len(c.rows["version"])==1 and c.rows["version"][0][-1]=="bounded-ik","expected a live action")
    verified=ArmTest.inspect(c)
    check(verified["mode"]=="steer" and verified["applied"]==72 and not verified["withdrawn"]
          and verified["verified"]==120,"need a complete 72-frame action without withdrawal")
    frames=sorted(c.ik_apply)
    check(frames==list(range(frames[0],frames[0]+72)),"non-contiguous action")
    if c.rows["motion-key"]:
        source=c.rows["motion"][0][2]
        clip={"space":verified["clip_space"],"keys":[
              dict(frame=int(row[2]),offset=[round(v,6) for v in tr.floats(row[3],3)],gain=round(float(row[4]),3))
              for row in c.rows["motion-key"]]}
        error=0.
    else:
        source=verified.get("stream")
        check(source=="AMR2","expected keyframes or a shoulder stream")
        # Undo only the changing torso frame and arm length. The stored
        # target already contains damping. Do not filter it a second time.
        axes=calibration(c)
        control={int(r[2]):tr.floats(r[8],3) for r in c.rows["ik-control"]}
        targets=[]
        for f in frames:
            elbow,wrist=arm_points(tr.only(c.frames[f],tr.B))
            length=np.linalg.norm(elbow)+np.linalg.norm(wrist-elbow)
            targets.append(np.linalg.solve(axes[f],control[f])/length)
        clip,error=fit(np.asarray(targets),.02,shoulder=True)
    summary,steps=preview(c,compile_keys(clip),start=frames[0])
    # Compare to the actually observed overlay on each original animation
    # frame. The JSON itself only stores the normalized custom targets.
    residual=[]
    ratios=[]
    for f,row in zip(frames,steps):
        base=arm_points(tr.only(c.frames[f],tr.B))
        measured=arm_points(tr.only(c.frames[f],"IK.Applied"))
        residual.append(float(np.linalg.norm(base[1]+row[10:13]-measured[1])))
        ratios.append(residual[-1]/(np.linalg.norm(base[0])+np.linalg.norm(base[1]-base[0])))
    check(summary["min_cosine"]>.75 and (max(ratios)<=.02 if source=="AMR2" else max(residual)<tr.LOCAL_EPS),
          "recovered clip did not reproduce the verified wrist")
    return clip,dict(source=source,samples=72,keys=len(clip["keys"]),max_sample_error=error,
                     max_wrist_error=max(residual))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("recording",type=Path)
    p.add_argument("output",type=Path,help="new .json file")
    p.add_argument("--reference",type=Path,help="single F8 recording with body axes for proportion fitting and IK preview")
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--extent",type=float,default=.018,help="offset at full arm extension, in game units")
    mode.add_argument("--shoulder",action="store_true",help="fit an AMK2 reach using the reference arm proportions")
    args=p.parse_args()
    try:
        check(args.output.suffix.lower()==".json","expected .json output")
        c=None
        if args.reference:
            clips,_=tr.read_logs([args.reference])
            check(len(clips)==1 and clips[0].healthy,"expected one healthy F8 recording")
            c=clips[0]
        if args.recording.suffix.lower()==".log":
            check(c is None and not args.shoulder and args.extent==.018,"a live take includes its own space and rig")
            result,summary=recover(args.recording)
        else:
            result,summary=convert(args.recording.read_bytes(),c,args.extent,shoulder=args.shoulder)
        with args.output.open("x",encoding="utf-8") as out:
            json.dump(result,out,indent=2)
            out.write("\n")
        print(args.output,summary)
    except (ValueError,OSError,IndexError,KeyError,ArithmeticError) as e:
        p.error(str(e))
