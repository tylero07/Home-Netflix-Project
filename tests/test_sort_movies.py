import csv
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import sort_movies as sorter


class SortMoviesTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name).resolve()
        self.source = self.root / "source"
        self.destination = self.root / "destination"
        self.source.mkdir()
        self.destination.mkdir()
        self.movie = self.source / "Goldfinger (1964).mkv"
        self.movie.write_bytes(b"movie")
        self.target = self.destination / "Movies" / "G" / self.movie.stem / self.movie.name

    def run_menu(self, *answers, directories=None):
        with (
            patch.object(sorter.Path, "cwd", return_value=self.root),
            patch.object(sorter, "select_directory", side_effect=directories or [
                self.source, self.destination,
            ]),
            patch.object(sorter, "clear_screen"),
            patch("builtins.input", side_effect=["1", "2", *answers, "9"]),
            patch.object(sorter, "apply_sort_plan", wraps=sorter.apply_sort_plan) as apply,
            redirect_stdout(io.StringIO()),
        ):
            sorter.interactive_menu()
        return apply.call_count

    def test_scan_and_cancel_leave_media_untouched(self):
        self.assertEqual(self.run_menu("3", "", "5", "no", ""), 0)
        self.assertEqual(self.movie.read_bytes(), b"movie")
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertEqual(list(self.root.glob("sort-rollback-*.csv")), [])

    def test_apply_once_then_cancel_sweep(self):
        leftover = self.source / "notes.txt"
        leftover.write_text("notes")
        self.assertEqual(self.run_menu("3", "", "5", "YES", "", "6", "", "8", "", ""), 1)
        self.assertFalse(self.movie.exists())
        self.assertEqual(self.target.read_bytes(), b"movie")
        self.assertEqual(leftover.read_text(), "notes")
        manifest, = self.root.glob("sort-rollback-*.csv")
        with manifest.open(newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(rows[-1], {
            "state": "complete", "action": "move_video",
            "original": str(self.movie), "proposed": str(self.target),
        })

    def test_sweep_requires_separate_approval(self):
        leftover = self.source / "notes.txt"
        leftover.write_text("notes")
        self.assertEqual(self.run_menu("3", "", "5", "YES", "", "6", "", "8", "YES", ""), 2)
        self.assertFalse(leftover.exists())
        self.assertEqual((self.destination / "NEEDS_ATTENTION/txt/notes.txt").read_text(), "notes")
        self.assertEqual(len(list(self.root.glob("sort-rollback-*.csv"))), 2)

    def test_destination_change_invalidates_plan(self):
        other = self.root / "other"
        other.mkdir()
        self.assertEqual(self.run_menu(
            "3", "", "2", "5", "", directories=[self.source, self.destination, other],
        ), 0)
        self.assertTrue(self.movie.exists())

    def test_loose_movie_keeps_stem_specific_artwork(self):
        poster = self.movie.with_name(f"{self.movie.stem}-poster.jpg")
        poster.write_bytes(b"poster")
        self.assertEqual(self.run_menu("3", "", "5", "YES", ""), 1)
        self.assertEqual((self.target.parent / poster.name).read_bytes(), b"poster")

    def test_file_collision_after_scan_is_blocked(self):
        plan = sorter.build_sort_plan(self.source, self.destination)
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            sorter.apply_sort_plan(plan, manifest_dir=self.root)
        self.assertEqual(self.movie.read_bytes(), b"movie")
        self.assertEqual(self.target.read_bytes(), b"existing")

    def test_folder_collision_during_apply_is_blocked(self):
        folder = self.source / "incoming"
        folder.mkdir()
        self.movie.rename(folder / self.movie.name)
        extras = folder / "extras"
        extras.mkdir()
        (extras / "bonus.mkv").write_bytes(b"extra")
        (folder / self.movie.with_suffix(".nfo").name).write_text("metadata")
        plan = sorter.build_sort_plan(self.source, self.destination)
        self.assertEqual([item.action for item in plan], ["move_folder"])
        rename = sorter.rename_exclusive

        def create_destination_first(source, destination):
            destination.mkdir()
            (destination / "keep.txt").write_text("existing")
            rename(source, destination)

        with patch.object(sorter, "rename_exclusive", side_effect=create_destination_first):
            with self.assertRaises(FileExistsError), redirect_stdout(io.StringIO()):
                sorter.apply_sort_plan(plan, manifest_dir=self.root)

        with self.assertRaises(FileExistsError):
            rename(folder, self.target.parent)
        self.assertTrue((extras / "bonus.mkv").is_file())
        self.assertEqual([path.name for path in self.target.parent.iterdir()], ["keep.txt"])

    def test_partial_apply_can_be_reversed_from_manifest(self):
        sidecar = self.movie.with_suffix(".nfo")
        sidecar.write_text("metadata")
        plan = sorter.build_sort_plan(self.source, self.destination)
        rename = sorter.rename_exclusive

        def fail_on_video(source, destination):
            if source == self.movie:
                raise PermissionError("simulated")
            rename(source, destination)

        with patch.object(sorter, "rename_exclusive", side_effect=fail_on_video):
            with self.assertRaises(PermissionError), redirect_stdout(io.StringIO()):
                sorter.apply_sort_plan(plan, manifest_dir=self.root)
        self.assertTrue(self.movie.exists())
        self.assertFalse(sidecar.exists())
        manifest, = self.root.glob("sort-rollback-*.csv")
        with manifest.open(newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(rows[-1]["state"], "failed")
        for row in reversed(rows):
            if row["state"] == "complete":
                if row["action"] == "mkdir":
                    Path(row["proposed"]).rmdir()
                else:
                    rename(Path(row["proposed"]), Path(row["original"]))
        self.assertEqual(sidecar.read_text(), "metadata")
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_symlink_destination_parent_is_blocked(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (self.destination / "Movies").symlink_to(elsewhere, target_is_directory=True)
        plan = sorter.build_sort_plan(self.source, self.destination)
        with self.assertRaisesRegex(ValueError, "Symlink"):
            sorter.apply_sort_plan(plan, manifest_dir=self.root)
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertTrue(self.movie.exists())


if __name__ == "__main__":
    unittest.main()
