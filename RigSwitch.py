"""Read-only switch diagnostics. A mixed capture never authorizes a new action."""
import argparse
from collections import Counter
import glob
from pathlib import Path
import re

import RigMap
import TraceReport as tr


def activation(c):
    match=re.fullmatch(r"F8-\d+-\d+-(\d+)-\d+\.log",c.path.name)
    return (match[1] if match else c.path.resolve(),c.epoch,c.version)


def label(actor):
    name=actor[8].rsplit("_",1)[0] if actor[8] else "unknown"
    return f"{name}({actor[4]})/g{actor[2]}"


def chain(c,actor):
    tree,roles,digits=RigMap.extract(c,actor)
    mapped=[r for r in c.rows["map"] if r[2]==actor[2]]
    if len(mapped)!=4 or {r[3] for r in mapped if r[4]=="humanoid"}!=set(tr.ARM):
        raise ValueError("missing four Humanoid mappings")
    slots=tree.resolve(roles)
    arm=tuple(slots[name] for name in tr.ARM)
    if any(tree.parents[b]!=a for a,b in zip(arm,arm[1:])):
        raise ValueError("broken parent chain")
    ids={k:tree.instances[i] for k,i in tree.resolve({**roles,**digits}).items()}
    return tree,arm,ids


def branches(tree,added):
    # Count by instance, not path prefix. Two attachments can have the same name.
    owner={}
    for i,instance in enumerate(tree.instances):
        if instance in added: owner[i]=owner.get(tree.parents[i],i)
    return [(tree.path(i) or tree.names[i],count) for i,count in Counter(owner.values()).items()]


def compare(old,new,prior,current):
    a,b=set(old.instances),set(new.instances)
    same=old.edges()&new.edges()
    added,removed=branches(new,b-a),branches(old,a-b)
    changed=len(a&b)-len(same)
    kept=sum(v==current.get(k) for k,v in prior.items())
    before={i:(name,p) for i,name,p in old.edges()}
    moved=[(i,name,before[i][1],p) for i,name,p in new.edges()-same
           if i in before and before[i][0]==name and before[i][1]!=p]
    weapons=bool(added or removed) and all(path.split("/")[-1].startswith(("wpn_","weapon_"))
                                            for path,_ in added+removed)
    if kept!=len(prior) or len(current)!=len(prior): kind="joint-replacement"
    elif (moved and len(moved)==changed and not added and not removed and
          all(name.startswith(("weapon_","wpn_")) for _,name,_,_ in moved)): kind="weapon-reparent"
    elif not changed and weapons: kind="weapon-attachments"
    elif changed or added or removed: kind="tree-change"
    else: kind="same-tree"
    return dict(kind=kind,kept=len(same),added=len(b-a),removed=len(a-b),changed=changed,
                joints_kept=kept,joints=len(prior),new_branches=added,old_branches=removed,
                reparented=sorted(moved))


def trial_summary(c):
    """A failed render proof and a failed joint restoration are different events."""
    if len(c.rows["trial-end"])!=1: return {}
    end=c.rows["trial-end"][0]
    errors=[(f,v[-1]) for f,v in sorted(c.trial_frames.items()) if v[-1]!="ok"]
    restored=[]
    late=[]
    for f,apply in c.ik_apply.items():
        undo=c.ik_undo.get(f)
        if not undo or undo[:2]!=apply[:2] or apply[5] or undo[4:6]!=(0,0): continue
        bp,reset,finish=[tr.only(c.frames[f],k) for k in (tr.B,"IK.Restored","Loop.FrameComplete.after")]
        masks=c.trial_frames.get(f,())
        if (bp and reset and finish and apply[0]==bp.gen and apply[3]<undo[2]<=undo[3]<=reset.tick<finish.tick
                and masks[2:5]==(apply[4],)*3 and all((d:=tr.delta(bp,p)) and d.same for p in (reset,finish))):
            restored.append(f)
        for k in c.skins:
            if k.frame==f and k.gen==apply[0] and k.packed>undo[3]:
                late.append((f,k.mesh,k.caller,round((k.packed-undo[3])*1.e6/c.freq,3)))
    return dict(stop=end[-1],frame_errors=errors,applied=len(c.ik_apply),undo_count=len(c.ik_undo),
                readback=len(restored),verified_overlays=int(end[4]),last_apply=max(c.ik_apply,default=None),
                late_pack_us=late)


def inspect(old,prior,c,actor):
    g=int(actor[2])
    before=[p for p in old.points.values() if p.gen==int(prior[2])]
    after=[p for p in c.points.values() if p.gen==g]
    a,b=before[-1] if before else None,after[0] if after else None
    within=old is c
    paired=bool(within and a and b and a.name=="SetMainCharacter.before" and
                b.name=="SetMainCharacter.after" and a.tid==b.tid and a.seq+1==b.seq and a.tick<b.tick)
    out=dict(source=c.path.name,capture=c.cid,scope="within" if within else "between",
             reason=actor[3],previous=label(prior),current=label(actor),paired=paired,
             before=a.frame if a else None,after=b.frame if b else None,baseline=False,
             prior_capture=old.cid,same_uid=prior[4]==actor[4],same_actor=prior[4:8]==actor[4:8],
             trial=trial_summary(c))
    issues=[]
    if not a or not b or g<=int(prior[2]): issues.append("generation or boundary")
    native={tuple(map(int,r[6].split(","))) for r in c.rows["rig-indices"]
            if r[3]==actor[2] and r[4:6]==["1","0"]}
    out.update(native=next(iter(native)) if len(native)==1 else (),resolved=False)
    try:
        tree,arm,ids=chain(c,actor)
        out.update(nodes=len(tree.names),arm=arm,arm_ids=tuple(ids[k] for k in tr.ARM))
        if c.modern and len(native)!=1: raise ValueError("missing or changed native indices")
        previous,_,earlier=chain(old,prior)
        last=tuple(earlier[k] for k in tr.ARM)
        out.update(prior_arm_ids=last,prior_nodes=len(previous.names),same_arm=last==out["arm_ids"])
        if out["same_uid"]: out.update(compare(previous,tree,earlier,ids))
        elif set(out["arm_ids"])&set(last):
            raise ValueError("old arm instance reused")
        out["resolved"]=True
    except (ValueError,KeyError,IndexError) as error:
        issues.append(str(error))

    stage=tr.B if c.modern else "SMC.CompleteJob.after"
    valid=[]
    for p in after:
        if p.name!=stage or not p.valid or c.bad_frames.get(p.frame): continue
        if c.modern and (not p.basis or p.basis[0]!=out["native"] or p.basis[1][1:]!=p.basis[0][:-1]):
            if not any(s.startswith("native chain ") for s in issues): issues.append(f"native chain {p.frame}")
            continue
        if any(x.gen!=g for x in c.frames[p.frame]): continue
        if tr.only(c.frames[p.frame],stage) is p: valid.append(p.frame)
    out.update(stage=stage,first_pose=next((p.frame for p in after if p.valid),None),
               stable=len(valid),first_stable=valid[0] if valid else None,
               verified=sum(c.trial_frames[f][0]==g and c.trial_frames[f][-1]=="ok"
                            for f in valid if f in c.trial_frames))
    if not valid: issues.append("no stable pose")

    # An older debug trace has no IK instrumentation. A new capture can
    # legitimately contain a new trial, so never infer writes across a gap.
    complete=(len(c.rows["trial-end"])==1 and c.healthy and not c.bad_frames and c.end==c.start+120 and
              set(c.trial_frames)==set(range(c.start,c.end)))
    touched=(c.ik_apply or c.ik_undo or any(p.name in ("IK.Applied","IK.Restored") for p in c.points.values())
             or any(v[3] or v[4] for v in c.trial_frames.values())
             or any(r[4:7]!=["0","0","0"] for r in c.rows["trial-end"]))
    out.update(writes="unobserved",whole_ik="present" if touched else "none logged" if complete else "unobserved")
    if (within or len(c.rows["actor"])>1) and b:
        start=a.tick if paired else b.tick
        writes=[f for f,v in c.ik_apply.items() if v[0]>=g or v[2]>=start]
        writes.extend(p.frame for p in c.points.values() if p.name=="IK.Applied" and p.tick>=start)
        writes.extend(f for f,v in c.trial_frames.items() if v[0]>=g and (v[3] or v[4]))
        writes.extend(f for f,v in c.ik_undo.items() if v[0]>=g)
        if writes:
            issues.append(f"IK after switch at {min(writes)}")
            out["writes"]="unexpected"
        elif complete:
            out["writes"]="none logged"
        if any(r[7:9]!=["0","0"] for r in c.rows["trial-end"]):
            issues.append("mixed capture offered receipt")
    out["issues"]=list(dict.fromkeys(issues))
    return out


def switches(captures):
    old=prior=None
    for c in captures:
        if old and (activation(old)!=activation(c) or int(c.cid)<=int(old.cid) or
                    old.end is None or old.end>c.start):
            prior=None
        for actor in RigMap.actors(c):
            if not int(actor[4]): continue
            if prior and (actor[4:8]!=prior[4:8] or actor[2]!=prior[2]):
                yield inspect(old,prior,c,actor)
            old,prior=c,actor


def candidates(paths):
    # Avoid parsing every skin matrix from hundreds of single-actor trials.
    # Keep the immediate predecessor when an actor changed between files.
    keep=set()
    adjacent={}
    previous=None
    for i,path in enumerate(paths):
        if not path.name.startswith("F8-"):
            keep.add(i)
            previous=None
            continue
        rows=re.findall(rb"\[ActionMod Skeleton\] actor\|[^\r\n]+",path.read_bytes())
        actors=[(v[2],*v[4:8]) for v in (row.split(b"|") for row in rows) if len(v)>=9 and v[4]!=b"0"]
        if len(rows)>1:
            keep.add(i)
            if b"|hierarchy-rebuilt|" in rows[1]:
                # The opening gN announcement can be superseded by gN+1
                # before the first frame. Only the preceding file has gN.
                match=re.fullmatch(r"F8-\d+-\d+-(\d+)-(\d+)\.log",path.name)
                if match:
                    pattern=f"F8-*-{match[1]}-{int(match[2])-1}.log"
                    prior=list(path.parent.glob(pattern))
                    if len(prior)==1:
                        if previous and paths[previous[0]]==prior[0]: keep.add(previous[0])
                        else: adjacent[i]=prior[0]
        if actors and previous and actors[0]!=previous[1]: keep.update((i,previous[0]))
        if actors: previous=i,actors[-1]
    return list(dict.fromkeys(p for i in sorted(keep) for p in (adjacent.get(i),paths[i]) if p))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs",nargs="*",help="F8 captures or DebugView exports in chronological order")
    args=parser.parse_args()
    root=Path(__file__).resolve().parent
    paths=([Path(p) for pattern in args.logs for p in sorted(glob.glob(pattern))] if args.logs else
           [root/"dbgview.log",*sorted((root/"captures").glob("F8-*.log"))])
    if not paths: parser.error("no matching traces")
    events=list(switches(tr.segments(candidates(paths))))
    for r in events:
        print(f"{r['source']} #{r['capture']} {r['scope']} {r['reason']} {r['before']} -> {r['after']} "
              f"{r['previous']} -> {r['current']} SetMain={r['paired']}")
        print(f"  resolved={r['resolved']} nodes={r.get('nodes')} tree={r.get('arm')} native={r['native']} "
              f"pose={r['first_pose']} {r['stage']} stable={r['stable']} from={r['first_stable']} "
              f"trial-ok={r['verified']} IK={r['writes']} entire-IK={r['whole_ik']} issues={r['issues']}")
        if "same_arm" in r:
            print(f"  from #{r['prior_capture']} same-uid={r['same_uid']} same-actor={r['same_actor']} "
                  f"arm-ids={r['prior_arm_ids']} -> {r['arm_ids']}")
        if "kind" in r:
            print(f"  {r['kind']} kept={r['kept']} +{r['added']} -{r['removed']} changed={r['changed']} "
                  f"joint-ids={r['joints_kept']}/{r['joints']} added={r['new_branches']} "
                  f"removed={r['old_branches']} reparented={r['reparented']}")
        if r["trial"]: print("  trial",r["trial"])
    inside=sum(r["scope"]=="within" for r in events)
    print(f"{inside} within, {len(events)-inside} between captures. A fresh passive F8 is required after switching.")
