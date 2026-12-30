"""Run one explicitly requested ActionMod session, stopping on the first failed proof.

Without arguments this records one passive F8 trace. All polling is local to
this utility. It never requests engine job completion or drives game input.
"""
import argparse
from contextlib import contextmanager
from pathlib import Path
import time

import ArmTest as arm
from input_mcp import server


@contextmanager
def exclusive():
    """One desktop player at a time. Closing the file releases the byte lock."""
    import msvcrt
    with (arm.ROOT/"ArmSession.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as error:
            raise RuntimeError("another ArmSession is running") from error
        yield


def foreground(pid,seconds):
    until=time.monotonic()+seconds
    while True:
        try:
            server.game(pid)
            return
        except RuntimeError:
            if time.monotonic()>=until: raise
            time.sleep(.15)


def request_read():
    path=arm.ROOT/"F8.request"
    arm.require(not path.is_symlink() and
                (not path.exists() or path.is_file() and path.stat().st_size==0),"unexpected F8.request")
    path.touch()


def gesture_clip(recording,large=False):
    """Map one recorded gesture to one built-in JSON action."""
    from GestureTrigger import events
    selected=list(events(recording.read_bytes()))
    arm.require(len(selected)==1,"record exactly one recognized gesture per trial")
    event=selected[0]
    arm.require(event["action"] in ("actions/reach.json","actions/sweep.json"),"unknown gesture")
    action=event["action"]
    if large:
        action={"actions/reach.json":"actions/raise.json","actions/sweep.json":"actions/hello.json"}[action]
    print("Gesture",action,"at sample",event["sequence"],flush=True)
    return Path(__file__).resolve().parent/action


def complete(path):
    with path.open("rb") as fd:
        fd.seek(max(0,path.stat().st_size-128))
        tail=fd.read()
    return b"[ActionMod Skeleton] end|" in tail and tail.endswith(b"\n")


def completed(pid,known,seconds=12):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        files=set(arm.ROOT.glob(f"F8-*-{pid}-*.log"))-known
        arm.require(len(files)<=1,"multiple new captures")
        for p in files:
            if complete(p): return p
        time.sleep(.08)
    raise ValueError("no complete capture appeared")


def retryable_rebuild(c):
    """Only a local, complete, zero-write capture of the same player may be retried."""
    actors=c.rows["actor"]
    end=c.rows["trial-end"][0]
    return (c.rows["trigger"]==[["trigger",c.cid,"local-read-only"]] and
            c.rows["trial-begin"][0][2]=="0" and end[2]=="0" and end[4:7]==["0"]*3 and
            end[-1]=="done" and not c.ik_apply and not c.ik_undo and
            len(actors)==2 and actors[0][3]=="capture-start" and actors[1][3]=="hierarchy-rebuilt"
            and len(actors[0])>=8 and actors[0][4:8]==actors[1][4:8])


def stopped_trial(c):
    """A failed trial stays rejected even when its earlier writes were restored."""
    from RestoreAudit import audit
    end=c.rows["trial-end"]
    reason=end[0][-1] if len(end)==1 and len(end[0])==10 else "incomplete"
    if reason=="done": reason="incomplete"
    recovered=0
    if c.ik_apply:
        checks=audit(c)
        ok={row["frame"] for row in checks if row["restored"]}
        ok.difference_update(row["frame"] for row in checks if not row["restored"])
        recovered=len(ok.intersection(c.ik_apply))
    return f"trial stopped ({reason}), verified restores {recovered}/{len(c.ik_apply)}"


def await_cue(pid):
    """Sample only the requested cue in the foreground, without registering or sending keys."""
    print("Waiting for F6 (60 s). NumPad 0 cancels.",flush=True)
    until=time.monotonic()+60
    target=server.game(pid)
    released=False
    while time.monotonic()<until:
        arm.require(server.active()==target,"game lost focus while waiting")
        arm.require(not server.held(0x60)&0x8000,"playback withdrawn")
        down=bool(server.held(0x75)&0x8000)
        if released and down and not any(server.held(k)&0x8000 for k in (16,17,18,91,92)):
            foreground(pid,0)
            return
        released=not down
        time.sleep(.015)
    raise ValueError("cue timed out")


def execute(stop="passive",clips=(),resume=False,*,once=False,repeat=1,cue=False):
    arm.require(type(repeat) is int and 1<=repeat<=6 and (once or (repeat==1 and not cue)),
                "repeat and cue require --once, 1 to 6 takes")
    activation=arm.activation()
    _,pid,_=activation
    planned={action:arm.motion.compile_clip(action) for action in clips}
    for _,data in planned.values():
        arm.require(not data.startswith(b"AMK2 ") or activation[0] in ("0.0.16","0.0.17"),"large motion requires 0.0.16")
    if once:
        arm.require(len(clips)==1 and not resume,"one action expected")
        stop="steer"
    print("Waiting for Endfield in foreground (20 s)",flush=True)
    foreground(pid,20)
    baseline=arm.session() if resume else None
    checked_passive=False
    if once:
        # An explicit play can use an already verified F8 as the passive
        # step. The plugin still checks the live identity before any write.
        try:
            previous=arm.session()
            proof=arm.inspect(previous)
        except (OSError,ValueError,IndexError,KeyError):
            previous=None
        if previous is not None and proof["mode"]=="steer" and not proof.get("withdrawn"):
            baseline=previous
        elif (previous is not None and previous.version=="0.0.17" and proof["mode"]=="passive"
              and proof["verified"]==120 and previous.rows["trigger"] in
              ([["trigger",previous.cid,"F8"]],[["trigger",previous.cid,"local-read-only"]])):
            baseline=previous
            checked_passive=True
            print("Using verified passive capture",baseline.path.name,flush=True)
        else:
            print("New baseline required. Checking passive, pulse, blend and steering.",flush=True)
    plan=[] if baseline is not None else list(arm.NAMES[:arm.NAMES.index(stop)+1])
    if checked_passive:
        plan=list(arm.NAMES[1:])
    if clips:
        arm.require(resume or stop=="steer","clips require steering")
        plan.extend(list(clips)*repeat)
    arm.require(plan,"no stages selected")
    def request(step):
        arm.require(arm.activation()==activation,"different activation")
        foreground(pid,0)
        known=set(arm.ROOT.glob(f"F8-*-{pid}-*.log"))
        if step=="passive":
            request_read()
        elif isinstance(step,Path):
            arm.submit("play",step,expected=baseline.digest,planned_clip=planned[step],
                       before_request=lambda:foreground(pid,0))
        else:
            arm.submit(step,expected=baseline.digest,before_request=lambda:foreground(pid,0))
        saved=completed(pid,known)
        arm.require(arm.activation()==activation,"activation changed during capture")
        current=arm.session()
        arm.require(current.path==saved,"another capture took priority")
        return current

    for step in plan:
        if once and step=="pulse" and activation[0]=="0.0.17":
            # Reject an unplayable target before asking for a calibration
            # pulse. The actual clip is checked again on the steering take.
            rehearsal,_=arm.motion.preview(baseline,planned[clips[0]],runtime=baseline.version)
            arm.require(rehearsal["min_cosine"]>.75,"target fails passive preview")
            print("Passive action preview passed.",flush=True)
        if cue and isinstance(step,Path):
            await_cue(pid)
            cue=False
        current=request(step)
        try:
            proof=arm.inspect(current)
        except ValueError as exc:
            if str(exc)=="trial stopped or incomplete":
                raise ValueError(stopped_trial(current)) from exc
            if not (once and step=="passive" and str(exc)=="target change or missing actor"
                    and retryable_rebuild(current)):
                raise
            print("Retrying read-only after hierarchy rebuild.",flush=True)
            old=current
            arm.require(arm.session().digest==old.digest,"capture changed before retry")
            current=request(step)
            proof=arm.inspect(current)
            before,after=old.rows["actor"][-1],current.rows["actor"][0]
            arm.require(int(current.cid)==int(old.cid)+1 and before[2]==after[2] and before[4:8]==after[4:8],
                        "target or capture sequence changed")
        if current.rows.get("trigger"):
            expected="local-read-only" if step=="passive" else "local-trial"
            arm.require(current.rows["trigger"]==[["trigger",current.cid,expected]],"another capture took priority")
        mode="steer" if isinstance(step,Path) else step
        arm.require(proof["mode"]==mode,"unexpected trial mode")
        if baseline:
            arm.require(int(current.cid)==int(baseline.cid)+1 and
                        current.rows["actor"][0][4:8]==baseline.rows["actor"][0][4:8],
                        "target or capture sequence changed")
        if isinstance(step,Path):
            body,wire=planned[step]
            points=current.rows["motion-key"]
            observed={"space":proof.get("clip_space"),"keys":[dict(frame=int(k[2]),
                      offset=list(arm.tr.floats(k[3],3)),gain=float(k[4])) for k in points]}
            arm.require(arm.motion.compile_keys(observed)==(body,wire),"clip differs from request")
        print(current.path.name,step,"verified",proof["verified"],"applied and restored",proof["applied"],flush=True)
        baseline=current
        if proof.get("withdrawn"):
            arm.require(not once,"playback withdrawn")
            break
        if repeat>1 and isinstance(step,Path):
            arm.require(proof["applied"]==72,"incomplete take")
    return baseline


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through",choices=arm.NAMES,help="last stage to request, default passive")
    choices=parser.add_mutually_exclusive_group()
    choices.add_argument("--play",nargs="+",type=Path,help="one or more 72-frame JSON actions after steering")
    choices.add_argument("--once",type=Path,help="play one JSON action, reusing verified steering when available")
    parser.add_argument("--repeat",type=int,choices=range(1,7),default=1,help="number of takes of the --once clip")
    parser.add_argument("--cue",action="store_true",help="wait up to 60 seconds after preparation for F6 before the first take")
    choices.add_argument("--gesture",type=Path,help="select one bounded action from an AMR1 recording")
    parser.add_argument("--resume",action="store_true",help="play actions after an already verified steering trial")
    args=parser.parse_args()
    try:
        if args.once and (args.resume or args.through): parser.error("--once selects its own preparation stages")
        clips=([args.once] if args.once else [gesture_clip(args.gesture,arm.activation()[0] in ("0.0.16","0.0.17"))]
               if args.gesture else args.play or ())
        if args.resume and (not clips or args.through): parser.error("--resume requires --play or --gesture without --through")
        with exclusive():
            execute(args.through or ("steer" if clips else "passive"),clips,args.resume,
                    once=args.once is not None,repeat=args.repeat,cue=args.cue)
    except (OSError,ValueError,IndexError,KeyError,RuntimeError) as e:
        parser.error(str(e))
