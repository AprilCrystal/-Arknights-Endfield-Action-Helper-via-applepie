"""Offline non-arm Morph witnesses. The default report compares a 4 x 3 error matrix.

Compare three adjacent Apply weights with four possible stream baselines. The
next input is a retrospective control only. Use --targets to compare a changing
binding input with the poses sampled after natural completion. With a missing
stream pose this gives no blend evidence. Neither report dates worker execution.
"""
import argparse
from collections import defaultdict
import csv
from glob import glob
import math
from pathlib import Path

import numpy as np
import TraceReport as tr

ROOT=Path(__file__).resolve().parent
BASES=("input_f","input_prev","output_prev","input_next")
WEIGHTS=("apply_prev2","apply_prev","apply_f")
LABELS=[b+"__"+w+"_deg" for b in BASES for w in WEIGHTS]
EXPECTED=LABELS[1]
FIELDS="""file version frame generation buffer source ordinal avatar list
weight_older weight weight_current estimated_weight weight_error
best alternative alternative_deg rotation_matrix_frobenius pose_deg feedback_deg
stream_to_complete_us stream_to_apply_us scope""".split()+LABELS
TARGET_FIELDS="""file version frame generation buffer source ordinal avatar list
revision mode previous_run current_run weight changed_deg payload_match previous_payload
next_payload two_sided against_previous_deg against_matched_deg against_next_deg
frequency previous_apply_tick publish_tick reader_tick stream_end_tick complete_enter_tick
complete_return_tick pose_tick apply_tick publish_to_reader_us stream_to_complete_enter_us
stream_to_complete_return_us stream_to_pose_us stream_to_apply_us scope""".split()


def unit(q):
    length=np.linalg.norm(q)
    if not .995<length<1.005: raise ValueError("invalid rotation")
    return q/length


def fit(p,q,a):
    """Invert normalized linear interpolation by projecting off the output axis."""
    p,q,a=map(unit,(p,q,a))
    delta=(q if q@p>=0 else -q)-p
    v=delta-a*(a@delta)
    if v@v<1.e-14: return None
    return float(-v@(p-a*(a@p))/(v@v))


def compare(bases,q,after,weights):
    """Measure tiny angles via quaternion chord length to avoid acos cancellation."""
    a=unit(after)
    errors={}
    for name,p in zip(BASES,bases,strict=True):
        d=(q if p@q>=0 else -q)-p
        for label,w in zip(WEIGHTS,weights,strict=True):
            mix=p+w*d
            mix=mix/np.linalg.norm(mix)
            diff=mix-a if mix@a>=0 else mix+a
            key=name+"__"+label+"_deg"
            errors[key]=math.degrees(4*math.asin(.5*np.linalg.norm(diff)))
            if key==EXPECTED:
                residual=np.linalg.norm(tr.rotmatrix(mix)-tr.rotmatrix(a))
    return errors,float(residual)


def observations(c):
    if (not c.healthy or c.bad_frames or c.end!=c.start+120 or len(c.rows["actor"])!=1
            or not c.rows["control-stream"] or len(c.rows["version"])!=1
            or c.rows["version"][0][-1] not in ("passive-trs","bounded-ik")):
        return {},{}
    frames={f:dict(frame=f,order=c.ordered(f)) for f in range(c.start,c.end)}
    tr.flow_metrics(c,list(frames.values()))
    controls=tr.control_metrics(c,list(frames.values()))
    samples=defaultdict(list)
    for v in c.rows["control-stream"]:
        if len(v)!=19: continue
        # Separate reader tick from the stable identity of the sampled slot.
        samples[tuple(map(int,v[2:4]+v[5:10]))].append(v)
    streams=defaultdict(list)
    for reader in c.readers.values():
        if reader.mode=="Animator.MorphStream": streams[reader.frame].append(reader)
    good={}
    for r in controls:
        f=r["frame"]
        slot=tuple(r[k] for k in ("generation","buffer","source","ordinal","avatar","list"))
        raw=samples[(f,*slot)]
        if (frames[f]["control_issue"] or len(streams[f])!=1 or
                len(raw)!=1 or int(raw[0][4])!=r["reader_tick"] or not 0<=r["weight"]<=1):
            continue
        v=streams[f][0]
        if (v.gen!=r["generation"] or v.key!=r["buffer"] or v.start!=r["reader_tick"] or
                v.duplicate or v.selected or v.mapped or
                (f,v.gen,v.run,v.tid,v.start,v.end,v.mode,0) not in c.natives): continue
        good[f,slot]=r,raw[0],v
    return frames,good


def witnesses(c):
    frames,records=observations(c)
    good={k:(r,v) for k,(r,v,_) in records.items()
          if not r["issue"] and r["previous_apply"] and
          max(r["feedback_deg"],r["blend_deg"],r["pose_deg"])<=tr.DEG_EPS}
    output=[]
    for (f,slot),(r,v) in good.items():
        if not r["weight_unique"] or (f-1,slot) not in good or (f+1,slot) not in good: continue
        left,old=good[f-1,slot]
        right,new=good[f+1,slot]
        if old[13:16]!=v[13:16] or new[13:16]!=v[13:16]: continue
        weights=[r[k] for k in ("weight_older","weight","weight_current")]
        if (left["weight"],right["weight"])!=(weights[0],weights[2]): continue
        def rotation(row,i): return np.array(tr.floats(row[i],4))
        q,p,a=[rotation(v,k) for k in (15,16,17)]
        inferred=fit(p,q,a)
        if inferred is None: continue
        distance=abs(inferred-weights[1])
        if distance>=min(abs(inferred-w) for w in weights[::2]): continue
        errors,residual=compare([p,rotation(old,16),rotation(old,17),rotation(new,16)],q,a,weights)
        first,second=sorted(errors,key=errors.get)[:2]
        if first!=EXPECTED or not errors[first]<=tr.DEG_EPS<errors[second]: continue
        reader,=[x for x in c.readers.values() if x.frame==f and x.start==r["reader_tick"]
                 and x.gen==r["generation"] and x.mode=="Animator.MorphStream" and x.key==r["buffer"]]
        apply,=[int(x[5]) for x in c.rows["control-apply"] if int(x[2])==f]
        output.append(dict(file=c.path.name,version=c.version,estimated_weight=inferred,
                       weight_error=distance,best=first,alternative=second,alternative_deg=errors[second],
                       rotation_matrix_frobenius=residual,stream_to_complete_us=frames[f]["stream_to_complete_us"],
                       stream_to_apply_us=(apply-reader.end)*1.e6/c.freq,scope="non-arm, fixed target, weight only",
                       **{k:v for k,v in r.items() if k in FIELDS},**errors))
    return output


def application(c,frames,frame,gen,key):
    """Unique wrapper, inner job chain, control binding and actual publication."""
    row=frames.get(frame,{})
    if row.get("job_chain")!="ok" or not row.get("apply_index"): return None
    entries=[a for a in c.rows["control-apply"] if int(a[2])==frame]
    if len(entries)!=1: return None
    f,g,run,tick,buffer,revision,mode=map(int,entries[0][2:9])
    pub=c.pubs.get((g,run))
    jobs=[j for j in c.schedule if j[:4]==(f,g,run,"Apply")]
    if (not pub or pub.frame!=frame or (g,buffer)!=(gen,key) or len(jobs)!=2 or
            (jobs[0][4],jobs[1][4])!=("enter","return") or
            (jobs[0][7],jobs[0][8],jobs[0][9],jobs[0][10])!=(tick,mode,1,revision) or
            not tick<jobs[1][7]<pub.tick): return None
    return pub,tick,revision,mode


def target_witnesses(c):
    """Compare only the binding target, never the missing Animator rotations."""
    frames,records=observations(c)
    if not any(r["changed_input"]==1 and r["payload_match"] and r["issue"]=="no-stream-pose"
               for r,_,_ in records.values()): return []
    poses=defaultdict(list)
    for p in c.rows["control-pose"]:
        poses[tuple(map(int,p[2:8]+[p[9]]))].append(p)
    apps={}
    for (f,_),(r,_,v) in records.items():
        if not r["payload_match"] or r["issue"]!="no-stream-pose": continue
        for frame in (f-1,f):
            key=frame,v.gen,v.key
            if key not in apps: apps[key]=application(c,frames,*key)
    matched={}
    for (f,slot),(r,raw,v) in records.items():
        if not r["payload_match"] or r["issue"]!="no-stream-pose": continue
        previous=apps[f-1,v.gen,v.key]
        current=apps[f,v.gen,v.key]
        if not previous or not current or previous[2:]!=current[2:]: continue
        pub,prior_tick,revision,mode=previous
        now,tick=current[:2]
        if pub.run!=v.run or now.run==v.run or pub.tid!=now.tid: continue
        done=[d for d in pub.completions if d[2]=="SMC.CompleteJob" and d[1]]
        samples=poses[f,v.gen,v.run,v.key,v.start,pub.tick,r["ordinal"]]
        if len(done)!=1 or len(samples)!=1: continue
        returned,_,_,tid,entered=done[0]
        pose=samples[0]
        sample=int(pose[8])
        if not (tid==pub.tid and prior_tick<pub.tick<v.start<=v.end<entered<=returned<=sample<tick):
            continue
        rotation=unit(np.array(tr.from_maya(tr.floats(pose[12],3))))
        meta=dict(previous_run=pub.run,current_run=now.run,revision=revision,mode=mode,
                  previous_apply_tick=prior_tick,publish_tick=pub.tick,stream_end_tick=v.end,
                  complete_enter_tick=entered,complete_return_tick=returned,pose_tick=sample,apply_tick=tick)
        matched[f,slot]=rotation,meta
    rows=[]
    for (f,slot),(rotation,meta) in matched.items():
        r,raw,v=records[f,slot]
        if not r["changed_input"] or (f-1,slot) not in records: continue
        old,prior,_=records[f-1,slot]
        if old["issue"] not in ("no-stream-pose","missing-chain"): continue
        q=unit(np.array(tr.floats(raw[15],4)))
        changed=tr.angle(q,tr.floats(prior[15],4))
        if changed<=tr.DEG_EPS: continue
        def error(target):
            d=q-target if q@target>=0 else q+target
            return math.degrees(4*math.asin(.5*np.linalg.norm(d)))
        def neighbor(step):
            other=matched.get((f+step,slot))
            if not other: return None
            a,b=(other[1],meta) if step<0 else (meta,other[1])
            if (a["current_run"],a["apply_tick"])!=(b["previous_run"],b["previous_apply_tick"]):
                return None
            return error(other[0])
        left,center,right=neighbor(-1),error(rotation),neighbor(1)
        if center>tr.DEG_EPS: continue
        both=left is not None and right is not None and min(left,right)>tr.DEG_EPS
        gaps={"stream_to_"+name+"_us":(meta[name+"_tick"]-v.end)*1.e6/c.freq
              for name in ("complete_enter","complete_return","pose","apply")}
        rows.append(dict(file=c.path.name,version=c.version,frequency=c.freq,changed_deg=changed,
                         previous_payload=int(left is not None),next_payload=int(right is not None),
                         two_sided=int(both),against_previous_deg=left,against_matched_deg=center,
                         against_next_deg=right,publish_to_reader_us=(v.start-meta["publish_tick"])*1.e6/c.freq,
                         scope="non-arm binding target only, stream pose absent",
                         **{k:value for k,value in r.items() if k in TARGET_FIELDS},**meta,**gaps))
    return rows


def report(paths,out,*,targets=False):
    results=[]
    seen=set()
    for path in paths:
        try:
            clips,duplicates=tr.read_logs([path])
            if len(clips)!=1 or duplicates or clips[0].digest in seen: continue
            c=clips[0]
            seen.add(c.digest)
            rows=target_witnesses(c) if targets else witnesses(c)
            results.extend(rows)
            if c.rows["control-stream"]: print(path.name,len(c.rows["control-stream"]),"samples,",len(rows),"matches")
        except (OSError,ValueError,IndexError,KeyError,TypeError,ArithmeticError):
            print(path.name,"incomplete or malformed trace excluded")
    with out.open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=TARGET_FIELDS if targets else FIELDS,delimiter="\t")
        writer.writeheader()
        writer.writerows(results)
    return results


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets",action="store_true",help="export changing targets with no stream pose")
    parser.add_argument("files",nargs="*",default=[str(ROOT/"captures"/"F8-*.log")])
    args=parser.parse_args()
    paths=sorted({Path(p) for arg in args.files for p in glob(arg)})
    if not paths: parser.error("no F8 logs")
    dest=ROOT/"captures"/"MorphWitness.tsv"
    if args.targets:
        dest=dest.with_suffix(".targets.tsv")
        rows=report(paths,dest,targets=True)
        print(dest,len(rows),"changed matches,",sum(r["previous_payload"] for r in rows),"with previous,",
              sum(r["two_sided"] for r in rows),"strict two-sided")
    else:
        print(dest,len(report(paths,dest)),"strict two-sided witnesses")
