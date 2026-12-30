"""Validate right-wrist clips and compare the measured trajectory to the request."""
from collections import defaultdict
import json
import math
from pathlib import Path
import subprocess
import numpy as np
import TraceReport as tr


def check(ok, message):
    if not ok:
        raise ValueError(message)


def unit(v):
    r = np.linalg.norm(v)
    check(np.isfinite(r) and r>1.e-5,"zero-length body axis")
    return v/r


def anatomical_axes(p,reference):
    """Use independent human landmarks to resolve the sign of the sagittal axis."""
    right = unit(p[14]-p[13])
    up = unit(p[13]+p[14]-p[1]-p[2])
    normal = unit(np.cross(right,up))
    up = np.cross(normal,right)
    if reference==1:
        legs = [unit(p[i+14]-p[i]) for i in (5,6)]
        minimum = .19
    else:
        check(reference==2,"unknown body axes reference")
        legs = []
        for i in (1,2):
            line = p[i+4]-p[i]
            length = np.linalg.norm(line)
            check(length>.08,"degenerate hip to ankle")
            v = p[i+2]-p[i]
            legs.append(v-line*(line@v)/(length*length))
        minimum = .0078
    if (legs[0]+legs[1])@normal<0: normal=-normal
    check(min(x@normal for x in legs)>minimum and unit(legs[0]+legs[1])@normal>.29,
          "ambiguous forward axis")
    return np.stack((right,up,normal),axis=1)


def refit_axes(p):
    """Offline only. Re-evaluate old recordings with the dual knee reference."""
    check(unit(p[2]-p[1])@unit(p[14]-p[13])>=.65,"shoulder and hip lines disagree")
    bases = []
    for method in (1,2):
        try:
            b = anatomical_axes(p,method)
        except ValueError:
            continue
        bases.append(b)
    check(bases and bases[0][:,2]@bases[-1][:,2]>.99,"missing or conflicting body reference")
    return bases[-1]


def calibration(c,*,refit=False):
    """Independently recover each basis from all 22 logged body points."""
    joints = defaultdict(dict)
    result = {}
    for r in c.rows["body-joint"]:
        key = tuple(map(int,r[2:5]))
        role = int(r[5])
        check(role not in joints[key],"duplicate body role")
        joints[key][role] = (int(r[6]),int(r[7]),np.array(tr.floats(r[8],3)),tr.floats(r[9],4),tr.floats(r[10],3))
    for r in c.rows["body-axes"]:
        f,g,seq,ok,start,end = map(int,r[2:8])
        if not ok and not refit:
            continue
        bp = tr.only(c.frames[f],tr.B)
        next_stage = tr.only(c.frames[f],"Loop.UpdateAllRenderers.before")
        check(bp and bp.valid and next_stage and (bp.gen,bp.seq)==(g,seq) and
              bp.stop<=start<=end<next_stage.tick and f not in result,"bad body sample timing")
        j = joints[f,g,seq]
        check(set(j)==set(range(21))|{54} and len(set(a[0] for a in j.values()))==22,"incomplete body")
        for i,role in enumerate(tr.ARM):
            idx,parent,w,rot,local = j[12+i*2]
            pos,q,world,_ = bp.pose[role]
            check((idx,parent)==(bp.basis[0][i],bp.basis[1][i]) and tr.angle(rot,q)<.001 and
                  math.dist(local,pos)<.00001 and math.dist(w,world)<.0004,"different body and baseline")
        p = {i:entry[2] for i,entry in j.items()}
        if refit:
            result[f] = refit_axes(p)
            continue
        check(len(r)==(10 if c.version in ("0.0.15","0.0.16","0.0.17") else 9),"incomplete body axes record")
        reference = int(r[9]) if len(r)==10 else 1
        if c.version in ("0.0.15","0.0.16","0.0.17"):
            check(unit(p[2]-p[1])@unit(p[14]-p[13])>=.649,"shoulder and hip lines disagree")
        expected = anatomical_axes(p,reference)
        basis = np.array(tr.floats(r[8],9)).reshape(3,3,order="F")
        # World coordinates have float rounding at the game's current origin.
        check(np.max(abs(basis-expected))<.002 and
              np.max(abs(basis.T@basis-np.eye(3)))<.00001,"body axes mismatch")
        result[f] = basis
    if result:
        check(len({np.sign(np.linalg.det(b)) for b in result.values()})==1,"handedness flip")
        for frame,basis in result.items():
            if frame-1 in result:
                check(min(np.diag(result[frame-1].T@basis))>=.8,"abrupt body turn")
    return result


def sample(keys,frame):
    for (a,x,g),(b,y,h) in zip(keys,keys[1:]):
        if frame<=b:
            t = (frame-a)/(b-a)
            s = t*t*(3-2*t)
            return x+(y-x)*s, g+(h-g)*s
    raise ValueError("frame outside clip")


def validate(keys,large=False):
    check(2<=len(keys)<=12 and keys[0][0]==0 and keys[-1][0]==71,"expected 2–12 keys from frame 0 to 71")
    check(all(a[0]<b[0] for a,b in zip(keys,keys[1:])),"key order")
    prev,gain = keys[0][1:]
    for frame in range(72):
        p,g = sample(keys,frame)
        if large:
            check(.37999<=np.linalg.norm(p)<=.95501 and np.linalg.norm(p-prev)<=.05501 and
                  .21999<=p[0]<=.92001 and -.55001<=p[1]<=.75001 and .09999<=p[2]<=.75001,
                  f"shoulder target or speed at frame {frame}")
            pole=np.array([.9,-.58,.08])
            check(np.linalg.norm(np.cross(unit(p),pole))>=.1,"ambiguous elbow direction")
        else:
            check(.00299<=np.linalg.norm(p)<=.03001 and np.linalg.norm(p-prev)<=.00601,"offset or speed")
        check(.199999<=g<=1.000001 and abs(g-gain)<=.1001,"gain or gain rate")
        prev,gain = p,g


def compile_clip(path):
    obj = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return compile_keys(obj)


def compile_keys(obj):
    check(isinstance(obj,dict) and obj.get("space") in ("body","world","shoulder") and
          isinstance(obj.get("keys"),list),"expected body or world keyframes")
    large = obj["space"]=="shoulder"
    body = obj["space"]!="world"
    keys = []
    fields = [f"AMK{2 if large else 1} {int(body)} {len(obj['keys'])}"]
    for k in obj["keys"]:
        check(isinstance(k,dict) and type(k.get("frame")) is int and isinstance(k.get("offset"),list)
              and len(k["offset"])==3,"keyframe format")
        values = [*k["offset"],k.get("gain",1.)]
        check(all(type(n) in (float,int) and -1<=n<=1 for n in values),"invalid key")
        pos = [round(x*1000000) for x in values[:3]]
        gain = round(values[3]*1000)
        keys.append((k["frame"],np.array(pos)*.000001,gain/1000))
        fields.append(" ".join(str(x) for x in (k["frame"],*pos,gain)))
    validate(keys,large)
    return body,("\n".join(fields)+"\n").encode("ascii")


def ease(v):
    u = min(1.,max(0.,v))
    return u*u*(3-2*u)


def shoulder_valid(p):
    return (.37999<=np.linalg.norm(p)<=.95501 and .21999<=p[0]<=.92001
            and -.55001<=p[1]<=.75001 and .09999<=p[2]<=.75001
            and np.linalg.norm(np.cross(unit(p),[.9,-.58,.08]))>=.1)


def stream_goals(c,first,large=False):
    """Recover the body-space goals from sampled links and current bone lengths."""
    got = {}
    last = None
    for r in c.rows["pose-input"]:
        check(len(r)==10,"pose input fields")
        f,g,now,seq,stamp = map(int,r[2:7])
        score = float(r[7])
        a,b = (np.array(tr.floats(x,3)) for x in r[8:])
        check(g==c.ik_apply[first][0] and stamp<=now and 0<=score<=1 and
              (seq>0 or (stamp==0 and score==0)),"pose input identity")
        if last:
            check(f==last[0]+1 and now>=last[1] and seq>=last[2] and stamp>=last[3],"pose input order")
            if seq==last[2]:
                check(r[6:]==last[4],"changed sample at same sequence")
            else:
                check(now-stamp<=125,"stale sample accepted")
        last=f,now,seq,stamp,r[6:]
        goal=None
        if score>=.6:
            check(abs(a@a-1)<.002 and abs(b@b-1)<.002,"invalid pose direction")
            if now-stamp<=125 and 0<=f-first<72:
                e,h=arm_points(tr.only(c.frames[f],tr.B))
                u,l=np.linalg.norm(e),np.linalg.norm(h-e)
                goal=(a*u+b*l)*((1. if large else .018)/(u+l))
                if not (shoulder_valid(goal) if large else np.linalg.norm(goal)>=.003): goal=None
        got[f]=(seq,now-stamp,goal)
    check(set(got)==set(range(c.start,c.end)),"incomplete pose input")
    return got


def steering(c,ops,keys,axes,body,feed=None,large=False):
    """Integrate the sampled keys independently, including frames after withdrawal."""
    first = ops[0]["frame"]
    controls = {int(r[2]):r for r in c.rows["ik-control"]}
    check(len(controls)==len(c.rows["ik-control"])==120 and
          set(controls)==set(range(c.start,c.end)),"control frames")
    motion = {}
    released = None
    filtered = None
    offset,gain,manual = np.zeros(3),1.,False
    for f in range(c.start,c.end):
        command = controls[f]
        t = f-first
        check(len(command)==12 and int(command[3])==c.ik_apply[first][0],"control generation")
        dt,axis,dg = float(command[4]),np.array(tr.floats(command[5],3)),float(command[6])
        check(math.isfinite(dt) and dt>=0 and command[7] in ("0","1") and
              all(a in (-1,0,1) for a in (*axis,dg)),"invalid control sample")
        dt = min(.05,dt)
        if 0<=t<72:
            cancel = int(command[7])!=0
            if feed and not cancel and released is None:
                goal = feed[f][2]
                if goal is None:
                    cancel=True
                else:
                    if filtered is None:
                        proposed=goal
                    else:
                        d=(goal-filtered)*(1.-math.exp(-dt/.045))
                        cap=min(.045,2.2*dt) if large else min(.002,.09*dt)
                        proposed=filtered+d*min(1.,cap/max(1.e-12,float(np.linalg.norm(d))))
                    cancel=not (shoulder_valid(proposed) if large else np.linalg.norm(proposed)>=.0025)
                    if not cancel:
                        filtered=proposed
                        offset=axes[f]@filtered
            if feed and large:
                check(filtered is not None,"missing initial shoulder target")
                e,h=arm_points(tr.only(c.frames[f],tr.B))
                offset=(axes[f]@filtered)*(np.linalg.norm(e)+np.linalg.norm(h-e))
            if cancel and released is None: released=0.
            if released is not None:
                released += dt
            elif keys:
                offset,gain = sample(keys,t)
                if body:
                    check(f in axes,"missing body basis")
                    offset = axes[f]@offset
                    if large:
                        e,h=arm_points(tr.only(c.frames[f],tr.B))
                        offset*=np.linalg.norm(e)+np.linalg.norm(h-e)
            elif not feed:
                manual |= bool(axis.any())
                if manual:
                    offset += axis*(.055*dt/max(1.,np.linalg.norm(axis)))
                    offset /= max(1.,np.linalg.norm(offset)/.014)
                else:
                    curve = (0.,.01,-.01,.01,0.)
                    k = t//18
                    offset[0] = curve[k]+(curve[k+1]-curve[k])*ease((t%18)/18)
                gain = min(1.,max(0.,gain+dg*dt*1.25))
            release = 1-ease(released/.18) if released is not None else 1.
            weight = ease((t+1)/18)*ease((72-t)/22)*gain*release
            if weight>.000101 or f in c.ik_apply:
                check(weight>.000099 or c.version not in ("0.0.14","0.0.15","0.0.16","0.0.17"),"unexpected write at zero gain")
                motion[f] = offset.copy(),weight
        check(int(command[10])==manual and int(command[11])==(released is not None) and
              math.dist(offset,tr.floats(command[8],3))<.000001 and abs(gain-float(command[9]))<.000002,
              "keyframe playback mismatch" if keys else "steering playback mismatch")
    check(set(motion)==set(c.ik_apply),"incomplete steering trajectory")
    return motion,manual,released is not None


def reach_offset(parent,elbow,lower,pulse,steer):
    """Recover the tangent and bend target using only original local transforms."""
    hand = parent@(elbow+lower)
    axis = unit(hand)
    aim = np.array([.25,1.,.35])
    tangent = aim-axis*(axis@aim)
    if np.linalg.norm(tangent)<=1.e-7:
        tangent = np.cross(axis,[0,1,0] if abs(axis[1])<.8 else [1,0,0])
    length = np.linalg.norm(elbow),np.linalg.norm(lower)
    bend = math.atan2(np.linalg.norm(np.cross(elbow,lower)),elbow@lower)+(.006 if pulse else .04)
    radius = math.sqrt(max(0.,sum(x*x for x in length)+2*math.prod(length)*math.cos(bend)))
    goal = np.linalg.solve(parent,hand+unit(tangent)*(.004 if pulse else .026))
    offset = parent@(unit(goal)*radius)-hand+steer
    return offset/max(1.,np.linalg.norm(offset)/.033)


def arm_points(p):
    """Offsets from the upper-arm pivot in game world axes, without world-origin rounding."""
    u,l,h = (p.pose[n] for n in tr.ARM[1:])
    parent = np.array(p.parent_basis).reshape(3,3,order="F")
    upper = parent@tr.rotmatrix(u[1])@np.diag(u[3])
    elbow = upper@l[0]
    return np.array([elbow,elbow+upper@tr.rotmatrix(l[1])@np.diag(l[3])@h[0]])


def palette_track(c,verified):
    """Measure the overlay per mesh, subtracting each frame's independent BipedIK pose."""
    previous = {}
    track = []
    for k in sorted(c.skins,key=lambda item:item.frame):
        f = k.frame
        if f not in verified: continue
        pts = c.frames[f]
        bp = tr.only(pts,tr.B)
        check(bp and bp.gen==k.gen and bp.valid and bp.parent_basis and k.mask==15,
              f"incomplete palette at {f}")
        active = f in c.ik_apply
        target = tr.only(pts,"IK.Applied") if active else bp
        restored = tr.only(pts,"IK.Restored") if active else bp
        check(target and restored and target.valid and restored.valid,f"missing arm sample at {f}")
        base = arm_points(bp)
        parent = np.array(bp.parent_basis).reshape(3,3,order="F")
        # The common renderer transform and bind pose cancel. Use the shoulder
        # basis so that even the changed upper-arm rotation is measured here.
        try:
            m = tr.skin_worlds(c,k)
            diff = np.stack([m[i][:3,3]-m[1][:3,3] for i in (2,3)],axis=1)
            rendered = (parent@np.linalg.solve(m[0][:3,:3],diff)).T
        except (KeyError,np.linalg.LinAlgError) as exc:
            raise ValueError(f"missing or singular palette at {f}") from exc
        error = np.linalg.norm(rendered-arm_points(target),axis=1)
        undo = np.linalg.norm(arm_points(restored)-base,axis=1)
        check(np.all(error<=tr.LOCAL_EPS) and np.all(undo<=tr.LOCAL_EPS),
              f"palette trajectory or restoration mismatch at {f}, mesh {k.mesh}")
        residual = rendered-base
        last,prior = previous.get((k.gen,k.mesh),(None,None))
        step = np.linalg.norm(residual-prior,axis=1) if last==f-1 else (None,None)
        previous[k.gen,k.mesh] = (f,residual)
        track.append(dict(frame=f,mesh=k.mesh,active=int(active),weight=c.ik_apply[f][6] if active else 0.,
                          elbow=float(np.linalg.norm(residual[0])),wrist=float(np.linalg.norm(residual[1])),
                          elbow_step=step[0],wrist_step=step[1],max_error=max(error),
                          undo_error=max(undo) if active else None))
    check({r["frame"] for r in track}==verified and track,"missing trajectory frames")
    return track


def measure(c,verified):
    track = palette_track(c,verified)
    def peak(key):
        return max((float(r[key]) for r in track if r[key] is not None),default=None)
    return dict(mesh_samples=len(track),mesh_error=peak("max_error"),mesh_peak=peak("wrist"),
                elbow_step=peak("elbow_step"),wrist_step=peak("wrist_step"),undo_error=peak("undo_error"))


def verify(c,ops,mode=3):
    headers = c.rows["motion"]
    body,keys = False,[]
    large = False
    if headers or c.rows["motion-key"]:
        check(mode==3 and c.version in ("0.0.13","0.0.14","0.0.15","0.0.16","0.0.17") and len(headers)==1 and
              len(headers[0])==5 and headers[0][2] in ("AMK1","AMK2") and
              headers[0][3] in ("0","1") and ops,"motion header")
        body = headers[0][3]=="1"
        large = headers[0][2]=="AMK2"
        check(not large or body and c.version in ("0.0.16","0.0.17"),"invalid anatomical target")
        keys = [(int(r[2]),np.array(tr.floats(r[3],3)),float(r[4])) for r in c.rows["motion-key"]]
        check(len(keys)==int(headers[0][4]),"motion key count")
        validate(keys,large)
    feed=None
    if c.rows["pose-source"] or c.rows["pose-input"]:
        large=c.rows["pose-source"]==[["pose-source",c.cid,"AMR2"]]
        check(mode==3 and (large and c.version=="0.0.17" or c.version in ("0.0.15","0.0.16","0.0.17")
              and c.rows["pose-source"]==[["pose-source",c.cid,"AMR1"]])
              and not keys and ops,"pose input header")
        feed=stream_goals(c,ops[0]["frame"],large)
        body=True
    if not ops: return {}
    axes = calibration(c) if body else {}
    samples={}
    if feed:
        live=[feed[r["frame"]] for r in ops if feed[r["frame"]][2] is not None]
        check(live,"no fresh arm samples")
        samples=dict(stream="AMR2" if large else "AMR1",fresh_sequences=len({v[0] for v in live}),
                     max_age_ms=max(v[1] for v in live))
    if mode==3:
        commands,manual,withdrawn = steering(c,ops,keys,axes,body,feed,large)
        if large:
            import LargeCheck
            for row in ops:
                check(abs(row["ik_weight"]-commands[row["frame"]][1])<.000002,"motion envelope mismatch")
            return dict(manual=manual,withdrawn=withdrawn,clip_space="shoulder",keys=len(keys),
                      **samples,**LargeCheck.verify(c,ops,commands,axes))
    else:
        commands,manual,withdrawn = {},False,False
    cosines,errors = [],[]
    for row in ops:
        f = row["frame"]
        offset,weight = commands.get(f,(np.zeros(3),row["ik_weight"]))
        check(abs(weight-row["ik_weight"])<.000002,"motion envelope mismatch")
        bp = tr.only(c.frames[f],tr.B)
        u,l,h = [bp.pose[r] for r in tr.ARM[1:]]
        # Use FK to avoid subtracting two large world coordinates.
        parent = np.array(bp.parent_basis).reshape(3,3,order="F")
        a = tr.rotmatrix(u[1])@np.diag(u[3])
        b = tr.rotmatrix(l[1])@np.diag(l[3])
        elbow,lower = a@l[0],a@b@h[0]
        hand = elbow+lower
        if not keys and not feed:
            offset = reach_offset(parent,elbow,lower,mode==1,offset)
        target = hand+np.linalg.solve(parent,offset)
        length = np.linalg.norm(elbow),np.linalg.norm(lower)
        reachable = unit(target)*np.clip(np.linalg.norm(target),abs(length[0]-length[1]),sum(length))
        direction = parent@(reachable-hand)
        move = np.array(c.ik_apply[f][9])-parent@hand
        if weight>.3 and np.linalg.norm(direction)>.0005:
            cosines.append(float(unit(move)@unit(direction)))
            errors.append(float(np.linalg.norm(move-direction*weight)))
    check((cosines or withdrawn) and min(cosines,default=1.)>.75,"wrist fails to follow reachable target")
    summary = dict(tracking_frames=len(cosines),min_cosine=min(cosines,default=None),
                   max_weighted_error=max(errors,default=None))
    if mode==3: summary.update(manual=manual,withdrawn=withdrawn)
    if keys: summary.update(clip_space="body" if body else "world",keys=len(keys))
    summary.update(samples)
    return summary


def preview(c,compiled,start=None,*,refit=False,runtime=None,raw_steps=False):
    """Solve from recorded original poses without issuing a game request."""
    body,data=compiled
    check(not data.startswith(b"AMK2 ") or not runtime or runtime in ("0.0.16","0.0.17"),"shoulder actions require 0.0.16")
    check(not (refit and runtime),"offline refit cannot be used for a live request")
    check(not (raw_steps and runtime=="0.0.14"),"legacy preview lacks elbow samples")
    axes=calibration(c,refit=refit) if body else {}
    first=c.start+16 if start is None else start
    poses={f:tr.only(c.frames.get(f,[]),tr.B) for f in range(first,first+72)}
    return _preview_poses(poses,axes,compiled,first,runtime,raw_steps)


def _preview_poses(poses,axes,compiled,first,runtime=None,raw_steps=False):
    """Numeric solver shared by verified captures and offline rig experiments."""
    body,data=compiled
    large=data.startswith(b"AMK2 ")
    lines=["3 1 "+" ".join(data.decode("ascii").split())]
    for f in range(first,first+72):
        p=poses.get(f)
        check(p and p.frame==f and p.valid and p.basis and p.parent_basis,f"missing original pose at frame {f}")
        check(not body or f in axes,f"no torso axes in this log at frame {f}")
        values=[f,p.gen,*p.parent_basis,*axes.get(f,np.eye(3)).flatten(order="F")]
        for i,r in enumerate(tr.ARM):
            pos,q,w,scale=p.pose[r]
            check(scale,"recording lacks local scale")
            values.extend([p.basis[0][i],p.basis[1][i],*pos,*q,*w,*scale])
        lines.append(" ".join(map(str,values)))
    exe=Path(__file__).resolve().parent/"bin"/"ArmPreview.exe"
    if runtime=="0.0.14":
        exe=exe.parent/"previous"/"ArmPreview-0.0.14-r2.exe"
    check(exe.is_file(),"build the numeric preview with tests\\arm.bat")
    args=[str(exe)] if runtime=="0.0.14" else [str(exe),"--steps"]
    run=subprocess.run(args,input="\n".join(lines)+"\n",text=True,capture_output=True,timeout=10,
                       creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    check(run.returncode==0,f"preview stopped at offset {len(run.stdout.splitlines())} (code {run.returncode})")
    raw=np.array([tr.floats(line.replace(" ",","),13 if len(args)==1 else 18) for line in run.stdout.splitlines()])
    rows=raw[:,:13]
    check(len(rows)==72 and np.array_equal(rows[:,0],np.arange(first,first+72)),"incomplete preview")
    moves=np.linalg.norm(rows[:,10:],axis=1)
    lengths=np.linalg.norm(rows[:,7:10],axis=1)
    measured=(rows[:,1]>(.95*max(rows[:,1]) if large else .3))&(lengths>.0005)&(moves>.00001)
    check(measured.any(),"motion is too small to evaluate")
    cosine=np.sum(rows[:,7:10]*rows[:,10:],axis=1)[measured]/(moves[measured]*lengths[measured])
    summary=dict(first=first,clamped=int(np.sum(rows[:,3])),max_angle=float(max(rows[:,2])),
                 peak=float(max(moves)),min_cosine=float(min(cosine)))
    if raw.shape[1]>13:
        def max_step(v):
            return float(max(np.linalg.norm(np.diff(np.pad(v,((1,1),(0,0))),axis=0),axis=1)))
        summary.update(elbow_step=max_step(raw[:,13:16]),wrist_step=max_step(rows[:,10:]),
                       min_turn=float(np.max(raw[:,16:],axis=1).min()))
        check(summary["min_turn"]**2>=1.e-11,"indistinct clip rotation")
    if large:
        import LargeCheck
        check(not summary["clamped"] and summary["max_angle"]<=170.01 and .0005<summary["peak"]<1.2 and
              np.all(rows[:,2]<=170*rows[:,1]+.002),"shoulder preview amplitude")
        # A partially raised wrist moves on two joint arcs. Compare with the
        # independent spherical solve at this weight, not the straight chord.
        expected=[]
        for r in rows:
            f=int(r[0])
            bp=poses[f]
            origin,_,_,elbow,wrist,_=LargeCheck.solve(bp,r[4:7],axes[f],r[1])
            expected.append(wrist-origin)
            check(np.linalg.norm(elbow-arm_points(bp)[0]-raw[f-first,13:16])<.00003,
                  f"elbow preview mismatch at {f}")
        expected=np.array(expected)
        errors=np.linalg.norm(expected-rows[:,10:13],axis=1)
        check(max(errors)<.00003,"weighted wrist preview mismatch")
        valid=(moves>.0005)&(np.linalg.norm(expected,axis=1)>.0005)
        check(valid.any(),"no measurable shoulder motion")
        summary["min_cosine"]=float(min(unit(a)@unit(b) for a,b in zip(expected[valid],rows[valid,10:13])))
        summary["max_weighted_error"]=float(max(errors))
        full=rows[:,1]>=.999999
        check(np.all(np.linalg.norm(rows[full,7:10]-rows[full,10:13],axis=1)<.00003),
              "full reach target mismatch")
    else:
        check(summary["max_angle"]<6.1 and .0005<summary["peak"]<.0361,"preview amplitude")
    return summary,raw if raw_steps else rows


if __name__=="__main__":
    import argparse
    import glob
    parser=argparse.ArgumentParser(description="Preview JSON keyframes against captured BipedIK returns, entirely offline.")
    parser.add_argument("clip",type=Path)
    parser.add_argument("logs",nargs="+")
    parser.add_argument("--tsv",type=Path)
    parser.add_argument("--refit",action="store_true",help="offline knee/foot recalibration of a body clip")
    opt=parser.parse_args()
    compiled=compile_clip(opt.clip)
    logs,_=tr.read_logs(sorted(Path(p) for part in opt.logs for p in glob.glob(part)))
    if not logs: parser.error("no recordings")
    if opt.tsv and len(logs)!=1: parser.error("select one recording for TSV export")
    for c in logs:
        try:
            summary,rows=preview(c,compiled,refit=opt.refit)
            print(c.name,summary)
            if opt.tsv:
                np.savetxt(opt.tsv,rows,delimiter="\t",fmt="%.9g",comments="",
                    header="frame\tweight\tangle\tclamped\tdx\tdy\tdz\treach_x\treach_y\treach_z\tactual_x\tactual_y\tactual_z")
        except ValueError as exc:
            print(c.name,exc)

