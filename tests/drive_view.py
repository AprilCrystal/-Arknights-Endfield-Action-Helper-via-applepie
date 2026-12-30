"""Create a local numeric replay from the C++ lease test, no browser dependencies."""
import csv
import json
import math
from pathlib import Path

base=Path(__file__).resolve().parents[1]
reader=base/"bin"/"drive.tsv"
clips={}
with reader.open(encoding="ascii") as stream:
    for row in csv.DictReader(stream,delimiter="\t"):
        frame,dt,weight=int(row["frame"]),float(row["dt"]),float(row["weight"])
        vectors=[list(map(float,row[k].split(","))) for k in ("baseElbow","baseWrist","target","elbow","wrist")]
        assert all(len(v)==3 for v in vectors) and dt>=0 and 0<=weight<=1
        be,bw,target,pe,pw=vectors
        if not weight:
            assert be==pe and bw==pw and int(row["applied"])==0
        if weight==1 and not int(row["clamped"]):
            assert math.dist(target,pw)<1.e-5
        clip=clips.setdefault(int(row["rig"]),[])
        assert not clip or clip[-1][0]<frame
        clip.append([frame,dt,weight,*vectors,int(row["clamped"])])
if not clips: raise ValueError("Empty C++ replay")
data=json.dumps(list(clips.values()),separators=(",",":"),allow_nan=False)
template=(base/"tests"/"replay_view.html").read_text(encoding="utf-8")
token="/*NUMERIC_CLIPS*/[]"
assert template.count(token)==1
dest=base/"captures"/"IK-Replay.html"
dest.write_text(template.replace(token,data),encoding="utf-8")
print("Verified",sum(map(len,clips.values())),"samples in",len(clips),"segments:",dest.name)
