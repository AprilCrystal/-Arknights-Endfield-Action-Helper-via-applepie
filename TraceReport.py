"""Read-only F8 trace analysis. Usage: python TraceReport.py captures/*.log -o Report.md"""
from __future__ import annotations

import argparse
import csv
import hashlib
import math
import glob
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

PREFIX = "[ActionMod Skeleton] "
ARM = ("RightShoulder", "RightUpperArm", "RightLowerArm", "RightHand")
B, R, A = "BipedIK.after", "SRP.RenderLoop.before", "SRP.RenderLoop.after"
END, BEGIN = "Director.AnimationEnd.after", "Director.AnimationBegin.before"
PRE, POST = "SMC.Update.before", "SMC.Update.after"
LOCAL_EPS, DEG_EPS, WORLD_EPS = 2e-5, 0.01, 4e-4
SKIN_POS, SKIN_DEG = 5e-4, 0.05


def segments(paths):
    """Never join captures by ordinal. An exported DebugView log can contain many sessions."""
    for path in paths:
        data = Path(path).read_bytes()
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        rows = []
        observers = {}
        for line in data.decode(encoding, "replace").splitlines():
            if PREFIX not in line:
                continue
            payload = line.split(PREFIX, 1)[1].rstrip("\t\r\0 ")
            if payload.startswith("observer|"):
                parts = payload.split("|")
                if len(parts) == 3:
                    observers[parts[1]] = parts[2]
            if payload.startswith("begin|"):
                if rows:
                    yield Capture(path, rows, observers)
                rows = [payload]
            elif rows:
                rows.append(payload)
                if payload.startswith("end|"):
                    yield Capture(path, rows, observers)
                    rows = []
        if rows:
            yield Capture(path, rows, observers)


def unique_segments(paths,dupes=None):
    """Keep only fingerprints while iterating over large batches of live traces."""
    names = {}
    for c in segments(paths):
        if c.digest in names:
            if dupes is not None:
                dupes.append((c.name, names[c.digest]))
        else:
            names[c.digest] = c.name
            yield c


def read_logs(paths):
    dupes = []
    return list(unique_segments(paths,dupes)), dupes


def floats(text, n):
    out = tuple(float(t) for t in text.split(","))
    if len(out) != n or not all(map(math.isfinite, out)):
        raise ValueError("bad vector")
    return out


def angle(q, p):
    n = math.sqrt(sum(x*x for x in p)*sum(y*y for y in q))
    if not 0.995 < n < 1.005:
        raise ValueError("bad quaternion")
    x = abs(sum(a*b for a,b in zip(p,q))) / n
    return math.degrees(2*math.acos(min(1., x)))


@dataclass
class Point:
    frame: int
    seq: int
    gen: int
    tid: int
    tick: int
    name: str
    note: str
    start: int = 0
    stop: int = 0
    run: int = 0
    revision: int = 0
    pose: dict = field(default_factory=dict)
    basis: tuple = ()
    parent_q: tuple = ()
    parent_basis: tuple = ()

    @property
    def valid(self):
        return self.issue == ""

    @property
    def issue(self):
        if self.note != "pose":
            return self.note
        return ",".join(r for r in ARM if r not in self.pose)


@dataclass(frozen=True)
class Delta:
    pos: float
    deg: float
    world: float
    scale: float
    bone: str

    @property
    def local_ok(self):
        return self.pos <= LOCAL_EPS and self.deg <= DEG_EPS and self.scale <= LOCAL_EPS

    @property
    def same(self):
        return self.local_ok and self.world <= WORLD_EPS


def delta(p, q):
    if not p or not q or not p.valid or not q.valid or (p.gen,p.tid) != (q.gen,q.tid):
        return None
    values = []
    for role in ARM:
        a,b = p.pose[role],q.pose[role]
        values.append((math.dist(a[0],b[0]), angle(a[1],b[1]), math.dist(a[2],b[2]),
                       math.dist(a[3],b[3]) if a[3] and b[3] else 0.))
    worst = max(range(4), key=lambda i: max(x/eps for x,eps in zip(values[i],(LOCAL_EPS,DEG_EPS,WORLD_EPS,LOCAL_EPS))))
    return Delta(*(max(col) for col in zip(*values)),ARM[worst])


@dataclass
class Publish:
    frame: int
    gen: int
    run: int
    group: int
    kind: int
    tick: int
    tid: int
    completions: list = field(default_factory=list)


@dataclass
class Writer:
    frame: int
    gen: int
    run: int
    tid: int
    start: int
    end: int
    mode: str
    slots: int
    issued: int
    first: int
    last: int
    conversions: int = 0
    expected: int = 0
    verified: bool = False
    force: bool = False
    key: int = 0
    count: int = 0
    checked: int = 0
    weight: float = 0.
    ordinal: tuple = ()
    source: tuple = ()
    targets: dict = field(default_factory=dict)


@dataclass
class Input:
    source: int
    ordinal: int
    avatar: int
    order: int
    flag: int
    weight: float
    pose: int
    feedback: int
    scene: int
    q: tuple
    prior: tuple
    output: tuple
    saved: tuple


@dataclass
class Reader:
    frame: int
    gen: int
    run: int
    tid: int
    start: int
    end: int
    key: int
    count: int
    mapped: int
    duplicate: int
    selected: int
    mode: str
    bones: dict = field(default_factory=dict)


@dataclass
class Skin:
    frame: int
    gen: int
    index: int
    tid: int
    tick: int
    mesh: int
    mask: int
    caller: str
    began: int = 0
    packed: int = 0
    returned: int = 0
    outputs: int = 0
    pack_mask: int = 0
    mapping: int = 0
    slots: tuple = ()

    @property
    def direct(self):
        return self.caller=="c8e453" and self.mapping in (1,2) and self.began>0

    @property
    def full_pack(self):
        return bool(self.packed and self.outputs and self.mask==self.pack_mask==15)


@dataclass
class Store:
    frame: int
    gen: int
    run: int
    tid: int
    start: int
    end: int
    caller: int
    mask: int
    channels: int
    changed: int
    q: tuple
    world: int = 0

    @property
    def source(self):
        if self.world: return "Transform.rotation" if self.channels==2 else "Transform.position"
        if self.caller==0xe3970: return "TransformAccess.rotation"
        if self.caller==0x429ff4: return "Transform.localPosition"
        if self.caller==0xe53c4: return "Transform.localScale"
        if self.caller==0xe5753: return "Transform.SetPositionAndRotation"
        if self.caller==0x53f1fd: return "Transform.SetLocalPositionAndRotation"
        if self.caller == 0x3f09a4: return "Animator.Bulk"
        if 0x146f8f8<=self.caller<0x146fe93: return "Animator.TRS"
        if 0x14cb59c<=self.caller<0x14cecd2: return "Morph.Scene"
        if 0x14cb338<=self.caller<0x14cb59c: return "Other.Binding"
        if self.caller==0xdaa4e: return "Transform.localRotation"
        return f"UnityPlayer+{self.caller:x}"


def only(points, name):
    found = [p for p in points if p.name == name]
    return found[0] if len(found)==1 else None


class Capture:
    def __init__(self, path, rows, observers=None):
        self.path = Path(path)
        self.digest = hashlib.sha256("\n".join(rows).encode()).hexdigest()[:20]
        _, self.cid, epoch, start, freq = rows[0].split("|")
        self.epoch, self.start, self.freq = int(epoch), int(start), int(freq)
        if self.freq <= 0:
            raise ValueError("invalid QPC frequency")
        self.name = f"{self.path.name} #{self.cid} ({self.start})"
        self.rows = defaultdict(list)
        self.frames = defaultdict(list)
        self.points = {}
        self.bad = Counter()
        self.bad_frames = defaultdict(set)
        self.obs = {}
        self.end = None
        self.pubs = {}
        self.writers = []
        self.outputs = {}
        self.readers = {}
        self.controls = []
        self.busy = {}
        self.stores = []
        self.solvers = {}
        self.limbs = []
        self.previews = {}
        self.goals = {}
        self.natives = []
        self.skins = []
        self.skin_paths = {}
        self.live_binds = {}
        self.binds = {}
        self.matrices = {}
        self.maps = {}
        self.ik_apply = {}
        self.ik_undo = {}
        self.trial_frames = {}
        self.schedule = []
        self.master = {}
        self.fences = Counter()
        self.duplicates = set()
        self.drops = 0
        self.lost = 0
        self.version = ""
        for line in rows:
            r = line.split("|")
            if r[0] == "observer" and len(r)==3:
                self.obs[r[1]] = r[2]
                continue
            if len(r)<2 or r[1] != self.cid:
                self.bad["wrong-id/fragment"] += 1
                continue
            self.rows[r[0]].append(r)
        if not self.obs:
            self.obs = dict(observers or {})
        self.version = self.rows["version"][0][2] if self.rows["version"] else (
            "0.0.8?" if any(self.rows[k] for k in ("fence-publish","write-map","writes")) else
            "0.0.7?" if self.rows["master-job"] else "legacy")
        self.modern = bool(self.rows["version"])
        for kind in ("end","capture-status","trace-status","stage","sample","basis","pose","master","schedule",
                     "write-set","fence-publish","writer","writes","skin","skin-path","bind","skin-bind",
                     "skin-matrix","native","scene-store","hierarchy-busy","buffer-output","solver-state","limb",
                     "preview","preview-reach","ik-apply","ik-undo","trial-frame",
                     "buffer-target","buffer-consumer","buffer-input"):
            for r in self.rows[kind]:
                try:
                    self._ingest(kind,r)
                except (KeyError,IndexError,ValueError,TypeError,OverflowError):
                    self.bad["malformed-"+kind]+=1
                    if kind in ("stage","sample","pose","basis","writer","master","schedule") and len(r)>2 and r[2].isdigit():
                        self.bad_frames[int(r[2])].add("bad-"+kind)
        for r in self.rows["fence-done"]:
            try:
                self._match(r)
            except (KeyError,IndexError,ValueError):
                self.fences["malformed"]+=1
        # Legacy probes wrote one extra Update.before at the exclusive end.
        if self.end is not None and self.end in self.frames and all(
                p.name=="GameApp.Update.before" for p in self.frames[self.end]):
            for p in self.frames.pop(self.end):
                del self.points[p.seq]
        previous=None
        for p in self.points.values():
            if not previous and p.seq != 1:
                self.bad_frames[p.frame].add("missing-prefix")
            if previous and (p.seq!=previous.seq+1 or p.frame<previous.frame or p.tick<previous.tick):
                self.bad_frames[p.frame].add("sequence/QPC")
            if self.modern and (p.start < p.tick or p.stop < p.start) and p.note == "pose":
                self.bad_frames[p.frame].add("sample-time")
            previous=p
        if self.end is None:
            self.bad["no-end"]+=1
        if self.modern:
            if len(self.rows["trace-status"])!=1 or len(self.rows["capture-status"])!=1:
                self.bad["incomplete-status"]+=1
            status=self.rows["trace-status"]
            if status and (not status[0][-1].isdigit() or int(status[0][-1])!=len(self.points)):
                self.bad["stage-count"]+=1
            if self.version in ("0.0.10","0.0.11","0.0.12","0.0.13","0.0.14","0.0.15","0.0.16","0.0.17"):
                newest=self.version!="0.0.10"
                trial=self.version in ("0.0.12","0.0.13","0.0.14","0.0.15","0.0.16","0.0.17")
                needed={"BipedIK.UpdateSolver","Scene.R","Scene.TR","Scene.TRS","Scene.TRS.Job","Scene.TRS.Bulk",
                        "Skin.Matrices","Skin.HierarchyBatch","Skin.StreamBatch","Skin.Pack"}
                if newest:
                    needed.update(("BipedIK.FixTransforms","IKSolverTrigonometric.OnUpdate","Scene.WorldRotation",
                                   "Scene.WorldPosition","Scene.LocalPosition","Scene.LocalScale"))
                    for p in self.points.values():
                        if p.name=="BipedIK.before" and p.seq not in self.solvers:
                            self.bad_frames[p.frame].add("missing-solver-state")
                loops={r[2] for r in self.rows["loop-binding"] if len(r)==4}
                if trial: needed.add("GameApp.OnApplicationQuit")
                if self.version in ("0.0.13","0.0.14","0.0.15","0.0.16","0.0.17"): needed.add("Skin.SubmitRange")
                if (len(self.obs)!=(53 if self.version in ("0.0.13","0.0.14","0.0.15","0.0.16","0.0.17") else 52 if trial else 51 if newest else 45) or not needed.issubset(self.obs)
                        or len(loops)!=8 or not loops.issubset(self.obs)):
                    self.bad["observer-coverage"]+=1
                if any(not k.returned for k in self.skins): self.bad["skin-path"]+=1
                for w in self.writers:
                    if w.mode!="buffer": continue
                    if not w.ordinal or sum(1<<i for i in w.targets)!=w.checked or w.checked!=w.issued:
                        self.bad["incomplete-output"]+=1
                for t in self.readers.values():
                    if t.duplicate or sum(1<<i for i in t.bones)!=t.mapped:
                        self.bad["incomplete-input"]+=1
                if any(k.mapping==3 for k in self.skins): self.bad["skin-slot-conflict"]+=1
                for key,live in self.live_binds.items():
                    _,g,_,mesh,b=key
                    original=self.binds.get((g,mesh,b))
                    if original is not None and not np.allclose(live,original,atol=1e-6,rtol=1e-6):
                        self.bad["skin-bind-conflict"]+=1

    def _ingest(self,k,r):
        if k=="end":
            self.end=int(r[2])
        elif k=="capture-status":
            if r[2]!="complete":
                self.bad["end-"+r[2]]+=1
            self.lost+=int(r[3])
        elif k=="trace-status":
            if len(r)!=8: raise ValueError()
            self.drops+=sum(map(int,r[2:5]))
        elif k=="stage":
            f,s,g,t,q=map(int,r[2:7])
            if s in self.points:
                self.bad_frames[f].add("duplicate-seq")
                self.bad_frames[self.points[s].frame].add("duplicate-seq")
                return
            p=Point(f,s,g,t,q,r[7],r[8])
            self.frames[f].append(p)
            self.points[s]=p
        elif k in ("pose","sample","basis"):
            f,s,g=map(int,r[2:5])
            p=self.points[s]
            if g!=p.gen or f!=p.frame:
                raise ValueError()
            if k=="sample":
                if p.start: raise ValueError()
                p.start,p.stop,p.run,p.revision=map(int,r[5:9])
            elif k=="basis":
                p.parent_q=floats(r[5],4)
                angle(p.parent_q,p.parent_q)
                if len(r)>8: p.parent_basis=floats(r[8],9)
                p.basis=tuple(tuple(map(int,x.split(","))) for x in r[6:8])
                if len(p.basis)!=2 or any(len(x)!=4 for x in p.basis):
                    p.basis=()
                    raise ValueError()
            elif r[5] in ARM:
                if r[5] in p.pose: raise ValueError()
                q=floats(r[7],4)
                angle(q,q)
                p.pose[r[5]]=(floats(r[6],3),q,floats(r[8],3),floats(r[9],3) if len(r)>9 else ())
        elif k=="master":
            f,g,j=map(int,r[2:5])
            if r[5]=="update-out":
                key=(g,j)
                if key in self.master: self.duplicates.add(key)
                self.master[key]=(f,*map(int,r[6:11]))
        elif k=="schedule":
            self.schedule.append((*map(int,r[2:5]),r[5],r[6],*map(int,r[7:])))
        elif k=="write-set":
            f,g,rev=map(int,r[2:5])
            if len(r)!=14 or (g,rev) in self.maps: raise ValueError()
            self.maps[g,rev]=(f,*map(int,r[5:]))
        elif k=="hierarchy-busy":
            f,s,g,group,kind=map(int,r[2:7])
            p=self.points[s]
            if p.gen!=g or p.frame!=f or p.note!="hierarchy-busy": raise ValueError()
            self.busy[s]=group,kind
        elif k=="fence-publish":
            if len(r)==5:
                self.fences["legacy-publish"]+=1
                return
            v=Publish(*map(int,r[2:9]))
            key=v.gen,v.run
            if key in self.pubs: self.duplicates.add(key)
            self.pubs[key]=v
        elif k=="writer":
            f,g,j,t,a,b=map(int,r[2:8])
            slots,pos,rot,scl,first,last,count,eligible,conv,mapped,issued,valid,force=map(int,r[9:22])
            expected=int(r[22]) if len(r)>22 else eligible
            selected=int(r[23]) if len(r)>23 else mapped
            is_buf=r[8]=="buffer"
            if (a>b or not t or r[8] not in ("direct","buffer")
                    or (first and not (a<=first<=last<=b))): raise ValueError()
            if is_buf:
                verified=bool(valid and count>=eligible>=expected>0 and conv==expected and first and
                              not selected & ~mapped and selected==issued)
                if issued and not verified:
                    self.bad["unconfirmed-mask"]+=1
                    issued=0
            else:
                verified=bool(first and not (pos|rot|scl) & ~slots)
                issued=(pos|rot|scl) if verified else 0
            w=Writer(f,g,j,t,a,b,r[8],mapped if is_buf else slots,issued,first,last,conv,expected,verified,bool(force))
            self.writers.append(w)
            if is_buf:
                if (f,g,j,t,a) in self.outputs: raise ValueError()
                self.outputs[f,g,j,t,a]=w
                w.count=count
        elif k=="buffer-output":
            w=self.outputs[tuple(map(int,r[2:7]))]
            end,key,count,checked=map(int,r[7:11])
            ordinal,source=(tuple(map(int,x.split(","))) for x in r[12:14])
            weight=float(r[11])
            if (w.ordinal or w.end!=end or w.count!=count or len(ordinal)!=4 or len(source)!=4
                    or checked not in range(16) or checked & ~w.issued or not math.isfinite(weight)):
                raise ValueError()
            w.key,w.checked,w.weight,w.ordinal,w.source=key,checked,weight,ordinal,source
        elif k=="buffer-target":
            w=self.outputs[tuple(map(int,r[2:7]))]
            bone=int(r[7])
            if bone not in range(4) or bone in w.targets or not (w.checked & (1<<bone)): raise ValueError()
            q=floats(r[8],4)
            angle(q,q)
            w.targets[bone]=q
        elif k=="buffer-consumer":
            v=Reader(*map(int,r[2:13]),r[13])
            key=v.frame,v.gen,v.run,v.tid,v.start
            if (key in self.readers or v.end<v.start or v.mode not in ("Animator.MorphScene","Animator.MorphStream")
                    or v.mapped not in range(16) or v.selected & ~v.mapped or
                    (*key,v.end,v.mode,0) not in self.natives): raise ValueError()
            self.readers[key]=v
        elif k=="buffer-input":
            v=self.readers[tuple(map(int,r[2:7]))]
            i=int(r[7])
            if i not in range(4) or i in v.bones or not v.mapped & (1<<i): raise ValueError()
            b=Input(*map(int,r[8:13]),float(r[13]),*map(int,r[14:17]),*(floats(x,4) for x in r[17:21]))
            if (b.ordinal not in range(v.count) or b.source<0 or b.avatar<0 or b.order not in range(4) or
                not math.isfinite(b.weight) or (v.selected&(1<<i) and (not b.order or b.flag!=4))):
                raise ValueError()
            if b.pose: angle(b.prior,b.output)
            if b.feedback: angle(b.saved,b.saved)
            if v.selected&(1<<i): angle(b.q,b.q)
            v.bones[i]=b
        elif k=="writes":
            f,g,direct,buf,pos,rot,scl,first,last,entered=map(int,r[2:12])
            if buf: self.writers.append(Writer(f,g,0,0,entered,entered,"buffer",0,0,0,0))
            if direct and first:
                self.writers.append(Writer(f,g,0,0,first,last,"direct",0,pos|rot|scl,first,last))
        elif k=="skin":
            s=Skin(*map(int,r[2:9]),r[9].lower())
            key=s.frame,s.gen,s.index,s.mesh
            if not s.tid or s.mask not in range(1,16) or key in self.skin_paths: raise ValueError()
            self.skin_paths[key]=s
            self.skins.append(s)
        elif k=="skin-path":
            s=self.skin_paths[tuple(map(int,r[2:6]))]
            began,packed,returned,outputs,mask,mapping=map(int,r[6:12])
            slots=tuple(map(int,r[12].split(",")))
            if (s.returned or not 0<=began<=s.tick<=returned or (packed and not s.tick<=packed<=returned)
                    or outputs not in range(4) or bool(outputs)!=bool(packed) or (not packed and mask)
                    or mask<0 or mask & ~s.mask or mapping not in range(4) or len(slots)!=4
                    or sum(1<<i for i,t in enumerate(slots) if t>=0)!=s.mask
                    or len({i for i in slots if i>=0})!=s.mask.bit_count()):
                raise ValueError()
            s.began,s.packed,s.returned,s.outputs=began,packed,returned,outputs
            s.pack_mask,s.mapping,s.slots=mask,mapping,slots
        elif k in ("bind","skin-bind","skin-matrix"):
            f,g,i,m,b=map(int,r[2:7])
            table={"bind":self.binds,"skin-bind":self.live_binds,"skin-matrix":self.matrices}[k]
            key=(g,m,b) if k=="bind" else (f,g,i,m,b)
            if key in table: raise ValueError()
            table[key]=np.array(floats(r[7],16)).reshape(4,4,order="F")
        elif k=="native":
            self.natives.append((*map(int,r[2:8]),r[8],int(r[9])))
        elif k in ("preview","preview-reach"):
            f,seq,g,flag=map(int,r[2:6])
            p=self.points[seq]
            if (p.frame,p.gen)!=(f,g) or flag not in (0,1): raise ValueError()
            if k=="preview":
                if f in self.previews or len(r)!=13: raise ValueError()
                weight,clamped=float(r[6]),int(r[7])
                raw=tuple(map(float,r[8:11]))
                if not 0<=weight<=1 or clamped not in (0,1) or not all(map(math.isfinite,raw)): raise ValueError()
                q1,q2=floats(r[11],4),floats(r[12],4)
                if flag: angle(q1,q1); angle(q2,q2)
                self.previews[f]=(p,flag,weight,clamped,q1,q2,raw)
            else:
                if f in self.goals or len(r)!=9 or self.previews[f][0] is not p: raise ValueError()
                self.goals[f]=(flag,*(np.array(floats(v,3)) for v in r[6:]))
        elif k in ("solver-state","limb"):
            mask,init=map(int,r[-4:-2])
            pos,rot=map(float,r[-2:])
            if mask&~14 or init not in (0,1) or not math.isfinite(pos+rot): raise ValueError()
            if k=="solver-state":
                f,g,seq,exists=map(int,r[2:-4])
                p=self.points[seq]
                if ((p.frame,p.gen,p.name)!=(f,g,"BipedIK.before") or seq in self.solvers or
                        exists not in (0,1) or (not exists and (mask or init))): raise ValueError()
                self.solvers[seq]=(exists,mask,init,pos,rot)
            else:
                f,g,tid,start,end=map(int,r[2:-4])
                if not tid or not mask or not 0<start<=end: raise ValueError()
                self.limbs.append((f,g,tid,start,end,mask,init,pos,rot))
        elif k in ("ik-apply","ik-undo","trial-frame"):
            table={"ik-apply":self.ik_apply,"ik-undo":self.ik_undo,"trial-frame":self.trial_frames}[k]
            f,g=map(int,r[2:4])
            if f in table: raise ValueError()
            if k=="trial-frame":
                if len(r)!=10: raise ValueError()
                table[f]=(g,*map(int,r[4:9]),r[9])
                return
            epoch,start,end,mask,status=map(int,r[4:9])
            if epoch<=0 or not 0<start<=end or mask&~6 or len(r)!=(13 if k=="ik-apply" else 9): raise ValueError()
            data=(g,epoch,start,end,mask,status)
            if k=="ik-apply":
                weight=float(r[9])
                if not 0<weight<=1: raise ValueError()
                data+=weight,floats(r[10],4),floats(r[11],4),floats(r[12],3)
            table[f]=data
        elif k=="scene-store":
            w=Store(*map(int,r[2:8]),int(r[8],16),*map(int,r[9:12]),floats(r[12],4),*map(int,r[13:]))
            if (w.start>w.end or w.mask not in range(1,16) or w.channels not in (1,2,3,4,7) or
                    w.changed not in (-1,0,1) or w.world not in (0,1) or (w.world and w.channels not in (1,2)) or
                (self.version in ("0.0.11","0.0.12","0.0.13","0.0.14","0.0.15","0.0.16","0.0.17") and len(r)!=14)):
                raise ValueError()
            self.stores.append(w)

    def _match(self,r):
        if len(r)==11:
            self.fences["legacy-no-group"]+=1
            return
        seen,g,j,f=map(int,r[2:6])
        tid,pub,entered,ret,group,kind,clear=map(int,r[7:14])
        v=self.pubs.get((g,j))
        if not v or (g,j) in self.duplicates or not group or (f,group,kind,pub)!=(v.frame,v.group,v.kind,v.tick):
            self.fences["identity-mismatch"]+=1
            return
        if not (pub<=entered<=ret and tid>0 and v.tid>0 and seen>=f and clear==1):
            self.fences["uncleared/order"]+=1
            return
        if r[6] not in ("Engine.JobComplete","Engine.CrossFrameComplete","SMC.CompleteJob"):
            self.fences["unknown-boundary"]+=1
            return
        if r[6]=="SMC.CompleteJob" and tid!=v.tid:
            self.fences["wrong-thread"]+=1
            return
        if any(pub<other.tick<=ret for other in self.pubs.values() if other is not v):
            self.fences["superseded"]+=1
            return
        if any(p.tick>pub and p.tick<=ret and p.gen!=g for p in self.points.values()):
            self.fences["actor-change"]+=1
            return
        if (g,j) in self.master:
            mf,known,mg,mt,cross,mtick=self.master[g,j]
            if not known or mf!=f or mg!=group or mt!=kind or mtick>pub:
                self.fences["master-mismatch"]+=1
                return
        # The first subsequent stage of a later frame is a hard upper limit.
        # A worker result drained the next frame cannot authorize the prior one.
        late=seen>f or any(p.frame>f and p.tick<=ret for p in self.points.values())
        v.completions.append((ret,late,r[6],tid,entered))
        self.fences["cross-frame" if late else "same-frame"]+=1

    @property
    def healthy(self):
        return self.modern and not (self.drops or self.lost or self.bad or self.duplicates or
            any(v!="0" for v in self.obs.values()) or any(len(r)!=4 or r[3]!="1" for r in self.rows["loop-binding"]) or
            set(self.fences)-{"cross-frame","same-frame"})

    def confirmed_at(self,p):
        if not p or not p.run or not p.valid: return False
        pub=self.pubs.get((p.gen,p.run))
        if not pub or pub.frame!=p.frame or pub.tid!=p.tid or (p.gen,p.run) not in self.master:
            return False
        at=p.tick
        if any(pub.tick<o.tick<=at for o in self.pubs.values()): return False
        if any(g==p.gen and pub.tick<q<=at and edge=="enter" for f,g,j,name,edge,group,kind,q,*_ in self.schedule):
            return False
        return any(not late and t<=at for t,late,*_ in pub.completions)

    def writer_window(self, gen, first, last):
        return [w for w in self.writers if w.gen==gen and w.end>=first and w.start<=last]

    def ordered(self,f,strict=True):
        pts=self.frames[f]
        if not pts:
            return "missing-frame"
        if strict and self.bad_frames.get(f):
            return "+".join(sorted(self.bad_frames[f]))
        if strict and len({p.gen for p in pts})!=1: return "generation-change"
        if strict and len({p.tid for p in pts})!=1: return "thread-change"
        if any(p.name=="BipedIK.after-suppressed" for p in pts): return "Biped-suppressed"
        if any(sum(p.name==name for p in pts)>1 for name in ("BipedIK.before",B)):
            return "duplicate-Biped"
        bp,b=only(pts,"BipedIK.before"),only(pts,B)
        if not bp or not b: return "missing-Biped"
        cameras=[p for p in pts if p.name in (R,A)]
        if not cameras or len(cameras)%2 or any(p.name!=(R,A)[i%2] for i,p in enumerate(cameras)):
            return "camera-pair"
        ordered=[bp,b]+cameras
        if len({p.gen for p in ordered})!=1: return "generation-change"
        if len({p.tid for p in ordered})!=1: return "thread-change"
        if any(u.seq>=v.seq or (u.stop or u.tick)>v.tick for u,v in zip(ordered,ordered[1:])):
            return "reversed/overlap"
        return ""


def links(c):
    """Correlate copied outputs to the next eligible native reader by time, never log order."""
    previous={}
    for v in sorted(c.readers.values(),key=lambda x:x.start):
        for i,b in v.bones.items():
            bit=1<<i
            identity=(v.gen,v.key,v.count,b.ordinal)
            barrier=previous.get(identity,0)
            if b.order: previous[identity]=v.end
            if not v.selected&bit: continue
            row=dict(frame=v.frame,generation=v.gen,stage=v.mode,source=b.source,ordinal=b.ordinal,
                     avatar=b.avatar,role=ARM[i],buffer=v.key,weight=b.weight,matched=0,reason="",
                     run="",producer="",lag="",gap_us="",natural_return="",nlerp_deg="",feedback_deg="",
                     writer_end="",reader_start=v.start,reader_end=v.end,scene_store=0)
            def reason():
                if v.duplicate&bit or not v.key: return "ambiguous-binding"
                writers=[w for w in c.outputs.values() if w.gen==v.gen and w.key==v.key and
                         w.count==v.count and w.end>barrier and w.start<=v.end]
                if any(w.end>=v.start for w in writers): return "writer-overlap"
                if not writers: return "no-earlier-output"
                w=max(writers,key=lambda w:w.end)
                if w.start<=barrier or any(x is not w and x.end>=w.start for x in writers):
                    return "overlap/reuse"
                if not w.run or not w.verified or not w.checked&bit or i not in w.targets:
                    return "unverified-output"
                if (w.source[i],w.ordinal[i])!=(b.source,b.ordinal): return "slot-change"
                if w.weight!=b.weight or w.targets[i]!=b.q: return "value-change"
                if v.mode=="Animator.MorphScene" and not b.scene: return "wrong-transform"
                start=[t for t in c.schedule if t[1:5]==(v.gen,w.run,"Apply","enter") and t[7]<=w.start]
                if len(start)!=1: return "ambiguous-apply"
                frame=start[0][0]
                if frame>v.frame: return "frame-order"
                if any(t[1]==v.gen and t[3:5]==("Apply","enter") and start[0][7]<t[7]<=v.start
                       for t in c.schedule): return "newer-apply"
                pub=c.pubs.get((v.gen,w.run))
                done=bool(pub and any(t[0]<v.start for t in pub.completions))
                row.update(matched=1,run=w.run,producer=frame,lag=v.frame-frame,writer_end=w.end,
                           gap_us=(v.start-w.end)*1.e6/c.freq,natural_return=int(done))
                return ""
            row["reason"]=reason()
            original=observed=None
            if v.mode=="Animator.MorphStream" and b.pose:
                original,observed=b.prior,b.output
                if b.feedback: row["feedback_deg"]=angle(b.prior,b.saved)
            elif v.mode=="Animator.MorphScene" and b.scene and b.feedback:
                stores=[s for s in c.stores if s.gen==v.gen and s.tid==v.tid and
                        s.caller in (0x14cc24a,0x14ce177) and s.mask==bit and v.start<=s.start<=s.end<=v.end]
                if len(stores)==1:
                    original,observed=b.saved,stores[0].q
                    row["scene_store"]=1
            if original is not None:
                sign=1 if sum(a*d for a,d in zip(original,b.q))>=0 else -1
                raw=np.array(original)*(1-b.weight)+np.array(b.q)*(sign*b.weight)
                n=np.linalg.norm(raw)
                if n>1e-9:
                    try: row["nlerp_deg"]=angle(raw/n,observed)
                    except ValueError: pass
            yield row


def rotmatrix(q):
    x,y,z,w=np.asarray(q)/np.linalg.norm(q)
    return np.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],
                     [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],
                     [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]])


def skin_worlds(c,k):
    """Remove bind transforms, retaining the common renderer basis."""
    worlds={}
    for i in range(4):
        if k.mask & (1<<i):
            key=k.frame,k.gen,k.index,k.mesh,i
            m=c.matrices[key]
            # The fallback loop at 0x1e2513 obtains localToWorld for
            # each bone directly. No bind multiplication on this branch.
            if k.caller=="1e256a":
                worlds[i]=m
            else:
                bind=c.live_binds[key] if k.mapping else c.binds[k.gen,k.mesh,i]
                worlds[i]=m @ np.linalg.inv(bind)
    return worlds


def skin_delta(c,p,k):
    """Cancel the common renderer basis, only compare direct edges."""
    if (p.frame,p.gen)!=(k.frame,k.gen) or not p.valid or not p.basis:
        return None
    indices,parents=p.basis
    if len(set(indices))!=4 or min(indices)<0:
        return None
    try:
        worlds=skin_worlds(c,k)
        errors={}
        for i in (1,2,3):
            if i-1 not in worlds or i not in worlds or indices[i-1]!=parents[i]:
                continue
            rel=np.linalg.solve(worlds[i-1], worlds[i])
            pos,q,_,scale=p.pose[ARM[i]]
            if not np.isfinite(rel).all() or not np.allclose(rel[3],[0,0,0,1],atol=1e-4):
                return None
            linear=rel[:3,:3]
            if scale:
                if min(map(abs,scale))<1.e-6: return None
                linear=linear/np.asarray(scale)
            u,s,v=np.linalg.svd(linear)
            if min(s)<1e-6 or np.linalg.det(u @ v)<0: return None
            rotation=u @ v
            cosine=(np.trace(rotation.T @ rotmatrix(q))-1)*0.5
            deg=math.degrees(math.acos(np.clip(cosine,-1.,1.)))
            errors[i]=(float(np.linalg.norm(rel[:3,3]-np.asarray(pos))),deg,
                       float(max(abs(s-1))) if scale else 0.)
        return errors or None
    except (KeyError,np.linalg.LinAlgError,ValueError):
        return None


def stats(v):
    if not v: return "—"
    a=np.asarray(v)
    return " / ".join(f"{x:.6g}" for x in np.percentile(a,[50,95,100]))


def window_evidence(c,pts,bp,skin):
    """Earliest observed boundary after the game IK. Never a write permit."""
    values=dict(first_batch="",last_pack="",first_camera="",last_camera="",first_input="",
                skin_packed=0,skin_direct=0,window_issue="",earliest="",earliest_ready="",
                clean_stages="",ready_stages="",fence_stages="",failed_stages="",
                to_skin_us="",post_ik_scene=0,post_ik_direct=0,post_ik_buffer=0,
                last_scene="",last_writer="",last_writer_end="",restore_candidate="",next_animation="")
    if not bp:
        return values
    cameras=[p for p in pts if p.name in (R,A)]
    if cameras:
        values.update(first_camera=cameras[0].tick,last_camera=cameras[-1].stop or cameras[-1].tick)
    if not skin:
        values["window_issue"]="no-skin"
        return values
    first=min(k.tick for k in skin)
    last=max(k.tick for k in skin)
    packs=[k.packed for k in skin if k.packed]
    begins=[k.began for k in skin if k.began]
    values.update(skin_packed=sum(k.full_pack for k in skin),skin_direct=sum(k.direct for k in skin),
                  first_batch=min(begins,default=""),last_pack=max(packs,default=""),first_input=first)
    start=bp.tick
    stores=[w for w in c.stores if w.gen==bp.gen and w.start<=last and w.end>=start]
    writers=c.writer_window(bp.gen,start,last)
    consumers=[v for v in c.readers.values() if v.gen==bp.gen and v.selected and v.start<=last and v.end>=start]
    for w in stores: values["post_ik_scene"]|=w.mask
    for w in writers: values["post_ik_"+w.mode]|=w.issued
    if stores:
        tail=max(stores,key=lambda w:w.end)
        values.update(last_scene=f"{tail.source}/{tail.caller:x}",last_writer=tail.source,last_writer_end=tail.end)
    if writers:
        tail=max(writers,key=lambda w:w.end)
        if tail.end>(values["last_writer_end"] or 0):
            values.update(last_writer=tail.mode,last_writer_end=tail.end)
    cutoff=min(begins,default=first)
    values["to_skin_us"]=(cutoff-(bp.stop or bp.tick))*1e6/c.freq
    if not c.healthy: reason="trace-incomplete"
    elif any(k.mapping==3 for k in skin): reason="mesh-conflict"
    elif not all(k.direct for k in skin): reason="no-hierarchy-bound"
    elif not all(k.full_pack for k in skin): reason="incomplete-pack"
    elif first<=start or cutoff<=start: reason="batch-before-Biped"
    elif any(k.returned>=p.tick for k in skin for p in c.frames.get(bp.frame+1,[])[:1]): reason="skin-in-next-frame"
    else: reason=""
    if reason:
        values["window_issue"]=reason
        return values
    # A worker may enter the matrix consumer after an earlier hierarchy read.
    # Compare only stages strictly before the earliest matching batch.
    names=Counter(p.name for p in pts)
    valid,ready,confirmed,failures=[],[],[],[]
    for p in pts:
        if not bp.seq<=p.seq or p.tick>first: continue
        fail=""
        if not p.valid: fail=p.issue
        elif names[p.name]!=1 and p.name not in (R,A): fail="repeated"
        elif p.name in (R,A) and p is not cameras[0]: fail="other-camera"
        elif p.stop>=cutoff: fail="batch-started"
        elif not p.basis or p.basis[1][1:]!=p.basis[0][:-1]: fail="disconnected"
        elif any(w.end>=p.tick for w in stores): fail="scene-store"
        elif any(w.end>=p.tick and w.mode=="direct" for w in writers): fail="direct-job"
        elif any(w.end>=p.tick and not w.verified for w in writers): fail="unresolved-job"
        elif any(w.end>=p.tick and w.issued for w in writers): fail="buffer-job"
        elif any(v.end>=p.tick for v in consumers): fail="buffer-consumed"
        elif any(q.seq>p.seq and q.tick<=last and
                 (not q.valid or q.basis!=p.basis or not delta(p,q).same) for q in pts):
            fail="intermediate-pose"
        else:
            for k in skin:
                d=skin_delta(c,p,k)
                if not d or set(d)!={1,2,3}: fail="missing-edges"; break
                if any(x>SKIN_POS or y>SKIN_DEG or z>SKIN_POS for x,y,z in d.values()):
                    fail="skin-change"; break
        if fail:
            failures.append((p.name,fail))
            continue
        valid.append(p)
        if not c.confirmed_at(p): continue
        confirmed.append(p)
        mapping=c.maps.get((p.gen,p.revision))
        if not mapping: continue
        mf,size,live,anc,length,ok,*slots=mapping
        if not ok or size!=length or not size or mf>p.frame or -2 in slots: continue
        if any(g==p.gen and p.tick<tick<=last and edge=="enter"
               for f,g,j,name,edge,group,kind,tick,*_ in c.schedule): continue
        ready.append(p)
    values.update(clean_stages=",".join(p.name for p in valid),ready_stages=",".join(p.name for p in ready),
                  fence_stages=",".join(p.name for p in confirmed),
                  failed_stages=",".join(name+"/"+why for name,why in failures),
                  window_issue=next((why for name,why in failures if name==B),""))
    if valid: values["earliest"]=valid[0].name
    if ready: values["earliest_ready"]=ready[0].name
    if not valid: return values
    candidate=valid[0]
    after=max(max(k.returned for k in skin),values["last_camera"] or 0)
    for q in pts:
        if q.tick<=after or not q.valid or not q.name.startswith("Loop.") or names[q.name]!=1: continue
        if any(w.gen==q.gen and w.end>=candidate.tick and w.start<=q.stop for w in c.stores): break
        if any(w.mode=="direct" for w in c.writer_window(q.gen,candidate.tick,q.stop)): break
        if not delta(candidate,q).same or q.basis!=candidate.basis: break
        values["restore_candidate"]=q.name
        break
    nxt=c.frames.get(bp.frame+1,[])
    next_b=only(nxt,B)
    if next_b and not c.ordered(bp.frame+1) and (d:=delta(candidate,next_b)) is not None:
        values["next_animation"]="changed" if not d.local_ok else "same"
    return values


def solver_metrics(c,pts,skin):
    """Same-thread containment distinguishes a solver call from concurrent work."""
    out=dict(solver_present="",solver_mask="",solver_init="",solver_wpos="",solver_wrot="",
             limb_calls=0,limb_partial=0,limb_mask=0,limb_wpos="",limb_wrot="",limb_rot=0,
             biped_rot=0,biped_world_rot=0,biped_store=0,biped_angle="",fix_seen=0,fix_store=0,fix_rot=0,fix_angle="",
             phase_order="",first_skin_relation="",first_animator="",last_animator="")
    if not pts: return out
    f,g,tid=pts[0].frame,pts[0].gen,pts[0].tid
    if any((p.gen,p.tid)!=(g,tid) for p in pts) or c.bad_frames.get(f): return out
    a,b=only(pts,"BipedIK.before"),only(pts,B)
    if a and a.seq in c.solvers:
        out.update(zip(("solver_present","solver_mask","solver_init","solver_wpos","solver_wrot"),c.solvers[a.seq]))
    for left,right,kind in ((a,b,"biped"),(only(pts,"BipedIK.Fix.before"),only(pts,"BipedIK.Fix.after"),"fix")):
        if not left or not right or left.seq>=right.seq: continue
        lo,hi=left.stop or left.tick,right.tick
        if kind=="fix": out["fix_seen"]=1
        if (d:=delta(left,right)) is not None: out[kind+"_angle"]=d.deg
        stores=[w for w in c.stores if (w.gen,w.tid)==(g,tid) and lo<=w.start<=w.end<=hi]
        for w in stores:
            out[kind+"_store"]|=w.mask
            if w.channels&2:
                out[kind+"_rot"]|=w.mask
                if kind=="biped" and w.world: out["biped_world_rot"]|=w.mask
        if kind!="biped": continue
        for cf,cg,ct,x,y,mask,init,pos,rot in c.limbs:
            if (cf,cg,ct)!=(f,g,tid) or not lo<=x<=y<=hi: continue
            out["limb_mask"]|=mask
            if mask!=14:
                out["limb_partial"]+=1
                continue
            out["limb_calls"]+=1
            out["limb_wpos"],out["limb_wrot"]=pos,rot
            for w in stores:
                if x<=w.start<=w.end<=y and w.channels&2: out["limb_rot"]|=w.mask
    # Only the first occurrence per event is grouped. The full intervals,
    # including extra cameras and jobs on workers, remain in the source log.
    names={"BipedIK.Fix.after":"Fix.out",PRE:"SMC.in",POST:"SMC.out","SMC.CompleteJob.after":"Complete.out",
           "BipedIK.before":"Biped.in",B:"Biped.out",R:"SRP.in",A:"SRP.out"}
    events=[(p.tick,names[p.name]) for p in pts if p.name in names]
    for cf,cg,_,_,x,y,name,arg in c.natives:
        if (cf,cg)!=(f,g): continue
        if name=="Animator.Stage": events.append((x,"stage"+str(arg)))
        if name=="Animator.Evaluate":
            events.extend(((x,"Animator.in"),(y,"Animator.out")))
            out["first_animator"]=min(x,out["first_animator"] or x)
            out["last_animator"]=max(y,out["last_animator"] or y)
        if name in ("Animator.MorphStream","Animator.MorphScene"): events.append((x,name.split(".")[1]))
    for w in c.writers:
        if (w.frame,w.gen)==(f,g): events.extend(((w.start,w.mode+".in"),(w.end,w.mode+".out")))
    if skin:
        events.append((min(k.tick for k in skin),"matrix"))
        starts=[k.began for k in skin if k.began]
        if starts:
            first=min(starts)
            events.append((first,"batch"))
            if a and b and (r:=next((p for p in pts if p.name==R),None)):
                out["first_skin_relation"]=("pre-IK" if first<=a.tick else "in-IK" if first<=b.tick
                                            else "before-SRP" if first<r.tick else "at/after-SRP")
    out["phase_order"]=" > ".join(dict.fromkeys(name for _,name in sorted(events)))
    return out


def preview_metrics(c,f):
    result=dict(preview_at="",preview_weight="",preview_clamped="",preview_issue="",preview_base_error="",
                preview_fk_error="",preview_target_error="",preview_angle="",preview_offset="")
    if f not in c.previews: return result
    p,ok,wt,clamped,qu,ql,raw=c.previews[f]
    result.update(preview_at=p.name,preview_weight=wt,preview_clamped=clamped)
    if not ok: result["preview_issue"]="solve-failed"; return result
    if not p.valid or not p.parent_basis or f not in c.goals:
        result["preview_issue"]="missing-basis/goal"
        return result
    _,target,reachable,predicted=c.goals[f]
    u,l,h=(p.pose[k] for k in ARM[1:])
    if not u[3] or not l[3] or p.basis[0][1:3]!=p.basis[1][2:]:
        result["preview_issue"]="missing-scale/parent"
        return result
    # Recompose from the logged angles and local translations. Do not reuse
    # the probe's reported FK error, including when weight is exactly zero.
    parent=np.asarray(p.parent_basis).reshape(3,3,order="F")
    def fk(a,b):
        upper=parent @ rotmatrix(a) @ np.diag(u[3])
        elbow=upper @ l[0]
        return elbow,elbow+upper @ rotmatrix(b) @ np.diag(l[3]) @ h[0]
    elbow,original=fk(u[1],l[1])
    _,hand=fk(qu,ql)
    norm=np.linalg.norm
    base=max(norm(elbow-np.subtract(l[2],u[2])),norm(original-np.subtract(h[2],u[2])))
    divergence=norm(hand-predicted)
    miss=norm(hand-reachable)
    deg=max(angle(qu,u[1]),angle(ql,l[1]))
    offset=norm(hand-original)
    result.update(preview_base_error=base,preview_fk_error=divergence,preview_target_error=miss,
                  preview_angle=deg,preview_offset=offset)
    if base>WORLD_EPS: result["preview_issue"]="world-inconsistent"
    elif wt==0 and (deg>DEG_EPS or offset>LOCAL_EPS): result["preview_issue"]="residual"
    elif divergence>LOCAL_EPS or abs(raw[2]-offset)>LOCAL_EPS: result["preview_issue"]="forward-mismatch"
    elif wt==1 and (miss>LOCAL_EPS or (not clamped and norm(hand-target)>LOCAL_EPS)):
        result["preview_issue"]="reach-mismatch"
    return result


def render_evidence(c,pts,bp,skin,row):
    """Compare actual renderer inputs and camera exits independently of entry readability."""
    cameras=[q for q in pts if q.name==A]
    after=[delta(bp,q) for q in cameras]
    if after and all(after):
        row.update(return_compared=1,return_equal=int(all(d.same and q.basis==bp.basis
                   for d,q in zip(after,cameras))),return_angle=max(d.deg for d in after),
                   return_distance=max(d.world for d in after))
    if not skin or not bp.valid: return
    next_pts=c.frames.get(bp.frame+1,[])
    errors=[]
    complete=True
    for k in skin:
        d=skin_delta(c,bp,k)
        if (not d or k.mapping==3 or (bp.stop or bp.tick)>=k.tick
                or (next_pts and k.tick>=next_pts[0].tick)):
            complete=False
            continue
        if set(d)!={1,2,3}: complete=False
        errors.extend(d.values())
    if errors:
        row.update(skin_edges=len(errors),skin_angle=max(d[1] for d in errors),
                skin_position=max(d[0] for d in errors),skin_scale=max(d[2] for d in errors))
        row["skin_pass"]=int(complete and all(x<=SKIN_POS and y<=SKIN_DEG and z<=SKIN_POS for x,y,z in errors))
    row["returned_before_exit"]=int(bool(cameras) and all(0<k.returned<cameras[0].tick for k in skin))


def disjoint_window(c,pts,bp,skin,row,overlay=None):
    """An indirect, retrospective result. Busy samples remain unobserved.

    Check a distinct case from confirmed_at: the published cross-frame SMC
    write set excludes the entire arm and its ancestors. Do not infer that
    a job has finished, or that a future write is safe.
    """
    if not c.healthy or len(c.obs)<51 or len(c.rows["loop-binding"])!=8: return "coverage"
    if not bp.valid or not bp.basis or bp.basis[1][1:]!=bp.basis[0][:-1]: return "baseline"
    f,g,j=bp.frame,bp.gen,bp.run
    post,dispatch,finish=[only(pts,s) for s in (POST,"Loop.UpdateAllRenderers.before","Loop.FinishFrameRendering.after")]
    if (not post or not dispatch or not finish or not dispatch.valid or not finish.valid or
            not post.stop<bp.tick<dispatch.tick<row["first_camera"]<=row["last_camera"]<finish.tick):
        return "boundaries"
    interval=[p for p in pts if bp.seq<=p.seq<=finish.seq]
    loops=[p.name for p in interval if p.name.startswith(("HG.","Loop."))]
    expected=[name+"."+side for name in ("HG.PostLateUpdate","HG.PipelineUpdate","Loop.UpdateAllRenderers",
              "Loop.UpdateAllSkinnedMeshes","Loop.FinishFrameRendering") for side in ("before","after")]
    if loops!=expected or any(u.seq+1!=v.seq or u.stop>v.tick for u,v in zip(interval,interval[1:])):
        return "loop-sequence"
    if not row["skin_pass"] or not all(k.direct and k.full_pack and k.mapping==2 for k in skin):
        return "matrices"
    if not row["returned_before_exit"] or not row["return_equal"]: return "camera-return"
    if dispatch.stop>=row["first_batch"]: return "batch-started"
    pub=c.pubs.get((g,j))
    master=c.master.get((g,j))
    if (not j or not pub or not master or (pub.frame,pub.tid)!=(f,bp.tid)
            or master[:5]!=(f,1,pub.group,pub.kind,1)
            or not master[5]<=pub.tick<=post.stop or not pub.group): return "master"
    mapping=c.maps.get((g,bp.revision))
    if not mapping: return "mapping"
    mf,size,live,anc,length,ok,*slots=mapping
    if mf>f or not ok or not 0<size==live==length or anc or slots!=[-1]*4: return "write-set"
    flags=[r[7] for r in c.rows["anim-flags"] if len(r)==10 and r[2:5]==[str(f),str(g),str(j)]]
    if flags!=["1"]: return "binding"
    reads=[v for v in c.readers.values() if v.frame==f and v.gen==g]
    if (len(reads)!=1 or reads[0].mode!="Animator.MorphStream" or reads[0].end>=bp.tick
            or reads[0].count!=size or reads[0].mapped or reads[0].selected or reads[0].duplicate):
        return "stream"
    if any(pub.tick<p.tick<=finish.stop for p in c.pubs.values()): return "republished"
    if any(pub.tick<tick<=finish.stop and edge=="enter"
           for _,gen,_,_,edge,_,_,tick,*_ in c.schedule if gen==g): return "rescheduled"
    if not overlay and any(w.gen==g and w.end>=bp.tick and w.start<=finish.stop for w in c.stores): return "scene-store"
    if c.writer_window(g,bp.tick,finish.stop): return "writer"
    good=[]
    for q in interval:
        if q.run!=j or q.revision!=bp.revision or not q.tick<=q.start<=q.stop: return "revision/time"
        if not q.valid:
            if q.note!="hierarchy-busy" or q.seq not in c.busy: return "missing-pose"
            if c.busy[q.seq]==(pub.group,pub.kind): return "shared-dependency"
            continue
        d=delta(overlay if overlay and q.seq>=overlay.seq else bp,q)
        if q.basis!=bp.basis or not d or not d.same: return "pose-change"
        if q.seq<=dispatch.seq and q.stop<row["first_batch"] and only(pts,q.name) is q:
            good.append(q)
    if not good or good[0] is not bp or good[-1] is not dispatch: return "interval"
    row.update(disjoint_stages=",".join(p.name for p in good),earliest_disjoint=good[0].name,
               last_disjoint=good[-1].name,restore_after_pack=finish.name,
               dispatch_lead_us=(row["first_batch"]-dispatch.stop)*1e6/c.freq,
               restore_lag_us=(finish.tick-max(k.returned for k in skin))*1e6/c.freq)
    return ""


def verify_overlay(c,pts,bp,skin,row):
    f=bp.frame
    if f not in c.ik_apply or f not in c.ik_undo: return "missing-operation"
    a,b=c.ik_apply[f],c.ik_undo[f]
    if a[5] or b[5] or b[4] or not a[4] or a[:2]!=b[:2] or a[0]!=bp.gen: return "operation"
    row.update(ik_weight=a[6],ik_mask=a[4],ik_lease_generation=a[1])
    before,actual,finish,restored,last=[only(pts,n) for n in ("Loop.UpdateAllRenderers.before","IK.Applied",
                    "Loop.FinishFrameRendering.after","IK.Restored","Loop.FrameComplete.after")]
    if not all(p and p.valid and p.basis==bp.basis for p in (bp,before,actual,finish,restored,last)): return "snapshot"
    if (not skin or not row["first_batch"] or not bp.stop<before.tick<=before.stop<=a[2]<=a[3]<=actual.tick
            or not actual.stop<row["first_batch"] or not row["last_camera"]<finish.tick<=finish.stop<=b[2]<=b[3]
            or not b[3]<=restored.tick<=restored.stop<last.tick): return "stage-order"
    if not delta(bp,before).same: return "baseline"
    if a[4] & ~6: return "unexpected-mask"
    for i,role in enumerate(ARM):
        pos,q,world,scale=bp.pose[role]
        op,oq,ow,os=actual.pose[role]
        goal=a[6+i] if i in (1,2) else q
        if (not scale or not os or math.dist(pos,op)>LOCAL_EPS or math.dist(scale,os)>LOCAL_EPS or
                angle(oq,goal)>0.001 or (i<2 and math.dist(ow,world)>WORLD_EPS)): return "unexpected-transform"
    row["ik_angle"]=delta(bp,actual).deg
    row["ik_motion"]=math.dist(bp.pose[ARM[3]][2],actual.pose[ARM[3]][2])
    if not actual.parent_basis: return "no-parent"
    u,l,h=(actual.pose[role] for role in ARM[1:])
    parent=np.array(actual.parent_basis).reshape(3,3,order="F")
    upper=parent @ rotmatrix(a[7]) @ np.diag(u[3])
    wrist=upper@(l[0]+rotmatrix(a[8])@np.diag(l[3])@h[0])
    row["ik_fk_error"]=math.dist(wrist,a[9])
    if row["ik_fk_error"]>LOCAL_EPS or math.dist(wrist,np.subtract(h[2],u[2]))>6.e-4: return "fk"
    writes=[w for w in c.stores if w.gen==bp.gen and w.end>=bp.tick and w.start<=last.stop]
    expected=[(phase,bit) for phase in (0,1) for bit in (2,4) if bit&a[4]]
    if len(writes)!=len(expected): return "store-count"
    for w,(phase,bit) in zip(sorted(writes,key=lambda w:w.start),expected):
        record,target=(b,bp) if phase else (a,actual)
        q=target.pose[ARM[1 if bit==2 else 2]][1]
        if (w.frame!=f or w.tid!=bp.tid or w.run!=bp.run or w.mask!=bit or w.channels!=2 or
                w.source!="Transform.localRotation" or w.changed!=1 or not record[2]<=w.start<=w.end<=record[3]
                or angle(w.q,q)>.001): return "store"
    evidence=row.copy()
    evidence.update(skin_pass=0,skin_edges=0,return_equal=0)
    render_evidence(c,pts,actual,skin,evidence)
    row.update(ik_meshes=len(skin),ik_matrix_edges=evidence["skin_edges"],ik_matrix_ok=evidence["skin_pass"],
               ik_return_ok=evidence["return_equal"],ik_matrix_angle=evidence["skin_angle"])
    issue=disjoint_window(c,pts,bp,skin,evidence,actual)
    if issue: return "overlay-"+issue
    restored_points=[q for q in pts if q.seq>=restored.seq]
    if any(not q.valid or q.basis!=bp.basis or not delta(bp,q).same for q in restored_points): return "restore"
    # At the ends of a fade a real angular change can fall inside the usual
    # 0.05 degree palette tolerance. Require evidence on each *written* joint
    # of each mesh, and on both sides of the conditional restore.
    shifts={i:angle(bp.pose[ARM[i]][1],actual.pose[ARM[i]][1]) for i in (1,2) if a[4] & (1<<i)}
    if not shifts or min(shifts.values())<.0001: return "indistinct-rotation"
    row["ik_min_change"]=min(shifts.values())
    errors=[]
    for k in skin:
        d=skin_delta(c,actual,k)
        if not d or not shifts.keys()<=d.keys(): return "missing-edge"
        errors.extend(d[i][1]/turn for i,turn in shifts.items())
    row["ik_matrix_fraction"]=max(errors)
    if max(errors)>.2:
        row["ik_matrix_ok"]=0
        return "indistinct-matrix"
    def matches(expected,observations):
        return all(angle(p.pose[ARM[i]][1],expected.pose[ARM[i]][1])<=turn*.2
                   for p in observations for i,turn in shifts.items())
    if not matches(actual,[p for p in pts if p.name==A]+[finish]):
        row["ik_return_ok"]=0
        return "indistinct-camera"
    if not matches(bp,[before,*restored_points]): return "indistinct-baseline"
    row["ik_restore_ok"]=1
    row["ik_restored_angle"]=delta(bp,restored).deg
    row["ik_verified"]=1
    return ""


def camera_metrics(c,f):
    pts=c.frames[f]
    bp=only(pts,B)
    cameras=[p for p in pts if p.name in (R,A)]
    row=dict(frame=f,generation=pts[0].gen if pts else "", cameras=sum(p.name==R for p in cameras),
             order="",issue="",compared=0,local_equal=0,world_equal=0,max_angle="",local_distance="",
             world_distance="",scale_distance="",worst="",fence_by_biped=0,fence_by_srp=0,
             direct_mask=0,buffer_mask=0,unresolved_writer=0,scene_mask=0,scene_changed=0,post_biped_callers="",
             skin_count=0,skin_edges=0,skin_pass=0,return_compared=0,return_equal=0,
             return_angle="",return_distance="",returned_before_exit=0,disjoint_stages="",
             earliest_disjoint="",last_disjoint="",restore_after_pack="",disjoint_issue="",
             dispatch_lead_us="",restore_lag_us="",busy_stages="",
             skin_angle="",skin_position="",skin_scale="",stable_interval=0)
    row["order"]=c.ordered(f)
    row.update(ik_attempt=int(f in c.ik_apply or f in c.ik_undo),ik_verified=0,ik_issue="",ik_weight="",
               ik_mask=0,ik_lease_generation="",ik_angle="",ik_motion="",ik_fk_error="",ik_meshes=0,
               ik_matrix_edges=0,ik_matrix_ok=0,ik_return_ok=0,ik_matrix_angle="",ik_restore_ok=0,
               ik_restored_angle="",ik_min_change="",ik_matrix_fraction="",
               trial_frame=c.trial_frames.get(f,("",))[-1])
    skin=[s for s in c.skins if bp and s.gen==bp.gen and s.frame==f]
    row.update(solver_metrics(c,pts,skin))
    row.update(preview_metrics(c,f))
    row.update(window_evidence(c,pts,None if row["order"] else bp,skin))
    row["skin_count"]=len(skin)
    row["busy_stages"]=",".join(p.name for p in pts if p.note=="hierarchy-busy" and p.seq in c.busy)
    if row["order"]:
        row["issue"]=row["order"]
        if row["ik_attempt"]: row["ik_issue"]=row["order"]
        return row
    row["fence_by_biped"]=int(c.confirmed_at(bp))
    row["fence_by_srp"]=int(c.confirmed_at(cameras[0]))
    start=bp.start or bp.tick
    last=cameras[-1].stop or cameras[-1].tick
    for w in c.writer_window(bp.gen,start,last):
        if not w.verified: row["unresolved_writer"]+=1
        row["direct_mask" if w.mode=="direct" else "buffer_mask"]|=w.issued
    sources=set()
    for w in c.stores:
        if w.gen!=bp.gen or w.start>last or w.end<start: continue
        row["scene_mask"]|=w.mask
        if w.changed==1: row["scene_changed"]|=w.mask
        sources.add(f"{w.source}/{w.caller:x}")
    row["post_biped_callers"]=",".join(sorted(sources))
    render_evidence(c,pts,bp,skin,row)
    if skin: row["disjoint_issue"]=disjoint_window(c,pts,bp,skin,row)
    if row["ik_attempt"]:
        row["ik_issue"]=verify_overlay(c,pts,bp,skin,row)
    for p in [bp]+cameras:
        if p.issue:
            row["issue"]=p.name+"/"+p.issue
            return row
    diffs=[delta(bp,p) for p in cameras]
    worst=max(diffs,key=lambda d:max(d.pos/LOCAL_EPS,d.deg/DEG_EPS,d.world/WORLD_EPS,d.scale/LOCAL_EPS))
    row.update(compared=1,local_equal=int(all(d.local_ok for d in diffs)),world_equal=int(all(d.same for d in diffs)),
               max_angle=max(d.deg for d in diffs),local_distance=max(d.pos for d in diffs),
               world_distance=max(d.world for d in diffs),scale_distance=max(d.scale for d in diffs),worst=worst.bone)
    if not row["world_equal"]: row["issue"]="pose-change"
    window=[p for p in pts if bp.seq<p.seq<=cameras[-1].seq]
    row["stable_interval"]=int(all(p.valid and delta(bp,p).same for p in window))
    return row

def transitions(c):
    out=defaultdict(list)
    for f in sorted(c.frames):
        pts=c.frames[f]
        if c.bad_frames.get(f): continue
        for a,b in zip(pts,pts[1:]):
            if (d:=delta(a,b)) is not None and a.tick<b.tick:
                out[a.name,b.name].append(d)
        for x,y in [("BipedIK.before",B),("GameApp.Update.after",END),(END,PRE),
                    (POST,"BipedIK.before"),(B,"Loop.UpdateAllSkinnedMeshes.before"),(B,"Loop.FrameComplete.after")]:
            a,b=only(pts,x),only(pts,y)
            if (d:=delta(a,b)) is not None and a.tick<b.tick and a.seq+1!=b.seq:
                out[x,y].append(d)
        nxt=c.frames.get(f+1,[])
        if not nxt or c.bad_frames.get(f+1): continue
        for name in ("GameApp.Update.before",BEGIN,END,PRE,"BipedIK.before",B):
            a,b=only(pts,B),only(nxt,name)
            if (d:=delta(a,b)) is not None and a.tick<b.tick:
                out[B,"next "+name].append(d)
    return out


def summarize(c,rows,details=False):
    n=len(rows)
    valid=[r for r in rows if r["compared"]]
    add=[]
    line=add.append
    line(f"## {c.name} · {c.version}")
    line("")
    line(f"共 {n} 帧，{sum(not c.ordered(r['frame'],False) for r in rows)} 帧满足 BipedIK 与全部 SRP 回调的配对和顺序要求。"
         f"排除整帧中切人、跨线程及记录缺口后剩 {sum(not r['order'] for r in rows)} 帧。"
         f"可比较 {len(valid)} 帧，局部一致 {sum(r['local_equal'] for r in valid)} 帧，"
         f"连同世界位置一致 {sum(r['world_equal'] for r in valid)} 帧，中间各采样阶段都一致 {sum(r['stable_interval'] for r in valid)} 帧。"
         f"多个 SRP 循环 {sum(r['cameras']>1 for r in rows)} 帧。")
    line("")
    line(f"- 采集指纹 {c.digest}，启用代次 {c.epoch}，QPC 频率 {c.freq}。"
         f"观察点成功 {sum(x=='0' for x in c.obs.values())}/{len(c.obs)}，记录丢弃或未排空 {c.drops}，文本截断 {c.lost}。")
    if c.bad: line(f"- 不完整记录 {dict(c.bad)}")
    if c.bad_frames: line(f"- 不完整帧 {', '.join(map(str,sorted(c.bad_frames)[:20]))}")
    if c.rows["runtime"]: line("- Runtime " + " / ".join(c.rows["runtime"][0][3:]))
    if c.rows["trial-begin"]:
        line("- 拟验证模式 / 观察覆盖 / 游戏线程 / 方法表 / Runtime 结果 " + " / ".join(c.rows["trial-begin"][0][2:]))
        line("- 逐帧运行结果 " + str(dict(Counter(r["trial_frame"] for r in rows))))
    if c.version in ("0.0.13","0.0.14","0.0.15","0.0.16","0.0.17"):
        line(f"- 打包输入复核 {sum(r['pack_same'] for r in rows)} / {sum(r['skin_count'] for r in rows)} 个网格。"
             f"帧内唯一提交区间覆盖 {sum(r['submit_match'] for r in rows)} 个，"
             f"其中 {sum(r['submit_before_finish'] for r in rows)} 个提交调用早于 FinishFrameRendering 返回。")
        line("- 按帧检查提交范围 " + str(dict(Counter(r["submit_status"] for r in rows))) +
             "。区间覆盖反映引擎提交函数的参数，未读取显存或确认 GPU 绘制。")
        line(f"- 另有 {sum(r['between_updates'] for r in rows)} 个网格在 FrameComplete 返回采样结束后、"
             f"下一次 GameApp.Update 进入前才找到唯一覆盖范围。另有 {sum(r['submit_boundary'] for r in rows)} "
             "个网格在采样期间有交叠。两类均未并入帧内统计。")
        if c.ik_apply:
            line(f"- 已确认在局部旋转恢复完成后才发起的区间提交涉及 "
                 f"{sum(r['submit_after_undo'] for r in rows)} 个网格。")
    if c.ik_apply or c.ik_undo:
        actions=[r for r in rows if r["ik_attempt"]]
        line("")
        line("### 实际旋转写入与当帧回退")
        line("")
        line(f"发现 {len(actions)} 帧写入或恢复记录，逐项核对通过 {sum(r['ik_verified'] for r in actions)} 帧。"
             f"以叠加后姿态核对 {sum(r['ik_matrix_edges'] for r in actions)} 条父子边，"
             f"矩阵吻合 {sum(r['ik_matrix_ok'] for r in actions)} 帧，SRP 返回吻合 {sum(r['ik_return_ok'] for r in actions)} 帧，"
             f"帧末回到当帧基线 {sum(r['ik_restore_ok'] for r in actions)} 帧。")
        line("下文常规时序的对照组仍取 BipedIK 返回原姿态。发生叠加的帧预期会产生差异。")
        issues=Counter(r["ik_issue"] for r in actions if r["ik_issue"])
        if issues: line(f"- 失败原因 {dict(issues)}。")
        for key,label in (("ik_motion","腕部位移"),("ik_angle","最大关节角度"),("ik_fk_error","腕部计算误差"),
                          ("ik_matrix_angle","蒙皮角差"),("ik_min_change","写入关节最小角移"),
                          ("ik_matrix_fraction","蒙皮角差与关节角移的最大比值"),("ik_restored_angle","恢复后角差")):
            values=[r[key] for r in actions if r[key]!=""]
            if values: line(f"- {label}的中位 / P95 / 最大值 {stats(values)}。")
    for r in c.rows["actor"]:
        name=r[8].rsplit("_",1)[0] if len(r)>8 else ""
        line(f"- 第 {r[2]} 代 {name}，{r[3]}，Animator / Avatar / 根节点 {' / '.join(r[5:8])}。")
    if c.rows["mesh-status"]: line("- 各代网格统计 " + "，".join("/".join(r[2:]) for r in c.rows["mesh-status"][:15]))
    for reason,num in Counter(r["issue"] for r in rows if r["issue"]).most_common():
        example=next(r for r in rows if r["issue"]==reason)
        line(f"- {reason} 共 {num} 帧，首例为 {example['frame']}。")
    line("- " + "，".join(f"{t} × {len(c.rows[t])}" for t in
         ("pose","fence-publish","fence-done","write-map","writes","writer","native","skin","skin-matrix"))+"。")
    line("")
    if valid:
        line("| 逐帧取所有相机与四根骨骼的最大差 | 中位数 / P95 / 最大值 |")
        line("| --- | --- |")
        for k,label in [("max_angle","局部旋转角度"),("local_distance","局部位置"),("world_distance","世界位置"),("scale_distance","局部缩放")]:
            line(f"| {label} | {stats([r[k] for r in valid])} |")
        line("")
    bad=[r for r in valid if not r["world_equal"]]
    for r in sorted(bad,key=lambda r:-r["max_angle"])[:5]:
        line(f"- 反例帧 {r['frame']}，第 {r['generation']} 代，{r['worst']}。最大旋转差 {r['max_angle']:.6g}°，"
             f"局部位置差 {r['local_distance']:.6g}，世界位置差 {r['world_distance']:.6g}。")
    gaps=[]
    for f,pts in c.frames.items():
        if c.ordered(f): continue
        a=only(pts,B)
        b=next(p for p in pts if p.name==R)
        gaps.append((b.tick-a.tick)*1000/c.freq)
    line(f"- BipedIK 返回至首次 SRP 入口耗时（毫秒） {stats(gaps)}，包含观察开销。")
    if c.solvers or c.limbs:
        line("")
        line("### 右手求解和复位")
        line("")
        ss=[r for r in rows if r["solver_present"]!=""]
        calls=[r for r in ss if r["limb_calls"]]
        counted=[r for r in calls if r["limb_calls"]==1]
        line(f"有效入口 {len(ss)} 帧，右手求解器已初始化 {sum(r['solver_init'] for r in ss)} 帧，"
             f"上臂、前臂、手三项全部匹配 {sum(r['solver_mask']==14 for r in ss)} 帧。"
             f"同线程在 BipedIK 内实际进入相符的 OnUpdate 共 {len(calls)} 帧，只有局部匹配的调用共 {sum(r['limb_partial'] for r in ss)} 次。")
        line(f"- 单次匹配调用入口位置权重 {stats([r['limb_wpos'] for r in counted])}，旋转权重 {stats([r['limb_wrot'] for r in counted])}。")
        for key,label in (("limb_rot","OnUpdate 内旋转"),("biped_world_rot","整个 BipedIK 内世界旋转"),
                          ("biped_rot","整个 BipedIK 内任意旋转"),("fix_rot","FixTransforms 内旋转"),("fix_store","FixTransforms 内全部通道")):
            samples=calls if key=="limb_rot" else [r for r in rows if r["fix_seen"]] if key.startswith("fix") else ss
            line(f"- {label}写入掩码与帧数 {dict(Counter(r[key] for r in samples))}。")
        line("权重、同线程调用、赋值路径及前后姿态变化分别统计。只计成对的复位回调，掩码为 0 表示未捕获对应赋值。")
    if c.modern:
        seq=Counter(r["phase_order"] for r in rows if not r["order"] and r["phase_order"])
        line("")
        line("### 实际边界顺序")
        line("")
        line("按 QPC 排列同代事件的首次出现。异步执行可能重叠，顺序不代表依赖或作业完成。")
        for order,count in seq.most_common(5):
            line(f"- {count} 帧，`{order}`。")
        line(f"- 最早的目标蒙皮批次相对主线程的位置 {dict(Counter(r['first_skin_relation'] for r in rows if not r['order'] and r['first_skin_relation']))}。")
    line("")
    line("### 同组自然完成与后续写入")
    line("")
    if c.pubs:
        line(f"观测到 {len(c.pubs)} 次发布，{sum(any(not t[1] for t in v.completions) for v in c.pubs.values())} 次有同帧完成返回，"
             f"{sum(bool(v.completions) and all(t[1] for t in v.completions) for v in c.pubs.values())} 次仅有跨帧记录。"
             f"在 BipedIK 返回前可确认 {sum(r['fence_by_biped'] for r in rows)} 帧，首次 SRP 入口前可确认 {sum(r['fence_by_srp'] for r in rows)} 帧。")
        line(f"完成调用分组 {dict(c.fences)}。内外层调用按发布编号去重。")
    else:
        line("没有含完整作业身份的发布记录，无法按组判定同帧完成。")
    if c.rows["master-job"]:
        counts=Counter("/".join(r[4:7]) for r in c.rows["master-job"])
        line("主句柄观测 " + "，".join(f"{k} × {v}" for k,v in counts.items())+"。")
    if c.schedule:
        line("调度返回 " + str(dict(Counter(r[3] for r in c.schedule if r[4]=="return")))+"。")
        checked=[r for r in rows if r.get("job_chain")=="ok"]
        line(f"逐次核对输入依赖与返回组、嵌套调用、发布句柄后，串联调度通过 {len(checked)}/{n} 帧。"
             f"（总节点，Morph 序号，Apply 序号，0 表示未调度）"
             f"{dict(Counter((r['job_count'],r['morph_index'],r['apply_index']) for r in checked))}。")
        prior=[r for r in rows if r.get("prior_publish")!=""]
        line(f"前一帧发布组与下一帧 CompleteJob 入口一致 {sum(r['prior_publish'] for r in prior)}/{len(prior)} 对。")
        timed=[r for r in rows if r.get("evaluation_flow")=="ok"]
        if timed:
            line(f"Stage 1、Stage 2、流式处理与批量写入同线程且位于 Evaluate 内，之后进入 LateUpdate 和 SMC，共 {len(timed)} 帧。"
                 f"Evaluate 在主线程 {sum(r['main_eval'] for r in timed)} 帧，Stage 0 与 Evaluate 线程不同 "
                 f"{sum(r['separate_stage0'] for r in timed)} 帧。流式返回至 CompleteJob 入口的中位 / P95 / 最大间隔"
                 f"（微秒）{stats([r['stream_to_complete_us'] for r in timed])}。")
        edges=Counter()
        for key,pub in c.pubs.items():
            matches=tuple(t[3] for t in c.schedule if t[1:3]==key and t[4]=="return" and
                          t[5:7]==(pub.group,pub.kind) and t[7]<=pub.tick)
            edges[" → ".join(matches) or "未匹配"]+=1
        line(f"与发布的组号和类型均相同的调度返回 {dict(edges)}。")
    if c.busy:
        same=0
        for seq,job in c.busy.items():
            p=c.points[seq]
            pub=c.pubs.get((p.gen,p.run))
            if pub and pub.tick<=p.tick and job==(pub.group,pub.kind): same+=1
        line(f"层级忙 {len(c.busy)} 次，依赖组和类型与当次已发布 SMC 主句柄一致 {same} 次。")
    if c.maps:
        seen=set()
        for (g,rev),(f,size,valid_count,anc,length,ok,*slots) in c.maps.items():
            key=(g,size,valid_count,anc,length,ok,*slots)
            if key in seen: continue
            seen.add(key)
            line(f"- 第 {g} 代映射 {rev}，有效对象 {valid_count}/{size}，其他上游骨 {anc}，姿态数组 {length}，"
                 f"数组核对 {ok}，锁骨至手的 SMC 槽 {slots}。")
    for mode in ("direct","buffer"):
        w=[w for w in c.writers if w.mode==mode]
        before=[t for t in w if (t.gen,t.run) in c.pubs and t.end<c.pubs[t.gen,t.run].tick]
        line(f"- {mode} 记录 {len(w)} 条，发布前已返回 {len(before)} 条，映射掩码 {dict(Counter(t.slots for t in w))}，"
             f"写入掩码 {dict(Counter(t.issued for t in w if t.issued))}。")
        late=[r for r in rows if r[mode+"_mask"]]
        if late: line(f"- BipedIK 之后至最后 SRP 返回区间与 {mode} 写入调用重叠 {len(late)} 帧，首例 {late[0]['frame']}。")
    unknown=[r for r in rows if r["unresolved_writer"]]
    if unknown: line(f"- 后段存在未能逐骨确认的作业 {len(unknown)} 帧，首例 {unknown[0]['frame']}。")
    if c.rows["control-list"]:
        line("")
        line("### 非右臂对照")
        line("")
        line(f"读取 {len(c.rows['control-list'])} 组动画流列表，标志 4 共 {sum(r['control_flags4'] or 0 for r in rows)} 个。"
             f"抽样 {len(c.controls)} 个，混合和回填旋转同时相符 {sum(r['control_blend'] for r in rows)} 个，"
             f"其中姿态变化超过 0.01° 的有 {sum(r['control_changed'] for r in rows)} 个。")
        partial=sum(r["control_payload"]-r["control_previous"] for r in rows)
        if partial:
            line(f"另有 {partial} 个输入与前一帧 Apply 及自然完成后的 TRS 相符，但缺少有效的原流与输出对照。"
                 "这些样本单列，不用于推断混合结果。")
        line(f"与前一帧 Apply 的调度、数组、权重及游戏完成后回填的姿态相符 {sum(r['control_previous'] for r in rows)} 个。"
             f"其中相邻两次输入角差超过 0.01° 的有 {sum(r['control_distinct'] for r in rows)} 个。"
             "只能确认数值和调用顺序，不能由此推断作业精确结束时间或右臂覆盖。")
        line(f"对照权重能同时排除当帧、前两帧 Apply 的有 {sum(r['weight_witness']>0 for r in rows)} 帧，"
             f"共 {sum(r['weight_witness'] for r in rows)} 个槽位。替换为当帧权重会使重算角差超过 0.01° 的有 "
             f"{sum(r['blend_witness'] for r in rows)} 个。")
        issues=Counter(r["issue"] for r in c.controls if r["issue"])
        if issues: line(f"未对应的原因 {dict(issues)}。")
    if c.readers or c.rows["buffer-output"]:
        observations=list(links(c))
        matched=[r for r in observations if r["matched"]]
        line("")
        line("### Morph 缓冲到 Animator")
        line("")
        line(f"生产侧有 {len(c.rows['buffer-output'])} 次返回，{sum(w.checked.bit_count() for w in c.outputs.values())} "
             f"个逐骨输出的转换值、旋转、权重和标志 4 均已核对。消费侧观测 {len(c.readers)} 次调用，"
             f"其中有 {len(observations)} 个右臂标志 4 样本，能与上一写入逐值配对 {len(matched)} 个。")
        line("按同代、同一组数组、相同输入槽与压缩槽匹配，排除重叠、重复消费及新调度。"
             "帧差取消费帧减去 Apply 入口帧，独立于事件排空时刻。相同值重复写入的因果关系仍有歧义。")
        line(f"- 按路径和帧差分组 {dict(Counter((r['stage'],r['lag']) for r in matched))}。")
        line(f"- 按骨骼分组 {dict(Counter(r['role'] for r in matched))}。消费前已见自然返回 {sum(r['natural_return'] for r in matched)} 个。")
        line(f"- 生产返回至消费入口微秒差 {stats([r['gap_us'] for r in matched])}。"
             f"按权重重算归一化线性混合后的角差 {stats([r['nlerp_deg'] for r in matched if r['nlerp_deg']!=''])}°。")
        line(f"- 流式分支原旋转与回填旋转角差 {stats([r['feedback_deg'] for r in matched if r['feedback_deg']!=''])}°，"
             f"场景分支实际对应的同线程 TRS 调用 {sum(r['scene_store'] for r in matched)} 次。")
        reasons=Counter(r["reason"] for r in observations if r["reason"])
        if reasons: line(f"- 无法归属的原因 {dict(reasons)}。")
    if c.stores:
        line("")
        line("### 原生层级写入")
        line("")
        line("返回值为假仍计作写入。批量路径返回后只确认覆盖范围，没有逐骨变化标志。")
        line("")
        line("| 来源 | 调用数 | 同值 | 有变化 | BipedIK 之后至 SRP 末尾重叠 | 掩码 |")
        line("| --- | ---: | ---: | ---: | ---: | --- |")
        for key,n in Counter(w.source for w in c.stores).most_common():
            group=[w for w in c.stores if w.source==key]
            affected=[r for r in rows if key+"/" in r["post_biped_callers"]]
            line(f"| {key} | {n} | {sum(w.changed==0 for w in group)} | {sum(w.changed==1 for w in group)} | "
                 f"{len(affected)} 帧 | {dict(Counter(w.mask for w in group))} |")
        for r in [x for x in rows if x["scene_mask"]][:4]:
            line(f"- 帧 {r['frame']}，后段原生写入掩码 {r['scene_mask']}，来源 {r['post_biped_callers']}。")
    if c.rows["preview"]:
        checked=[r for r in rows if r["preview_fk_error"]!=""]
        full=[r for r in checked if r["preview_weight"]==1]
        zero=[r for r in checked if r["preview_weight"]==0]
        line("")
        line(f"四元数独立重算通过 {sum(not r['preview_issue'] for r in checked)}/{len(c.rows['preview'])}，"
             f"肘腕基线误差 {stats([r['preview_base_error'] for r in checked])}，"
             f"与 C++ 预测腕位置的误差 {stats([r['preview_fk_error'] for r in checked])}。"
             f"满权重 {len(full)} 份，可达目标误差 {stats([r['preview_target_error'] for r in full])}。"
             f"零权重 {len(zero)} 份，最大关节角偏差的分位数 {stats([r['preview_angle'] for r in zero])}°。这些都未写入游戏。")
        reasons=Counter(r["preview_issue"] for r in rows if r["preview_issue"])
        if reasons: line(f"- 预演未通过的原因 {dict(reasons)}。")
    if c.natives:
        line("")
        line("### 目标 Animator 与蒙皮")
        line("")
        for (name,arg),count in Counter((t[6],t[7]) for t in c.natives).items():
            trials=[t for t in c.natives if t[6:]==(name,arg)]
            inside=pre=post=0
            for f,g,j,tid,begin,end,*_ in trials:
                pts=c.frames.get(f,[])
                b=only(pts,B)
                entry,exit_=only(pts,BEGIN),only(pts,END)
                if b and end<b.tick: pre+=1
                if b and begin>b.tick: post+=1
                if entry and exit_ and entry.tick<begin<=end<exit_.tick: inside+=1
            line(f"- {name}({arg}) × {count}，在 Director 期间 {inside}，在 BipedIK 返回前 / 后 {pre} / {post}。")
    skin=[r for r in rows if r["skin_edges"]]
    line("")
    line(f"目标蒙皮矩阵 {len(c.skins)} 组，有直接父子相对矩阵可比较 {len(skin)} 帧，"
         f"三条边在全部采样网格上均满足误差限制 {sum(r['skin_pass'] for r in skin)} 帧。")
    if skin:
        line(f"合计比较 {sum(r['skin_edges'] for r in skin)} 条边。角度误差 {stats([r['skin_angle'] for r in skin])}，"
             f"位置误差 {stats([r['skin_position'] for r in skin])}，缩放误差 {stats([r['skin_scale'] for r in skin])}。")
        line(f"独立核对 SRP 返回时的四骨，{sum(r['return_compared'] for r in rows)} 帧可读，"
             f"其中 {sum(r['return_equal'] for r in rows)} 帧与 BipedIK 返回时一致。"
             f"已采批次都早于第一次 SRP 返回的有 {sum(r['returned_before_exit'] for r in rows)} 帧。")
    if c.skins:
        line("矩阵入口的调用来源 " + str(dict(Counter(t.caller for t in c.skins)))+"。")
        line(f"按层级作业索引独立定位 {sum(s.direct for s in c.skins)} 组，"
             f"与网格列表吻合 {sum(s.mapping==2 for s in c.skins)} 组，冲突 {sum(s.mapping==3 for s in c.skins)} 组。"
             f"四骨都经 3×4 打包返回 {sum(s.full_pack for s in c.skins)} 组。")
        line("")
        line("### 从 BipedIK 到蒙皮作业")
        line("")
        usable=[r for r in rows if not r["order"]]
        line("比较只读窗口时，候选采样须早于首个匹配的层级作业入口。所有采样网格均须有四骨打包，"
             "全部直接父子边与当帧姿态相符，至最后一次输入之间不得观测到右臂写入或中间姿态改变。"
             "相同值覆盖也会排除候选。另列已见同组自然完成且映射有效的子集。两个条件都不能替代实际写入测试。")
        line("")
        def tallies(key):
            return str(dict(Counter(r[key] for r in usable if r[key]))) or "—"
        line(f"- 最早符合只读条件的阶段 {tallies('earliest')}。")
        line(f"- 另有同帧完成证据及有效映射 {tallies('earliest_ready')}。")
        line(f"- BipedIK 未满足条件的原因 {tallies('window_issue')}。")
        line(f"- 首个晚于所有已采蒙皮返回及 SRP 的同姿态恢复候选 {tallies('restore_candidate')}。")
        line(f"- 下一帧 BipedIK 原局部姿态相对本帧候选 {tallies('next_animation')}。这不能证明会覆盖自定义姿态。")
        gaps=[r["to_skin_us"] for r in usable if r["first_batch"] and r["to_skin_us"]!=""]
        line(f"- BipedIK 采样结束到首个批次入口的微秒差 {stats(gaps)}。")
        line("")
        line("### 跨帧 SMC 与右臂目标集不相交的独立核对")
        line("")
        line("要求同代主组、跨帧标志、完整目标集与上游排除、流式读取、已采网格的索引与矩阵、"
             "SRP 返回及渲染结束四骨均吻合。保留有依赖记录的忙区间为空白。"
             "不能排除其间的短暂变化，也不能推断作业已完成或已获写入许可。")
        line(f"- 最早与最晚的可读采样 {tallies('earliest_disjoint')} 和 {tallies('last_disjoint')}。"
             f"晚于已采批次和所有相机返回的恢复候选 {tallies('restore_after_pack')}。")
        line(f"- 各阶段通过帧数 {dict(Counter(x for r in usable for x in r['disjoint_stages'].split(',') if x))}。"
             f"未通过原因 {tallies('disjoint_issue')}。")
        for key,label in (("dispatch_lead_us","派发前采样到首个批次入口"),("restore_lag_us","末个批次返回到恢复候选")):
            v=[r[key] for r in usable if r[key]!=""]
            if v: line(f"- {label}的微秒差，最小 {min(v):.6g}，中位 / P95 / 最大 {stats(v)}。")
        line("")
        line("### 中间姿态全部可读的严格核对")
        line("")
        line("| 阶段 | 满足只读条件 | 已返回同组完成 | 还满足映射及无新调度 |")
        line("| --- | ---: | ---: | ---: |")
        groups=[Counter(x for r in usable for x in r[k].split(",") if x) for k in
                ("clean_stages","fence_stages","ready_stages")]
        for stage,count in groups[0].items():
            line(f"| {stage} | {count} | {groups[1][stage]} | {groups[2][stage]} |")
        line("")
        seen=set()
        for r in usable:
            why=r["window_issue"]
            if not why or why in seen: continue
            seen.add(why)
            line(f"- 帧 {r['frame']}，{why}，最后重叠写入 {r['last_writer'] or '未观测到'}，"
                 f"来源 {r['last_scene'] or '—'}，首个候选 {r['earliest'] or '未找到'}。")
    if not c.healthy:
        line("采集存在缺项或使用旧版格式，仅保留逐帧能直接验证的事实。")
    line("")
    line("### 关键阶段")
    line("")
    line("| 阶段 | 命中 | 四骨完整 | 缺失原因 |")
    line("| --- | ---: | ---: | --- |")
    for name in dict.fromkeys(p.name for p in c.points.values()):
        selected=[p for p in c.points.values() if p.name==name]
        missing=Counter(p.issue for p in selected if p.issue)
        line(f"| {name} | {len(selected)} | {sum(p.valid for p in selected)} | {dict(missing) if missing else '—'} |")
    line("")
    line("| 区间 | 可比 | 局部改变 | 最大骨角差的中位数 / P95 / 最大值 |")
    line("| --- | ---: | ---: | --- |")
    for (x,y),values in transitions(c).items():
        line(f"| {x} → {y} | {len(values)} | {sum(not v.local_ok for v in values)} | {stats([v.deg for v in values])} |")
    if details:
        line("")
        line("### 层级与原始时序")
        line("")
        line("~~~text")
        for key in ("tree-status","bone","human","map","stage"):
            for r in c.rows[key]: line("|".join(r))
        line("~~~")
    line("")
    return "\n".join(add)


def flow_metrics(c,rows):
    """Check the nested schedule by actual input/output identity, not job counts.
    The probe's run tag belongs to the latest observed SMC, not the producer."""
    jobs,pubs,entries,events,stores=(defaultdict(list) for _ in range(5))
    for r in c.schedule: jobs[r[0]].append(r)
    for r in c.pubs.values(): pubs[r.frame].append(r)
    for r in c.rows["master"]:
        if len(r)==11 and r[5]=="complete-in" and r[2].isdigit(): entries[int(r[2])].append(r)
    for r in c.natives: events[r[0]].append(r)
    for r in c.stores:
        if r.caller==0x3f09a4: stores[r.frame].append(r)
    for row in rows:
        f=row["frame"]
        row.update(job_chain="",job_count="",morph_index="",apply_index="",prior_publish="",
                   main_eval="",separate_stage0="",evaluation_flow="",stream_to_complete_us="")
        if not jobs[f]: continue
        row["job_chain"]="publication"
        if len(pubs[f])!=1 or row["order"]: continue
        pub=pubs[f][0]
        pts=c.frames[f]
        before=only(pts,"SMC.CompleteJob.before")
        after=only(pts,"SMC.CompleteJob.after")
        end=only(pts,POST)
        late=only(pts,"GameApp.LateUpdate.before")
        returned=only(pts,"GameApp.LateUpdate.after")
        if not all((before,after,end,late,returned)): continue
        if len(pubs[f-1])==1 and pubs[f-1][0].gen==pub.gen:
            prev=pubs[f-1][0]
            row["prior_publish"]=int(len(entries[f])==1 and entries[f][0][3:9]==
                [str(pub.gen),str(pub.run),"complete-in","1",str(prev.group),str(prev.kind)])
        row["evaluation_flow"]="incomplete"
        named={(v[6],v[7]):v for v in events[f] if v[1]==pub.gen}
        if len(stores[f])==1 and len(named)==len(events[f])==5:
            first,one,two=[named.get(("Animator.Stage",i)) for i in range(3)]
            ev=named.get(("Animator.Evaluate",0))
            stream=named.get(("Animator.MorphStream",0))
            fix=only(pts,"BipedIK.Fix.after")
            bulk=stores[f][0]
            if (all((first,one,two,ev,stream,fix)) and bulk.gen==pub.gen and bulk.mask==15 and
                {v[3] for v in (one,two,ev,stream)}=={bulk.tid} and
                fix.tick<first[4]<=first[5]<ev[4]<one[4]<=one[5]<two[4]<=two[5]<stream[4]<=stream[5]<
                bulk.start<=bulk.end<ev[5]<late.tick<before.tick):
                row.update(evaluation_flow="ok",main_eval=int(ev[3]==late.tid),
                           separate_stage0=int(first[3]!=ev[3]),stream_to_complete_us=(before.tick-stream[5])*1e6/c.freq)
        seq=jobs[f]
        if any(len(r)<11 or r[1:3]!=(pub.gen,pub.run) or not r[9] for r in seq): continue
        if not (after.tick<seq[0][7] and seq[-1][7]<end.tick<=pub.tick<returned.tick and
                all(a[7]<b[7] for a,b in zip(seq,seq[1:]))):
            row["job_chain"]="timing"
            continue
        row["job_chain"]="dependency"
        inner=[r for r in seq if r[3]=="CrossFrame"]
        starts,ends=inner[::2],inner[1::2]
        if (not starts or len(starts)!=len(ends) or starts[0][5:7]!=(0,0) or
            any(a[4]!="enter" or b[4]!="return" or not b[5] for a,b in zip(starts,ends)) or
            any(a[5:7]!=b[5:7] for a,b in zip(ends,starts[1:])) or
            len({b[5:7] for b in ends})!=len(ends) or ends[-1][5:7]!=(pub.group,pub.kind) or
            c.master.get((pub.gen,pub.run),())[2:4]!=(pub.group,pub.kind)): continue
        row["job_chain"]="wrappers"
        wrapped={}
        for name in ("Morph","Apply"):
            pair=[r for r in seq if r[3]==name]
            if not pair and name=="Apply":
                wrapped[name]=0
                continue
            if len(pair)!=2 or pair[0][4]!="enter" or pair[1][4]!="return": break
            left,right=pair
            matches=[i for i,(a,b) in enumerate(zip(starts,ends),1) if left[7]<a[7]<b[7]<right[7] and
                     left[5:7]==a[5:7] and right[5:7]==b[5:7]]
            if len(matches)!=1: break
            wrapped[name]=matches[0]
        if len(wrapped)==2 and all(r[3] in ("Morph","Apply","CrossFrame") for r in seq):
            row.update(job_chain="ok",job_count=len(ends),morph_index=wrapped["Morph"],apply_index=wrapped["Apply"])


def from_maya(degrees):
    """The observed GA 0BD69A54 fallback applies Z(-z) * Y(-y) * X(x)."""
    x,y,z = np.deg2rad(np.array(degrees)*[1,-1,-1])*.5
    cx,cy,cz,sx,sy,sz = math.cos(x),math.cos(y),math.cos(z),math.sin(x),math.sin(y),math.sin(z)
    return (cz*cy*sx-sz*sy*cx,cz*sy*cx+sz*cy*sx,sz*cy*cx-cz*sy*sx,cz*cy*cx+sz*sy*sx)


def control_metrics(c,rows):
    """Check non-arm stream samples against a preceding schedule and a later
    completed pose. No inference about the writer's actual execution time."""
    by_frame={r["frame"]:r for r in rows}
    for row in rows:
        row.update(control_flags4="",control_stream=0,control_blend=0,control_changed=0,
                   weight_witness=0,blend_witness=0,
                   control_payload=0,control_previous=0,control_distinct=0,control_issue="")
    if not c.rows["control-list"]: return []
    # Find unique, fully matched schedules. Repeated poses alone cannot
    # distinguish consecutive applications, but a rising/falling weight can.
    applications=defaultdict(list)
    for a in c.rows["control-apply"]:
        f,g,run,tick,key,rev,mode=map(int,a[2:9])
        row=by_frame.get(f,{})
        jobs=[j for j in c.schedule if j[:5]==(f,g,run,"Apply","enter")]
        if (row.get("job_chain")=="ok" and row.get("apply_index") and len(jobs)==1 and
            jobs[0][9]==1 and key and (tick,rev,mode)==(jobs[0][7],jobs[0][10],jobs[0][8])):
            applications[f,g,key,rev,mode].append((run,tick,float(a[9])))
    output=[]
    observed={}
    observations=defaultdict(list)
    for r in c.rows["control-stream"]:
        if len(r)==19: observations[tuple(map(int,r[2:6]))].append(r)
    streams=defaultdict(list)
    for v in c.readers.values():
        if v.mode=="Animator.MorphStream": streams[v.frame,v.gen,v.start,v.key].append(v)
    seen=set()
    for r in c.rows["control-list"]:
        f,g,tick,key=label=tuple(map(int,r[2:6]))
        row=by_frame.get(f)
        if not row: continue
        tags=tuple(map(int,r[7].split(",")))
        if (len(tags)!=8 or min(tags)<0 or sum(tags)!=int(r[6]) or len(streams[label])!=1 or
            label in seen or not key or sum(tags)>streams[label][0].count or
            len(observations[label])>min(tags[4],4)):
            row["control_issue"]="stream-list"
            continue
        seen.add(label)
        v=streams[label][0]
        row["control_flags4"]=tags[4]
        for item in observations[label]:
            src,j,avatar,order=map(int,item[6:10])
            weight=float(item[10])
            record=dict(frame=f,generation=g,buffer=key,source=src,ordinal=j,avatar=avatar,list=order,
                        weight=weight,reader_tick=tick,prior_deg="",blend_deg="",feedback_deg="",
                        pose_deg="",payload_match=0,previous_apply=0,changed_input="",weight_older="",weight_current="",
                        weight_unique=0,current_blend_deg="",issue="")
            output.append(record)
            row["control_stream"]+=1
            try:
                if (not 0<=j<v.count or not 0<=src<v.count or avatar<0 or order not in (1,2) or
                    item[11] not in ("0","1") or item[12]!="1" or not math.isfinite(weight) or
                    sum(int(b[7])==j for b in observations[label])!=1): raise ValueError()
                pos,scale=(floats(x,3) for x in item[13:15])
                q,prior,after,saved=(np.array(floats(x,4)) for x in item[15:])
                # Input and feedback live in the binding. The raw Animator
                # pose may be unavailable even though both arrays were read.
                # Never treat the default identity in this case as a sample.
                full=item[11]=="1"
                if any(abs(a@a-1)>.01 for a in ((q,saved,prior,after) if full else (q,saved))):
                    raise ValueError()
                if full:
                    mixed=prior*(1-weight)+q*weight*(1 if q@prior>=0 else -1)
                    n=np.linalg.norm(mixed)
                    if n<1.e-7: raise ValueError()
                    record.update(prior_deg=angle(prior,after),blend_deg=angle(mixed/n,after),
                                  feedback_deg=angle(prior,saved))
                    if record["blend_deg"]<=.01 and record["feedback_deg"]<=.01:
                        row["control_blend"]+=1
                        if record["prior_deg"]>.01: row["control_changed"]+=1
                index=(g,key,src,j,avatar)
                if index in observed and observed[index][0]==f-1:
                    record["changed_input"]=int(angle(observed[index][1],q)>.01)
                observed[index]=f,q
                previous=by_frame.get(f-1,{})
                def match():
                    if row["evaluation_flow"]!="ok" or previous.get("job_chain")!="ok" or row["prior_publish"]!=1:
                        return "missing-chain"
                    if not previous.get("apply_index"): return "no-prior-apply"
                    pub=c.pubs.get((g,v.run))
                    if not pub or pub.frame!=f-1 or not pub.tick<tick: return "publication"
                    entries=[a for a in c.rows["control-apply"] if tuple(map(int,a[2:5]))==(f-1,g,v.run)]
                    jobs=[a for a in c.schedule if a[:5]==(f-1,g,v.run,"Apply","enter")]
                    if len(entries)!=1 or len(jobs)!=1: return "apply"
                    a=entries[0]
                    if tuple(map(int,a[5:9]))!=(jobs[0][7],key,jobs[0][10],jobs[0][8]): return "binding"
                    if float(a[9])!=weight: return "weight"
                    poses=[p for p in c.rows["control-pose"] if tuple(map(int,p[2:8]))==(f,g,v.run,key,tick,pub.tick)
                           and int(p[9])==j]
                    if len(poses)!=1: return "no-unique-completed-pose"
                    p=poses[0]
                    natural=[d for d in pub.completions if d[2]=="SMC.CompleteJob" and d[1]]
                    stage=only(c.frames[f],"SMC.CompleteJob.after")
                    if (len(natural)!=1 or not stage or not v.end<natural[0][4]<=natural[0][0]==stage.tick<=int(p[8])<=stage.start
                        or any(v.start<s[7]<=int(p[8]) for s in c.schedule)): return "completion-order"
                    if int(p[10]) or floats(p[11],3)!=pos or floats(p[13],3)!=scale: return "trs-mismatch"
                    record["pose_deg"]=angle(from_maya(floats(p[12],3)),q)
                    if record["pose_deg"]>.01: return "rotation"
                    record["payload_match"]=1
                    row["control_payload"]+=1
                    if not full: return "no-stream-pose"
                    record["previous_apply"]=1
                    row["control_previous"]+=1
                    if record["changed_input"]==1: row["control_distinct"]+=1
                    pair=(g,key,int(a[7]),int(a[8]))
                    older,now=applications[(f-2,*pair)],applications[(f,*pair)]
                    if (len(older)==len(now)==1 and older[0][1]<int(a[5])<v.start<=v.end<now[0][1] and
                        len({older[0][0],v.run,now[0][0]})==3 and record["blend_deg"]<=.01 and
                        record["feedback_deg"]<=.01):
                        left,right=older[0][-1],now[0][-1]
                        record.update(weight_older=left,weight_current=right)
                        if min(abs(weight-left),abs(weight-right))>1.e-5:
                            alternate=prior*(1-right)+q*right*(1 if q@prior>=0 else -1)
                            record.update(weight_unique=1,current_blend_deg=angle(alternate,after))
                            row["weight_witness"]+=1
                            if record["current_blend_deg"]>.01: row["blend_witness"]+=1
                    return ""
                record["issue"]=match()
            except (ValueError,IndexError,OverflowError):
                record["issue"]="invalid-sample"
    return output


def submission_metrics(c,rows):
    """Keep in-frame matches separate from unique, late ranges between
    FrameComplete and the next game update. Ignore later ring reuse."""
    spans=defaultdict(list)
    submissions=[]
    writes=[]
    for r in c.rows["skin-span"]:
        if len(r)!=10 or r[1]!=c.cid: continue
        tick,lo,size,mask=map(int,r[6:])
        spans[tuple(map(int,r[2:6]))].append((tick,lo,size,mask))
        writes.append((tick,lo,lo+size))
    for r in c.rows["skin-submit"]:
        if len(r)!=11 or r[1]!=c.cid or r[3] not in ("43eae5","43eb29"): continue
        mode,start,end,lo,n,offset,base=map(int,r[4:])
        if (mode in (0,1,2) and int(r[2]) and 0<start<=end and n>0 and
            min(offset,base)>=0 and not (n|offset|base)&15):
            submissions.append((start,end,lo,lo+n,mode,int(r[2])))
    by_frame=defaultdict(list)
    for k in c.skins: by_frame[k.frame].append(k)
    for row in rows:
        f=row["frame"]
        row.update(pack_same=0,submit_match=0,submit_before_finish=0,submit_status="",
                   submit_threads="",submit_modes="",pack_to_submit_us="",submit_to_finish_us="",
                   between_updates=0,submit_boundary=0,frame_to_submit_us="",submit_to_update_us="",submit_after_undo=0)
        if c.version not in ("0.0.13","0.0.14","0.0.15","0.0.16","0.0.17"): continue
        finish=only(c.frames[f],"Loop.FinishFrameRendering.after")
        last=only(c.frames[f],"Loop.FrameComplete.after")
        upcoming=only(c.frames.get(f+1,[]),"GameApp.Update.before")
        undo=c.ik_undo.get(f)
        problems=set()
        matches=[]
        seen=[]
        for k in by_frame[f]:
            item=spans[k.frame,k.gen,k.index,k.mesh]
            if len(item)!=1 or not k.full_pack or not k.outputs&1:
                problems.add("no-span")
                continue
            tick,lo,size,same=item[0]
            if (not k.tick<=tick<=k.packed<=k.returned or size<=0 or size%48 or size>4096*48 or
                    len(set(k.slots))!=4 or min(k.slots)<0 or max(k.slots)>=size//48 or same!=15):
                problems.add("pack-input")
                continue
            row["pack_same"]+=1
            # Include exactly the palette following the renderer's 48-byte root.
            hi=lo+size
            if any(a<hi and lo<b for a,b in seen):
                problems.add("same-slot")
            seen.append((lo,hi))
            if not last or not finish or last.tick<=tick:
                problems.add("no-end")
                continue
            overlap=[u for u in submissions if tick<u[0] and u[1]<last.tick and u[2]<hi and lo<u[3]]
            if (not overlap and upcoming and last.gen==upcoming.gen==k.gen and last.tid==upcoming.tid
                    and last.tick<=last.stop<upcoming.tick):
                # Do not credit a late call if there is a straddling call,
                # a second partial overlap or an observed reuse of these bytes.
                late=[u for u in submissions if u[1]>=tick and u[0]<=upcoming.tick and u[2]<hi and lo<u[3]]
                if len(late)==1:
                    start,end,a,b,_,_=late[0]
                    if (tick<start<=end<upcoming.tick and a<=lo and hi<=b and
                        not any(tick<t<=end and x<hi and lo<y for t,x,y in writes)):
                        if start<=last.stop:
                            row["submit_boundary"]+=1
                        else:
                            row["between_updates"]+=1
                            row["frame_to_submit_us"]=max(row["frame_to_submit_us"] or 0,(start-last.tick)*1e6/c.freq)
                            row["submit_to_update_us"]=min(row["submit_to_update_us"] or float("inf"),
                                                           (upcoming.tick-end)*1e6/c.freq)
                        if undo and not undo[4] and not undo[5] and undo[3]<start: row["submit_after_undo"]+=1
            if len(overlap)!=1 or not (overlap[0][2]<=lo and hi<=overlap[0][3]):
                problems.add("missing" if not overlap else "partial" if len(overlap)==1 else "ambiguous")
                continue
            start,end,_,_,mode,thread=overlap[0]
            if undo and not undo[4] and not undo[5] and undo[3]<start: row["submit_after_undo"]+=1
            matches.append((start-tick,finish.tick-end,mode,thread))
        row["submit_status"]=",".join(sorted(problems)) if problems else "ok" if matches else "no-mesh"
        if matches:
            row.update(submit_match=len(matches),submit_before_finish=sum(m[1]>0 for m in matches),
                       submit_threads=",".join(map(str,sorted({m[3] for m in matches}))),
                       submit_modes=",".join(map(str,sorted({m[2] for m in matches}))),
                       pack_to_submit_us=min(m[0] for m in matches)*1e6/c.freq,
                       submit_to_finish_us=min(m[1] for m in matches)*1e6/c.freq)


def analyze(c):
    end=c.end if c.end is not None else max(c.frames,default=c.start)+1
    # Keep missing frames visible and ignore the end sentinel.
    end=min(c.start+120,max(c.start,end))
    if end-c.start>4096: raise ValueError("invalid frame span")
    rows=[camera_metrics(c,f) for f in range(c.start,end)]
    flow_metrics(c,rows)
    c.controls=control_metrics(c,rows)
    submission_metrics(c,rows)
    return rows


def report(paths,out,details=False,*,retain=True):
    captures,dupes=[],[]
    lines=["# ActionMod F8 证据报告","","","",
           "同帧、同代、同线程核对一次 BipedIK 和所有成对 SRP 入口及返回。角差使用归一化四元数点积的绝对值，"
           "位置使用欧氏距离。局部位置与缩放容差 2e-5，旋转 0.01°，世界位置 4e-4。旧记录没有缩放。",
           "矩阵按列主序，从蒙皮矩阵消去绑定姿态，直接世界矩阵分支不消去。比较直接父子边，容差为位置与缩放 5e-4、角度 0.05°。"
           "只代表 CPU 端的矩阵样本。作业返回只能给完成时间提供上界。跨帧和旧格式不回填，"
           "掩码 1/2/4/8 依次为锁骨、上臂、前臂、手。相同姿态或零命中均不能排除中间写入。",""]
    header=len(lines)
    lines.append("")
    allrows=[]
    linked=[]
    controls=[]
    count=0
    for c in unique_segments(paths,dupes):
        count+=1
        if retain: captures.append(c)
        rows=analyze(c)
        lines.append(summarize(c,rows,details))
        passive=[x for x in rows if not x["ik_attempt"]]
        active=[x for x in rows if x["ik_attempt"]]
        print(c.name,c.version,len(rows),"frames",sum(x["compared"] for x in rows),"paired",
              sum(x["world_equal"] for x in rows),"same",
              "baseline",sum(x["skin_pass"] for x in passive),"/",len(passive),
              "overlay",sum(x["ik_verified"] for x in active),"/",len(active),
              c.bad, c.fences)
        allrows.extend({"source":c.name,"digest":c.digest,**r} for r in rows)
        linked.extend({"capture":c.name,"digest":c.digest,**r} for r in links(c))
        controls.extend({"capture":c.name,"digest":c.digest,**r} for r in c.controls)
    if not count: raise ValueError("no ActionMod Skeleton begin records")
    lines[2]=f"独立采集 {count} 段，已排除重复导出 {len(dupes)} 段。"
    lines[header:header]=[f"- {name} 与 {orig} 相同。" for name,orig in dupes]
    out=Path(out)
    out.write_text("\n".join(lines),encoding="utf-8")
    for filename,records in [(out.with_suffix(".tsv"),allrows),(out.with_suffix(".buffers.tsv"),linked),
                             (out.with_suffix(".controls.tsv"),controls)]:
        if not records: continue
        with filename.open("w",encoding="utf-8-sig",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=records[0],delimiter="\t")
            writer.writeheader()
            writer.writerows(records)
    return captures


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs",nargs="+")
    parser.add_argument("-o","--output",default="F8-Analysis.md")
    parser.add_argument("--details",action="store_true")
    args=parser.parse_args()
    paths=[]
    for pattern in args.inputs:
        matches=[pattern] if Path(pattern).is_file() else glob.glob(pattern)
        if not matches: parser.error("no such log: "+pattern)
        paths.extend(sorted(matches))
    report(paths,args.output,args.details,retain=False)

