import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.year_batch import apply_plan, build_plan


class YearBatchTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name).resolve()
        self.old = self.root / "A" / "Alexander"
        self.old.mkdir(parents=True)
        self.new = self.old.with_name("Alexander (2004)")
        (self.old / "Alexander.mp4").write_bytes(b"video")
        (self.old / "movie.nfo").write_text(
            '<movie><title>Alexander</title><year>2004</year>'
            '<imdbid>tt0346491</imdbid><uniqueid type="tmdb">1966</uniqueid></movie>'
        )
        (self.old / "folder.jpg").write_bytes(b"\xff\xd8\xffposter")
        self.audit = self.root / "audit.csv"
        row = dict(status="CANDIDATE", flags="", current_folder="A/Alexander",
                   current_video="Alexander.mp4", nfo_source="movie.nfo",
                   nfo_title="Alexander", nfo_year="2004",
                   imdb_id="tt0346491", tmdb_id="1966",
                   proposed_folder="A/Alexander (2004)", proposed_video="Alexander (2004).mp4")
        with self.audit.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=row)
            writer.writeheader()
            writer.writerow(row)

    def plan(self):
        return build_plan(self.root, self.audit, ["A/Alexander"])

    def test_preview_and_apply_preserve_original_metadata(self):
        plan = self.plan()
        self.assertTrue(self.old.is_dir())
        self.assertFalse(self.new.exists())
        apply_plan(plan, os.rename)
        self.assertEqual((self.new / "Alexander (2004).mp4").read_bytes(), b"video")
        self.assertEqual((self.new / "Alexander (2004).nfo").read_bytes(),
                         (self.new / "movie.nfo").read_bytes())
        self.assertTrue((self.new / "Alexander (2004)-poster.jpg").is_file())

    def test_case_insensitive_collision_blocks_preview(self):
        self.new.with_name(self.new.name.lower()).mkdir()
        with self.assertRaisesRegex(ValueError, "Destination already exists"):
            self.plan()

    def test_partial_copy_failure_restores_original_video_and_folder(self):
        plan = self.plan()
        link = os.link

        def fail_poster(source, target):
            if target.suffix == ".jpg":
                raise OSError("simulated")
            link(source, target)

        with patch("scripts.year_batch.os.link", side_effect=fail_poster):
            with self.assertRaisesRegex(ValueError, "completed operations reversed"):
                apply_plan(plan, os.rename)
        self.assertFalse(self.new.exists())
        self.assertTrue((self.old / "Alexander.mp4").is_file())
        self.assertTrue((self.old / "movie.nfo").is_file())
        self.assertFalse((self.old / "Alexander (2004).nfo").exists())
