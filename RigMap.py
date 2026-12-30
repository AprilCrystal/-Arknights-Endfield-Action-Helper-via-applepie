"""Export reusable, root-relative bone paths from complete F8 trees."""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import json
import TraceReport as tr

ROLES = dict(enumerate(("Hips LeftUpperLeg RightUpperLeg LeftLowerLeg RightLowerLeg LeftFoot "
                        "RightFoot Spine Chest Neck Head LeftShoulder RightShoulder LeftUpperArm "
                        "RightUpperArm LeftLowerArm RightLowerArm LeftHand RightHand LeftToes RightToes").split()))
ROLES[54] = "UpperChest"


@dataclass(frozen=True)
class Tree:
    names: tuple
    parents: tuple
    instances: tuple

    def __post_init__(self):
        n = len(self.names)
        if not n or len(self.parents) != n or len(set(self.instances)) != n or 0 in self.instances:
            raise ValueError("partial tree or duplicate instance")
        if self.parents[0] != -1 or any(not 0 <= p < i for i,p in enumerate(self.parents[1:],1)):
            raise ValueError("invalid parent")

    def path(self, idx):
        parts = []
        while idx > 0:
            name = self.names[idx]
            if not name or "/" in name:
                raise ValueError("ambiguous path component")
            parts.append(name)
            idx = self.parents[idx]
        return "/".join(reversed(parts))

    def edges(self):
        return {(instance, name, self.instances[parent] if parent >= 0 else 0)
                for instance,name,parent in zip(self.instances,self.names,self.parents)}

    def resolve(self, paths):
        children = defaultdict(list)
        for i,(p,name) in enumerate(zip(self.parents,self.names)):
            children[p,name].append(i)
        result = {}
        for role,path in paths.items():
            i = 0
            for component in path.split("/"):
                matches = children[i,component]
                if len(matches) != 1:
                    break
                i = matches[0]
            else:
                result[role] = i
        return result


def extract(c, actor):
    gen = actor[2]
    def rows(key):
        return [r for r in c.rows[key] if r[2] == gen]
    status = rows("tree-status")
    bones = rows("bone")
    if (len(status) != 1 or status[0][3:] != ["complete",str(len(bones))] or
            [int(n[3]) for n in bones] != list(range(len(bones)))):
        raise ValueError("incomplete tree")
    tree = Tree(tuple(n[6] for n in bones), tuple(int(n[4]) for n in bones), tuple(int(n[5]) for n in bones))
    if tree.instances[0] != int(actor[7]):
        raise ValueError("root mismatch")
    slots = {}
    seen = set()
    for _,_,_,k,i,name in rows("human"):
        k,i = int(k),int(i)
        if k in seen or k not in range(55):
            raise ValueError("duplicate or invalid Humanoid role")
        seen.add(k)
        if i == -1 and not name:
            continue
        if not 0 < i < len(bones) or tree.names[i] != name or i in slots.values():
            raise ValueError("Humanoid reference mismatch")
        slots[ROLES.get(k,f"Human{k}")] = i
    if len(seen) != 55 or not all(r in slots for r in tr.ARM):
        raise ValueError("no complete Humanoid observation")
    for r in rows("map"):
        if r[4] == "humanoid" and slots.get(r[3]) != int(r[5]):
            raise ValueError("arm map mismatch")
    paths = {role:tree.path(i) for role,i in slots.items()}
    if tree.resolve(paths) != slots:
        raise ValueError("ambiguous role path")
    # Named fingers are separate from Humanoid. Keep ordinal IDs, without
    # inferring anatomical labels from the order or treating Nub as a joint.
    digits = {}
    for side in ("Left","Right"):
        hand = paths.get(side+"Hand")
        if not hand:
            continue
        for digit in range(5):
            path = hand
            chain = {}
            for joint,suffix in enumerate(("", "1", "2")):
                path += f"/Bip001_{side[0]}_Finger{digit}{suffix}"
                chain[f"{side}Finger{digit}.{joint}"] = path
            if len(tree.resolve(chain)) == 3:
                digits.update(chain)
    return tree,paths,digits


def actors(c):
    """A capture-start announcement can precede rediscovery in the same Update."""
    sampled={str(p.gen) for p in c.points.values()}|{r[2] for r in c.rows["tree-status"]}
    names={}
    rows=c.rows["actor"]
    for i,r in enumerate(rows):
        if r[8]: names[r[4]]=r[8]
        if (r[3]=="capture-start" and r[2] not in sampled and i+1<len(rows) and
                rows[i+1][4:8]==r[4:8] and rows[i+1][2]!=r[2]):
            continue
        yield r if r[8] else [*r[:8],names.get(r[4],"")]


def export(clips):
    layouts,observations = [],[]
    for c in clips:
        for actor in actors(c):
            if not int(actor[7]):
                continue
            sample = dict(log=c.path.name, capture=c.cid, generation=int(actor[2]),
                          model=actor[8].rsplit("_",1)[0])
            observations.append(sample)
            try:
                tree,paths,digits = extract(c,actor)
            except ValueError as exc:
                sample["excluded"] = str(exc)
                continue
            layout = {"humanoid":paths,"named":digits}
            if layout not in layouts:
                layouts.append(layout)
            sample.update(layout=layouts.index(layout), nodes=len(tree.names))
    return dict(layouts=layouts,observations=observations)


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    captures = root/"captures"
    clips = tr.unique_segments([root/"dbgview.log",*sorted(captures.glob("F8-*.log"))])
    result = export(clips)
    (captures/"Rigs.json").write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    for i,layout in enumerate(result["layouts"]):
        print(f"Layout {i}: {len(layout['humanoid'])} Humanoid, {len(layout['named'])} named finger joints")
    for s in result["observations"]:
        print(s["log"],s["generation"],s["model"],s.get("nodes"),s.get("layout",s.get("excluded")))

