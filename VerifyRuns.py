"""Offline audit of live F8 files. Use --curves for per-mesh FK residuals.

Run from ModMain with python VerifyRuns.py "captures/F8-*.log".
Submission counters count mesh ranges on the CPU. "submitted" ends before the
frame marker. "between_updates" and "boundary" are separate, disjoint counts.
The active_ subset covers frames with an overlay. Only verified runs enter totals.
"""
import argparse
from collections import Counter
import csv
from glob import glob
from pathlib import Path
import re

import ArmMotion as motion
import ArmTest as arm
import TraceReport as tr

ROOT=Path(__file__).resolve().parent
FIELDS="""source version actor mode action space status reason verified_frames
apply_records undo_records applied restored manual withdrawn fresh_sequences max_age_ms
meshes mesh_samples packed submitted between_updates boundary after_undo
active_packed active_submitted active_between_updates active_boundary active_after_undo
matrix_edges max_angle_deg max_matrix_deg max_matrix_fraction max_restore_deg
mesh_error undo_error mesh_peak elbow_step wrist_step min_cosine max_weighted_error
max_joint_error_deg max_elbow_error full_weight_frames max_full_target_error max_measured_target_error""".split()
CURVE="source frame mesh active weight elbow wrist elbow_step wrist_step max_error undo_error".split()
INVALID=(ValueError,IndexError,KeyError,TypeError,ArithmeticError,OSError)


def actions():
    known={}
    for p in sorted((ROOT/"actions").glob("*.json")):
        try:
            key=motion.compile_clip(p)
        except INVALID:
            continue
        known.setdefault(key,[]).append(p.name)
    return known


def action(c,known):
    if c.rows["pose-source"]:
        tag=c.rows["pose-source"][0][2]
        return tag,"shoulder" if tag=="AMR2" else "body"
    if not c.rows["motion"]: return "",""
    space="body" if c.rows["motion"][0][3]=="1" else "world"
    if c.rows["motion"][0][2]=="AMK2": space="shoulder"
    keys=[dict(frame=int(k[2]),offset=list(tr.floats(k[3],3)),gain=float(k[4]))
          for k in c.rows["motion-key"]]
    wire=motion.compile_keys(dict(space=space,keys=keys))
    return ",".join(known.get(wire,[c.rows["motion"][0][2]])),space


def audit(c,known,curves=False):
    row=dict(source=c.path.name,version=c.version,status="rejected",
             actor=",".join(dict.fromkeys(re.sub(r"_\d+$","",r[8])
                            for r in c.rows["actor"] if len(r)>8)))
    if c.version not in ("0.0.12","0.0.13","0.0.14","0.0.15","0.0.16","0.0.17"):
        row.update(status="unsupported",reason="no supported trial proof")
        return row,[]
    row.update(apply_records=len(c.rows["ik-apply"]),undo_records=len(c.rows["ik-undo"]))
    try:
        version,=c.rows["version"]
        arm.require(version[3:5]==["6af5ee80","6aec554e"] and version[-1] in ("passive-trs","bounded-ik"),
                    "not a live build")
        start,=c.rows["trial-begin"]
        arm.require(start[2] in ("0","1","2","3"),"invalid mode")
        row["mode"]=arm.NAMES[int(start[2])]
        row["action"],row["space"]=action(c,known)
        proof=arm.inspect(c)
        # Keep the single-use receipt out of both exports and diagnostics.
        metrics={k:proof[k] for k in FIELDS if k in proof}
        metrics.update(verified_frames=proof["verified"],restored=len(c.ik_undo),
                       max_angle_deg=proof["max_angle"])
        active=[tr.camera_metrics(c,f) for f in sorted(c.ik_apply)]
        if active:
            metrics.update(matrix_edges=sum(r["ik_matrix_edges"] for r in active),
                           max_matrix_deg=max(r["ik_matrix_angle"] for r in active),
                           max_matrix_fraction=max(r["ik_matrix_fraction"] for r in active),
                           max_restore_deg=max(r["ik_restored_angle"] for r in active))
        if c.version!="0.0.12":
            frames=[dict(frame=f) for f in range(c.start,c.end)]
            tr.submission_metrics(c,frames)
            for prefix,subset in (("",frames),("active_",[r for r in frames if r["frame"] in c.ik_apply])):
                for key,original in (("packed","pack_same"),("submitted","submit_match"),
                                     ("between_updates","between_updates"),("boundary","submit_boundary"),
                                     ("after_undo","submit_after_undo")):
                    metrics[prefix+key]=sum(r[original] for r in subset)
        points=[]
        if curves:
            checked={f for f,r in c.trial_frames.items() if r[-1]=="ok"}
            points=[dict(source=c.path.name,**p) for p in motion.palette_track(c,checked)]
        row.update(status="verified",**metrics)
        return row,points
    except INVALID as e:
        # Conversion exceptions may quote raw input. Only export plain diagnostics.
        reason=str(e) if isinstance(e,ValueError) and re.fullmatch(r"[\w .,/()-]+",str(e)) else "malformed record"
        end=c.rows["trial-end"]
        if len(end)==1 and len(end[0])==10 and re.fullmatch("[a-z-]+",end[0][-1]) and end[0][-1]!="done":
            reason+=" ("+end[0][-1]+")"
        row["reason"]=reason
        return row,[]


def write(path,fields,rows):
    with path.open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=fields,delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def report(paths,out,curves=False):
    rows,points,seen,known=[],[],set(),actions()
    for path in paths:
        try:
            captures,duplicates=tr.read_logs([path])
            arm.require(len(captures)==1 and not duplicates,"expected one capture per live file")
            c=captures[0]
        except INVALID:
            rows.append(dict(source=path.name,status="rejected",reason="unreadable or ambiguous capture"))
            continue
        if c.digest in seen:
            rows.append(dict(source=path.name,version=c.version,status="duplicate",reason="same capture content"))
            continue
        seen.add(c.digest)
        row,curve=audit(c,known,curves)
        rows.append(row)
        points.extend(curve)
    write(out,FIELDS,rows)
    if curves: write(out.with_suffix(".curves.tsv"),CURVE,points)
    return rows


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files",nargs="*",default=[str(ROOT/"captures"/"F8-*.log")])
    parser.add_argument("--curves",action="store_true")
    args=parser.parse_args()
    paths=sorted({Path(p) for g in args.files for p in glob(g)})
    if not paths: parser.error("no matching F8 files")
    dest=ROOT/"captures"/"Verified.tsv"
    rows=report(paths,dest,args.curves)
    for row in rows:
        if row["status"]=="rejected": print(row["source"],row["reason"])
    print(dest,dict(Counter(r["status"] for r in rows)))
    print("Verified totals",{k:sum(r.get(k,0) for r in rows if r["status"]=="verified")
                             for k in ("applied","restored","active_packed","active_submitted",
                                       "active_between_updates","active_boundary","active_after_undo","matrix_edges")})
