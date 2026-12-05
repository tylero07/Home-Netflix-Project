import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.audit_common import audit_paths


REPO = Path(__file__).resolve().parents[1]
NFO = b'<movie><title>Goldfinger</title><year>1964</year><tmdbid>658</tmdbid></movie>'


class AuditTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.workspace = Path(workspace.name).resolve()
        self.root = self.workspace / "movies"
        self.root.mkdir()
        self.output = self.workspace / "reports"

    def audit(self, output=None):
        return subprocess.run(
            [sys.executable, "-B", "-m", "scripts.audit", "--root", str(self.root),
             "--output", str(output or self.output)],
            cwd=REPO, capture_output=True, text=True,
        )

    def report(self, filename):
        with (self.output / filename).open(newline="", encoding="utf-8") as stream:
            return list(csv.DictReader(stream))

    def test_combined_command_preserves_library_and_reports_metadata_and_naming(self):
        movie = self.root / "G" / "Goldfinger (1964)"
        movie.mkdir(parents=True)
        stem = movie.name
        (movie / f"{stem}.mkv").write_bytes(b"movie")
        (movie / "movie.nfo").write_bytes(NFO)
        (movie / "folder.jpg").write_bytes(b"\xff\xd8\xffposter")
        (movie / "backdrop.jpg").write_bytes(b"wrong image format")
        extras = movie / "Extras"
        extras.mkdir()
        (extras / "Bonus.mkv").write_bytes(b"bonus")
        variant = self.root / "Variants"
        variant.mkdir()
        (variant / "One.mp4").write_bytes(b"one")
        (variant / "Two.mp4").write_bytes(b"two")
        before = {path.relative_to(self.root): path.read_bytes()
                  for path in self.root.rglob("*") if path.is_file()}

        result = self.audit()
        self.assertEqual(result.returncode, 0, result.stderr)

        plan = self.report("migration-plan.csv")
        self.assertEqual({row["type"] for row in plan}, {"NFO", "POSTER"})
        self.assertEqual({row["category"] for row in self.report("review-required.csv")},
                         {"INVALID_JPEG", "MULTI_VIDEO"})
        naming = self.report("naming-audit.csv")
        self.assertEqual({row["status"] for row in naming}, {"ALREADY_NAMED", "REVIEW"})
        self.assertEqual(self.report("naming-review.csv")[0]["flags"], "MULTI_VIDEO")
        self.assertEqual(before, {path.relative_to(self.root): path.read_bytes()
                                 for path in self.root.rglob("*") if path.is_file()})

    def test_output_symlink_into_library_is_rejected(self):
        self.output.symlink_to(self.root, target_is_directory=True)
        result = self.audit()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside the movie library", result.stderr)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_default_nas_root_requires_expected_cifs_mount(self):
        with (
            patch("scripts.audit_common.NAS_ROOT", self.root),
            patch.object(sys, "argv", ["audit", "--output", str(self.output)]),
            patch("scripts.audit_common.subprocess.check_output", return_value="/dev/disk ext4\n"),
            patch("sys.stderr"),
        ):
            with self.assertRaises(SystemExit):
                audit_paths("Test audit")
        self.assertFalse(self.output.exists())
