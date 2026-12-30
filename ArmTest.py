"""Arm only a bounded, in-session test after rechecking the last saved capture."""
import argparse
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import TraceReport as tr
import ArmMotion as motion

ROOT=Path(__file__).resolve().parent/"captures"
NAMES=("passive","pulse","blend","steer")


def require(condition,reason):
    if not condition:
        raise ValueError(reason)


def inspect(c):
    require(c.version in ("0.0.12","0.0.13","0.0.14","0.0.15","0.0.16","0.0.17") and c.healthy and not c.bad_frames,"missing observers, dropped entries or older capture")
    rows=tr.analyze(c)
    require(len(rows)==120 and c.end==c.start+120 and all(not r["order"] for r in rows),"incomplete frame sequence")
    require(len(c.rows["trial-begin"])==len(c.rows["trial-end"])==1 and len(c.trial_frames)==120,"trial records")
    start=c.rows["trial-begin"][0]
    end=c.rows["trial-end"][0]
    require(len(start)==7 and len(end)==10 and end[-1]=="done","trial stopped or incomplete")
    mode,count,frames,applied,restored,offer,serial=map(int,end[2:-1])
    require(mode in range(4) and int(start[2])==mode and start[3:6]==["1"]*3,"unverified initial conditions")
    require(not mode or int(start[6])==0,"runtime not live")
    require(len(c.rows["actor"])==1 and len({r["generation"] for r in rows})==1,"target change or missing actor")
    require({r[3] for r in c.rows["map"] if r[4]=="humanoid"}==set(tr.ARM),"humanoid chain")
    expected=(0,1,72,frames)[mode]
    if mode==3: require(0<frames<=72 and len(c.rows["ik-control"])==120,"steering record")
    ops=[r for r in rows if r["ik_attempt"]]
    large=(c.version in ("0.0.16","0.0.17") and mode==3 and len(c.rows["motion"])==1 and
           c.rows["motion"][0][2:4]==["AMK2","1"])
    large |= c.version=="0.0.17" and mode==3 and c.rows["pose-source"]==[["pose-source",c.cid,"AMR2"]]
    require(expected==frames==applied==restored==len(ops)==len(c.ik_apply)==len(c.ik_undo),
            "apply and restore counts differ")
    require(offer==min(3,mode+1) and serial>0 and count>=96,"no follow-up receipt")
    require(sum(r["trial_frame"]=="ok" for r in rows)==count,"online proof count")
    meshes=set()
    for r in rows:
        f=r["frame"]
        trial=c.trial_frames[f]
        require(trial[0]==r["generation"],f"generation {f}")
        if r["ik_attempt"]:
            require(r["ik_verified"],f"frame {f} failed {r['ik_issue']}")
            require(trial[2:5]==(r["ik_mask"],)*3 and trial[-1]=="ok",f"online mask {f}")
            if large:
                require(r["ik_angle"]<=170*r["ik_weight"]+.002 and r["ik_motion"]<1.201,f"shoulder amplitude {f}")
            else:
                require(r["ik_angle"]<=(1.05 if mode==1 else 6.1) and
                        r["ik_motion"]<=(.0066 if mode==1 else .0366),f"amplitude {f}")
        else:
            require(trial[2:5]==(0,0,0) and not any(p.name.startswith("IK.") for p in c.frames[f]),
                    f"undocumented trial {f}")
            if trial[-1]!="ok" and f<c.start+4: continue  # initial rig discovery
            require(r["earliest_disjoint"]==tr.B and r["restore_after_pack"] and r["skin_pass"],
                    f"passive control {f} failed {r['disjoint_issue']}")
        require(r["trial_frame"]=="ok" and r["solver_mask"]==r["limb_mask"]==r["fix_rot"]==14 and
                r["solver_init"] and r["limb_calls"]==1 and r["solver_wpos"]==r["solver_wrot"]==0 and
                not r["biped_store"] and r["preview_at"]==tr.B and not r["preview_issue"],f"solver or control {f}")
        sampled=[k.mesh for k in c.skins if k.frame==f]
        require(len(sampled)==len(set(sampled)) and sampled,f"duplicate or absent renderer {f}")
        if c.version in ("0.0.13","0.0.14","0.0.15","0.0.16","0.0.17"):
            require(r["pack_same"]==len(sampled) and r["submit_status"] in ("ok","missing"),
                    f"inconsistent palette range {f}")
        meshes.add(tuple(sorted(sampled)))
    require(len(meshes)==1,"renderer set changed")
    if ops:
        first=ops[0]["frame"]
        # In steer mode a zero-gain interval may be followed by more
        # input. motion.verify re-integrates all 120 controls, gaps included.
        require(first>=c.start+16 and c.end-ops[-1]["frame"]>8 and
                (mode==3 or [r["frame"] for r in ops]==list(range(first,first+expected))),"interrupted trial")
        require(len({r["ik_lease_generation"] for r in ops})==1,"write lease changed")
        require(max(r["ik_angle"] for r in ops)>.05 and max(r["ik_motion"] for r in ops)>.0005,
                "indistinguishable from original animation")
        for r in ops:
            i=r["frame"]-first+1
            def ease(t):
                t=min(1,max(0,t))
                return t*t*(3-2*t)
            w=1 if mode==1 else ease(i/18)*ease((73-i)/22)
            require((0<r["ik_weight"]<=w+1e-6 if mode==3 else math.isclose(r["ik_weight"],w,abs_tol=1e-6)),
                    "unexpected blend")
    trajectory=motion.verify(c,ops,mode)
    trajectory.update(motion.measure(c,{r["frame"] for r in rows if r["trial_frame"]=="ok"}))
    return dict(mode=NAMES[mode],next=NAMES[offer],serial=serial,verified=count,applied=len(ops),**trajectory,
                submit_frames=sum(r["submit_status"]=="ok" for r in rows),
                active_submit=sum(r["submit_match"] for r in ops),
                active_late=sum(r["between_updates"] for r in ops),
                active_boundary=sum(r["submit_boundary"] for r in ops),
                meshes=len(next(iter(meshes))),max_angle=max((r["ik_angle"] for r in ops),default=0),
                max_offset=max((r["ik_motion"] for r in ops),default=0))


def activation():
    startup=(ROOT/"startup.log").read_text(encoding="utf-8")
    launches=re.findall(r"(?m)^(0\.\d+\.\d+)\|pid=(\d+)\|epoch=(\d+)\|GameApp.Update=(-?\d+)\|bound=(\d+)$",startup)
    require(launches,"no startup information")
    version,pid,epoch,status,bound=launches[-1]
    require(version in ("0.0.12","0.0.13","0.0.14","0.0.15","0.0.16","0.0.17") and status=="0" and bound=="1","the running build does not support bounded trials")
    return version,int(pid),int(epoch)


def session():
    version,pid,epoch=activation()
    files=list(ROOT.glob(f"F8-*-{pid}-*.log"))
    require(files,"take a passive F8 capture first")
    path=max(files,key=lambda p:p.stat().st_mtime_ns)
    items,_=tr.read_logs([path])
    require(len(items)==1,"incomplete or ambiguous log")
    c=items[0]
    require(c.version==version and int(epoch)==c.epoch and path.name.endswith(f"-{pid}-{c.cid}.log"),"different activation")
    require(c.rows["version"][0][3:5]==["6af5ee80","6aec554e"] and
            c.rows["version"][0][-1] in ("passive-trs","bounded-ik"),"not a live build")
    return c


def submit(command,clip=None,*,publisher=None,expected=None,planned_clip=None,before_request=None):
    c=session()
    require(expected is None or c.digest==expected,"capture changed before this step")
    proof=inspect(c)
    print(c.path.name,{k:v for k,v in proof.items() if k!="serial"})
    if command=="check": return
    extension=b""
    if command=="stream":
        require(c.version in ("0.0.15","0.0.16","0.0.17") and proof["mode"]=="steer" and publisher is not None and not clip and
                (proof.get("clip_space") in ("body","shoulder") or proof.get("stream")=="AMR1"),
                "play and verify a body-space clip before opening the local pose input")
        require(len(motion.calibration(c))>=116,"body calibration incomplete")
        extension=b"AMR1\n"
        if getattr(publisher,"shoulder",False):
            require(c.version=="0.0.17" and proof.get("clip_space")=="shoulder"
                    and proof.get("full_weight_frames",0)>0 and not proof.get("withdrawn"),
                    "AMR2 requires a verified full-weight shoulder action on 0.0.17")
            extension=b"AMR2\n"
        command="steer"
    elif command=="play":
        require(c.version in ("0.0.13","0.0.14","0.0.15","0.0.16","0.0.17") and proof["mode"]=="steer" and clip,"verify a steer capture before playing a clip")
        body,extension=motion.compile_clip(clip)
        require(planned_clip is None or (body,extension)==planned_clip,"clip changed before playback")
        require(not extension.startswith(b"AMK2 ") or c.version in ("0.0.16","0.0.17"),"shoulder action requires 0.0.16")
        if body:
            bases=motion.calibration(c)
            require(all(f in bases for f in range(c.start+4,c.end)),"body calibration incomplete")
        rehearsal,_=motion.preview(c,(body,extension),runtime=c.version)
        require(rehearsal["min_cosine"]>.75,"clip does not follow the requested direction on the observed rig")
        print("Prior animation preview",rehearsal)
        command="steer"
    else:
        require(clip is None,"clip file requires play")
    require(proof["next"]==command,"sequence must be passive F8 -> pulse -> blend -> steer")
    require(session().digest==c.digest,"capture changed during verification")
    request=ROOT/"IK.request"
    require(not request.is_symlink() and (not request.exists() or
            re.fullmatch(rb"[123] [0-9]+\n?(?:AMR[12]\n|AMK[12] [01] [0-9]{1,2}\n(?:[0-9 -]+\n){2,12})?",
                         request.read_bytes())),"unknown file at IK.request")
    body=f"{NAMES.index(command)} {proof['serial']}\n".encode()+extension
    require(len(body)<1023,"oversize request")
    require(not request.exists() or request.read_bytes()!=body,"request already submitted")
    if before_request: before_request()
    if publisher is not None:
        require(extension in (b"AMR1\n",b"AMR2\n"),"unexpected publisher")
        publisher.open(int(c.path.stem.split("-")[-2]),proof["serial"],int(c.cid))
    with tempfile.NamedTemporaryFile(dir=ROOT,prefix="trial-",delete=False) as tmp:
        tmp.write(body)
    os.replace(tmp.name,request)
    print("Requested",clip or (extension.decode().strip() if publisher else command),"once. Verify the resulting log before drawing conclusions.")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=("check","pulse","blend","steer","play"),nargs="?",default="check")
    p.add_argument("clip",nargs="?",type=Path,help="JSON keyframes for play")
    args=p.parse_args()
    try: submit(args.command,args.clip)
    except (ValueError,OSError,IndexError,KeyError) as exc:
        print("No request submitted:",exc,file=sys.stderr)
        sys.exit(2)

