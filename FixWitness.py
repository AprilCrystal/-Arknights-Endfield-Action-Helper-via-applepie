"""Offline evidence for a missing RightLowerArm FixTransforms setter.

python -B FixWitness.py [captures/F8-*.log]
Use only observed setter inputs as references, independently in each generation.
This measures a candidate tolerance. It never grants a trial or relaxes Fix masks.
"""
from collections import Counter,defaultdict
import glob
import math
from pathlib import Path
import sys

import numpy as np
import TraceReport as tr

BEFORE,AFTER="BipedIK.Fix.before","BipedIK.Fix.after"
FINAL="Loop.FrameComplete.after"
LOWER=tr.ARM[2]


def pairs(c,excluded):
    stores=defaultdict(list)
    for w in c.stores: stores[w.frame].append(w)
    refs=defaultdict(set)
    frames={}
    for f,pts in c.frames.items():
        a,b=tr.only(pts,BEFORE),tr.only(pts,AFTER)
        if (not a or not b or not a.valid or not b.valid or c.bad_frames.get(f) or
                (a.gen,a.tid)!=(b.gen,b.tid) or not a.stop<b.tick):
            excluded["unreadable"]+=1
            continue
        events=[w for w in stores[f] if a.stop<=w.start<=w.end<=b.tick]
        masks=sorted(w.mask for w in events)
        if (masks not in ([2,4,8],[2,8]) or any((w.tid,w.gen,w.caller,w.channels,w.world)!=
                (a.tid,a.gen,0xdaa4e,2,0) for w in events)):
            excluded["other stores "+str(masks)]+=1
            continue
        for w in events:
            if w.mask==4: refs[a.gen].add(w.q)
        frames[f]=(a,b,4 in masks)
    for f,(a,b,written) in frames.items():
        if len(refs[a.gen])!=1:
            excluded["ambiguous reference"]+=1
            continue
        ref=next(iter(refs[a.gen]))
        q=a.pose[LOWER][1]
        angle=tr.angle(q,ref)
        dot=float(np.dot(np.float32(q),np.float32(ref)))
        yield f,a,b,written,ref,angle,dot,stores[f]


def omitted(c,f,a,b,ref,stores,tag,angle,dot):
    def point(i,key): return tr.only(c.frames.get(i,()),key)
    def lower(p): return p.pose[LOWER][1] if p and p.valid and p.gen==a.gen else None
    def gap(i):
        q=lower(point(i,BEFORE))
        return f"{tr.angle(q,ref):.7f}" if q else "?"
    end,biped,last=[point(f,s) for s in (tr.END,tr.B,FINAL)]
    prior=point(f-1,FINAL)
    bulk=[w for w in stores if w.source=="Animator.Bulk" and w.mask==15 and w.channels==7]
    overwritten=(len(bulk)==1 and len(stores)==3 and all(lower(p) for p in (end,biped,last))
                 and b.stop<=bulk[0].start<=bulk[0].end<=end.tick<biped.tick<last.tick
                 and tr.angle(lower(b),lower(end))>tr.DEG_EPS
                 and all(tr.angle(lower(end),lower(p))<=tr.DEG_EPS for p in (biped,last)))
    passive=(c.rows["version"][0][-1]=="passive-trs" and not c.ik_apply and not c.ik_undo
             and not any(p.name.startswith("IK.") for p in c.points.values()))
    print(f"{tag} {'passive' if passive else 'trial'} earlier_applies={sum(i<f for i in c.ik_apply)} "
          f"current_apply={int(f in c.ik_apply)} trial={c.trial_frames.get(f,('? ',))[-1]} "
          f"prev/current/next_deg={gap(f-1)}/{angle:.7f}/{gap(f+1)} dot32={dot:.10f} "
          f"prior_equal={lower(prior)==lower(a)} fix_equal={lower(a)==lower(b)} "
          f"neighbors_at_ref={all(lower(point(i,AFTER))==ref for i in (f-1,f+1))} "
          f"bulk_then_new_pose={overwritten}")
    return tag,passive,(a,b,end,biped,last)


def report(paths):
    excluded,defaults=Counter(),Counter()
    rows,missed=[],[]
    count=0
    for c in tr.unique_segments(paths):
        if not c.healthy or c.end!=c.start+120:
            excluded["incomplete captures"]+=1
            continue
        count+=1
        for f,a,b,written,ref,angle,dot,stores in pairs(c,excluded):
            tag=f"{c.path.stem.split('-')[-2]}#{c.cid}/f{f}"
            rows.append((angle,dot,written,tag))
            if written:
                defaults[ref]+=1
                if tr.angle(b.pose[LOWER][1],ref)>tr.DEG_EPS:
                    print(f"{tag} setter readback differs")
            else:
                missed.append(omitted(c,f,a,b,ref,stores,tag,angle,dot))
    print(f"captures={count} pairs={len(rows)} missing={len(missed)} "
          f"never_wrote={sum(m[1] for m in missed)} excluded={dict(excluded)}")
    for ref,n in defaults.items(): print(f"setter reference {ref} n={n}")
    for written in (False,True):
        group=[r for r in rows if r[2]==written]
        if group:
            angle,dot,_,tag=(min if written else max)(group)
            print(f"{'nearest write' if written else 'farthest skip'} {tag} angle={angle:.8f} dot32={dot:.10f}")
    threshold=.999999
    wrong=[tag for _,dot,w,tag in rows if (dot>np.float32(threshold))==w]
    print(f"candidate dot32>{threshold} unit_angle={math.degrees(2*math.acos(threshold)):.7f}deg "
          f"counterexamples={len(wrong)} {wrong[:10]}")
    for name,passive,group in missed:
        if passive: continue
        for control,no_writes,other in missed:
            if not no_writes or group[0].pose[LOWER][1]!=other[0].pose[LOWER][1]: continue
            deltas=[tr.delta(p,q) for p,q in zip(group,other)]
            if all(deltas):
                print(f"match {name} / {control} Fix.in through FrameComplete "
                      f"max_rotation={max(d.deg for d in deltas):.8g}deg "
                      f"max_world={max(d.world for d in deltas):.8g} "
                      f"animation_end_exact={group[2].pose==other[2].pose}")


if __name__=="__main__":
    inputs=sys.argv[1:] or [str(Path(__file__).resolve().parent/"captures"/"F8-*.log")]
    files=sorted({Path(f) for pattern in inputs for f in glob.glob(pattern)})
    if not files: raise SystemExit("No F8 captures")
    report(files)
