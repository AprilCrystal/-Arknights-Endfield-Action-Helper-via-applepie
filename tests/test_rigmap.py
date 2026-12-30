from dataclasses import replace
from pathlib import Path
import unittest
import RigMap as rm


class TreeMaps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        cls.clips,_ = rm.tr.read_logs([root/"dbgview.log"])
        cls.observed = [rm.extract(c,actor) for c in cls.clips for actor in c.rows["actor"]]

    def test_transfer_between_characters(self):
        data = rm.export(self.clips)
        self.assertEqual(len(data["layouts"]),1)
        self.assertEqual(len(self.observed),5)
        _,roles,extra = self.observed[0]
        self.assertEqual((len(roles),len(extra)),(22,30))
        self.assertEqual(set(roles.values()) & set(extra.values()),set())
        for tree,new_roles,new_extra in self.observed:
            self.assertEqual(roles,new_roles)
            self.assertEqual(extra,new_extra)
            index = tree.resolve({**roles,**extra})
            self.assertEqual(len(set(index.values())),52)
            for a,b in zip(rm.tr.ARM,rm.tr.ARM[1:]):
                self.assertEqual(tree.parents[index[b]],index[a])

    def test_weapon_addition_keeps_bone_instances(self):
        old,new = (self.observed[i][0] for i in (0,-1))
        self.assertFalse(old.edges() - new.edges())
        extra = new.edges() - old.edges()
        self.assertEqual(len(extra),14)
        roots = [name for _,name,p in extra if p in old.instances]
        self.assertEqual(roots,["wpn_lance_0014(Clone)"])

    def test_replacement_reorder_and_ambiguous_sibling(self):
        tree,roles,_ = self.observed[1]
        a = tree.resolve(roles)
        # Replacement of all descendants under the same root, with an extra child.
        new = rm.Tree((tree.names[0],"added",*tree.names[1:]),
                      (-1,0,*(p+(p>0) for p in tree.parents[1:])),
                      (tree.instances[0],*range(1,len(tree.names)+1)))
        self.assertEqual(new.resolve(roles),{k:v+1 for k,v in a.items()})
        self.assertEqual(len(tree.edges() & new.edges()),1)
        i = a["RightLowerArm"]
        duplicate = replace(tree,names=(*tree.names,tree.names[i]),parents=(*tree.parents,tree.parents[i]),
                            instances=(*tree.instances,99887766))
        self.assertEqual(set(roles) - set(duplicate.resolve(roles)),{"RightLowerArm","RightHand"})
        other_parent = replace(duplicate,parents=(*tree.parents,0))
        self.assertEqual(other_parent.resolve(roles),a)

    def test_invalid_parent_and_identity(self):
        for parents,instances in [((-1,1),(1,2)),((-1,0),(2,2)),((-1,0),(1,0))]:
            with self.assertRaises(ValueError):
                rm.Tree(("root","bone"),parents,instances)

