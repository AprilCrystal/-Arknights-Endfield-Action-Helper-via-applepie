"""Read-only per-joint restoration audit, including aborted F8 runs.

Run python RestoreAudit.py "captures/F8-*.log". Restoration, next-frame
continuity and CPU skin evidence are independent. No playback authorization.
"""
import argparse
import csv
from glob import glob
import math
from pathlib import Path
import TraceReport as tr

ROOT=Path(__file__).resolve().parent
STAGES=(tr.B,"Loop.UpdateAllRenderers.before","IK.Applied","Loop.FinishFrameRendering.after",
        "IK.Restored","Loop.FrameComplete.before","Loop.FrameComplete.after")
FIELDS="""file version frame generation joint trial_end trial_frame issue restored
stage_order setters undo_status remaining_mask shift_deg undo_error_deg end_error_deg
next_before next_update next_fix next_update_deg next_fix_deg
overlay_verified overlay_issue meshes callers live_bind_meshes after_undo_meshes
first_sample_minus_undo_us last_sample_minus_undo_us skin_base_deg skin_overlay_deg""".split()


def same_rig(base,p):
    return (p and p.valid and p.basis and p.basis==base.basis and
            (p.gen,p.tid,p.run,p.revision)==(base.gen,base.tid,base.run,base.revision))


def local(base,p,role,tolerance):
    x,q,_,s=base.pose[role]
    y,r,_,t=p.pose[role]
    return (s and t and math.dist(x,y)<=tr.LOCAL_EPS and math.dist(s,t)<=tr.LOCAL_EPS and
            tr.angle(q,r)<=tolerance)


def joint(c,f,i,points,a,b,row):
    role=tr.ARM[i]
    row.update(joint=role,restored=0,stage_order=0,setters=0)
    if b: row.update(undo_status=b[5],remaining_mask=b[4])
    if not a or not b: return "missing-operation"
    row["generation"]=a[0]
    if a[:2]!=b[:2] or a[5] or b[5] or b[4] or not a[4]&(1<<i): return "operation"
    base,before,applied,finish,restored,pre,end=points
    if not base or not all(same_rig(base,p) for p in points) or base.gen!=a[0]:
        return "missing-stage-or-rig-change"
    if (any(p.frame!=f or not p.tick<=p.start<=p.stop for p in points) or
            any(p.seq>=q.seq or p.stop>=q.tick for p,q in zip(points,points[1:])) or
            not (before.stop<=a[2]<=a[3]<=applied.tick and finish.stop<=b[2]<=b[3]<=restored.tick)):
        return "stage-order"
    row["stage_order"]=1
    original=base.pose[role][1]
    moved=applied.pose[role][1]
    shift=tr.angle(original,moved)
    row.update(shift_deg=shift,undo_error_deg=tr.angle(original,restored.pose[role][1]),
               end_error_deg=tr.angle(original,end.pose[role][1]))
    if shift<.0001: return "indistinct-write"
    tolerance=min(.001,.2*shift)
    if (not local(base,before,role,tolerance) or not local(applied,finish,role,tolerance)
            or tr.angle(moved,a[6+i])>tolerance): return "apply-readback"
    stores=sorted((s for s in c.stores if s.gen==base.gen and s.mask&(1<<i) and
                   s.start<=end.stop and s.end>=base.tick),key=lambda s:s.start)
    if len(stores)!=2: return "store-count"
    for s,op,expected in zip(stores,(a,b),(moved,original)):
        if ((s.frame,s.run,s.tid,s.mask,s.channels,s.changed)!=(f,base.run,base.tid,1<<i,2,1) or
                s.source!="Transform.localRotation" or not op[2]<=s.start<=s.end<=op[3] or
                tr.angle(expected,s.q)>tolerance): return "setter"
    row["setters"]=1
    if not all(local(base,p,role,tolerance) for p in (restored,pre,end)): return "restore-readback"
    if c.bad or c.drops or c.lost or c.bad_frames.get(f): return "incomplete-trace"
    row["restored"]=1
    # Observe before the next Fix or evaluation. A later BipedIK pose belongs
    # to a different animation frame and need not match this one.
    previous=end
    for name,stage in (("next_before","GameApp.Update.before"),("next_update","GameApp.Update.after"),
                       ("next_fix","BipedIK.Fix.before")):
        p=tr.only(c.frames.get(f+1,[]),stage)
        if not p: row[name]="missing"
        elif p.gen!=base.gen: row[name]="generation-change"
        elif not p.valid: row[name]=p.note
        elif (not same_rig(base,p) or p.tick<=previous.stop or p.seq<=previous.seq or
              c.bad_frames.get(f+1)): row[name]="unverified"
        else:
            if name!="next_before": row[name+"_deg"]=tr.angle(original,p.pose[role][1])
            row[name]="baseline" if local(base,p,role,tolerance) else (
                "overlay" if local(applied,p,role,tolerance) else "changed")
            previous=p
    return ""


def audit(c):
    result=[]
    attempted={f for f,t in c.trial_frames.items() if t[2] or t[3] or t[4]}
    for f in sorted(set(c.ik_apply)|set(c.ik_undo)|attempted):
        a,b=c.ik_apply.get(f),c.ik_undo.get(f)
        points=[tr.only(c.frames.get(f,[]),name) for name in STAGES]
        trial=c.trial_frames.get(f)
        mask=(a[4] if a else 0) | ((trial[2]|trial[3]|trial[4]) if trial else 0)
        info=dict(file=c.path.name,version=c.version,frame=f,trial_frame=trial[-1] if trial else "",
                  trial_end=c.rows["trial-end"][0][-1] if len(c.rows["trial-end"])==1 else "missing")
        skin=[k for k in c.skins if k.frame==f and a and k.gen==a[0]]
        info.update(meshes=len(skin),callers=",".join(sorted({s.caller for s in skin})),
                    live_bind_meshes=sum(bool(s.mapping) for s in skin))
        if b and skin:
            delays=[(k.tick-b[3])*1.e6/c.freq for k in skin]
            info.update(after_undo_meshes=sum(d>0 for d in delays),
                        first_sample_minus_undo_us=min(delays),last_sample_minus_undo_us=max(delays))
        try:
            metrics=tr.camera_metrics(c,f)
            info.update(overlay_verified=metrics["ik_verified"],overlay_issue=metrics["ik_issue"])
        except (ValueError,IndexError,KeyError,TypeError,ArithmeticError):
            info.update(overlay_verified=0,overlay_issue="incomplete-render-data")
        if not mask:
            result.append(dict(info,joint="unknown",restored=0,issue="missing-mask"))
        for i in (1,2):
            if not mask&(1<<i): continue
            row=info.copy()
            try:
                row["issue"]=joint(c,f,i,points,a,b,row)
                # These residuals are descriptive even on a fallback path.
                # They never change the separate TraceReport overlay verdict.
                for p,label in ((points[0],"skin_base_deg"),(points[2],"skin_overlay_deg")):
                    if p and skin:
                        edges=[tr.skin_delta(c,p,k) for k in skin]
                        if all(d and i in d for d in edges): row[label]=max(d[i][1] for d in edges)
            except (ValueError,IndexError,KeyError,TypeError,ArithmeticError):
                row.setdefault("issue","invalid-sample")
            result.append(row)
    return result


def report(paths,out):
    seen=set()
    with out.open("w",encoding="utf-8",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=FIELDS,delimiter="\t")
        writer.writeheader()
        for path in paths:
            clips,_=tr.read_logs([path])
            for c in clips:
                if c.digest in seen: continue
                seen.add(c.digest)
                rows=audit(c)
                if not rows: continue
                writer.writerows(rows)
                frames={r["frame"] for r in rows}
                restored=frames-{r["frame"] for r in rows if not r["restored"]}
                following=restored-{r["frame"] for r in rows if
                                     not r.get("next_update")==r.get("next_fix")=="baseline"}
                overlay={r["frame"] for r in rows if r["overlay_verified"]}
                print(path.name,rows[0]["trial_end"],len(frames),"frames,",len(restored),"restored,",
                      len(following),"next baseline,",len(overlay),"CPU overlay verified")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files",nargs="*",default=[str(ROOT/"captures"/"F8-*.log")])
    paths=sorted({Path(p) for arg in parser.parse_args().files for p in glob(arg)})
    if not paths: parser.error("no matching files")
    report(paths,ROOT/"captures"/"RestoreAudit.tsv")
