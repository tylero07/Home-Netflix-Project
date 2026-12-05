import tempfile
import unittest
from pathlib import Path

from name_normalizor import apply_plan, build_rename_plan, iter_media_files


class NormalizerTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name).resolve()

    def movie(self, folder="Bond", stem="Goldfinger.1964.1080p", title="Goldfinger",
              year="1964", provider_id="658"):
        directory = self.root / folder
        directory.mkdir(exist_ok=True)
        video = directory / (stem + ".mkv")
        video.write_bytes(b"video")
        video.with_suffix(".nfo").write_text(
            f'<movie><title>{title}</title><year>{year}</year>'
            f'<uniqueid type="tmdb">{provider_id}</uniqueid></movie>'
        )
        return video

    def scan(self):
        return build_rename_plan(iter_media_files(self.root))

    def test_verified_movie_and_sidecars_apply_then_rescan(self):
        video = self.movie()
        for tail in (".eng.forced.srt", "-poster.jpg", "-fanart.png"):
            video.with_name(video.stem + tail).write_bytes(tail.encode())
        extras = video.parent / "extras"
        extras.mkdir()
        (extras / "Behind the Scenes.mkv").write_bytes(b"extra")
        plan = self.scan()
        self.assertEqual(len(plan), 5)
        self.assertTrue(video.is_file())
        manifest = apply_plan(plan, manifest_dir=self.root)
        self.assertTrue(manifest.is_file())
        for item in plan:
            self.assertTrue(item.proposed.is_file())
            self.assertTrue(item.proposed.name.startswith("Goldfinger (1964)"))
        self.assertTrue((extras / "Behind the Scenes.mkv").is_file())
        self.assertEqual(self.scan(), [])

    def test_wrong_identity_blocks_entire_bundle(self):
        video = self.movie(stem="Godzilla.2014.1080p", title="Godzilla VS Anguirus", year="2014")
        item, = self.scan()
        self.assertEqual(item.action, "review")
        self.assertIn("does not corroborate", item.reason)
        self.assertIsNone(apply_plan([item], manifest_dir=self.root))
        self.assertTrue(video.is_file())

    def test_occupied_sidecar_blocks_video_and_all_sidecars(self):
        video = self.movie()
        occupied = video.with_name("Goldfinger (1964).nfo")
        occupied.write_bytes(b"keep")
        item, = self.scan()
        self.assertEqual(item.action, "review")
        self.assertIn("collision", item.reason)
        self.assertIsNone(apply_plan([item], manifest_dir=self.root))
        self.assertEqual(occupied.read_bytes(), b"keep")
        self.assertTrue(video.is_file())

    def test_variants_in_separate_folders_are_both_held(self):
        self.movie()
        self.movie(folder="Bond 4K", stem="Goldfinger.1964.2160p")
        plan = self.scan()
        self.assertEqual(len(plan), 2)
        self.assertTrue(all(item.action == "review" and "variant" in item.reason for item in plan))

    def test_variants_in_same_folder_are_both_held(self):
        self.movie()
        self.movie(stem="Goldfinger.1964.2160p")
        plan = self.scan()
        self.assertEqual(len(plan), 2)
        self.assertTrue(all(item.action == "review" and "Multiple" in item.reason for item in plan))

    def test_generic_nfo_is_retained(self):
        video = self.movie()
        generic = video.with_name("movie.nfo")
        video.with_suffix(".nfo").rename(generic)
        item, = self.scan()
        self.assertEqual(item.action, "rename_video")
        apply_plan([item], manifest_dir=self.root)
        self.assertTrue(generic.is_file())
        self.assertEqual(self.scan(), [])

    def test_missing_provider_id_goes_to_review(self):
        self.movie(provider_id="")
        item, = self.scan()
        self.assertEqual(item.action, "review")
        self.assertIn("IMDb/TMDb IDs", item.reason)

    def test_late_video_collision_prevents_sidecar_moves(self):
        video = self.movie()
        plan = self.scan()
        destination = video.with_name("Goldfinger (1964).mkv")
        destination.write_bytes(b"occupied")
        with self.assertRaises(FileExistsError):
            apply_plan(plan, manifest_dir=self.root)
        self.assertTrue(video.with_suffix(".nfo").is_file())
        self.assertEqual(destination.read_bytes(), b"occupied")
