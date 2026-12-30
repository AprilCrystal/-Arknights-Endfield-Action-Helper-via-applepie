"""Verify offline exports without publishing a request or updating the live TSV."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import VerifyRuns as audit

folder=audit.ROOT/"captures"
slide=folder/"F8-20261226-185015-29424-5.log"
rejected=folder/"F8-20261226-185117-29424-6.log"
legacy=folder/"F8-20261226-151534-17580-1.log"


class Exports(unittest.TestCase):
    def test_broken_file_and_unsupported_versions(self):
        with TemporaryDirectory() as d:
            out=Path(d)/"audit.tsv"
            broken=Path(d)/"broken.log"
            broken.write_bytes(b"[ActionMod Skeleton] begin|1|0|9|invalid\n")
            old=Path(d)/"old.log"
            old.write_bytes((audit.tr.PREFIX+"begin|1|0|9|1000\n"+
                             audit.tr.PREFIX+"version|1|0.0.11\n").encode())
            rows=audit.report([broken,old],out)
            self.assertEqual([r["status"] for r in rows],["rejected","unsupported"])
            self.assertFalse(out.with_suffix(".curves.tsv").exists())

    @unittest.skipUnless(slide.exists() and rejected.exists() and legacy.exists(),"need live samples")
    def test_overlay_range_and_rejection(self):
        with TemporaryDirectory() as d:
            out=Path(d)/"audit.tsv"
            rows=audit.report([slide,rejected,legacy,slide],out,curves=True)
            self.assertEqual([r["status"] for r in rows],["verified","rejected","unsupported","duplicate"])
            good,bad=rows[:2]
            self.assertEqual((good["actor"],good["action"],good["space"]),
                             ("chr_0032_lizhiyan","slide.json","world"))
            self.assertEqual((good["applied"],good["restored"],good["matrix_edges"]),(72,72,432))
            self.assertEqual((good["active_packed"],good["active_submitted"],
                              good["active_between_updates"],good["active_after_undo"]),(144,140,4,8))
            self.assertIn("11898",bad["reason"])
            self.assertNotIn("applied",bad)
            with out.with_suffix(".curves.tsv").open(encoding="utf-8",newline="") as f:
                track=list(csv.DictReader(f,delimiter="\t"))
            self.assertEqual(len(track),240)
            self.assertEqual(sum(int(p["active"]) for p in track),144)
            self.assertEqual(max(float(p["wrist"]) for p in track),good["mesh_peak"])
            for src in (slide,rejected):
                receipt=next(s for s in src.read_text(encoding="utf-8").splitlines()
                             if "trial-end|" in s).split("|")[-2]
                self.assertNotIn(receipt,out.read_text(encoding="utf-8"))
                self.assertNotIn(receipt,out.with_suffix(".curves.tsv").read_text(encoding="utf-8"))

    def test_mock_log_is_never_live_evidence(self):
        fixture=audit.ROOT/"bin"/"fixture"
        source=next(fixture.glob("F8-*-91.log"),None)
        if not source: self.skipTest("build offline fixtures")
        c=audit.tr.read_logs([source])[0][0]
        row,points=audit.audit(c,{},True)
        self.assertEqual((row["status"],row["reason"],points),("rejected","not a live build",[]))
        self.assertNotIn("applied",row)
