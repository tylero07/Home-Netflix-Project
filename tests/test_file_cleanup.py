import hashlib
import tempfile
import unittest
from pathlib import Path

from file_cleanup import group_duplicates_by_sha256


class DuplicateReportTests(unittest.TestCase):
    def test_full_hash_distinguishes_same_size_variants(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / "Movie.mkv"
            duplicate = root / "Different name - dup1.mkv"
            variant = root / "Movie (1).mkv"
            link = root / "Alias.mkv"
            payload = b"a" * (1024 * 1024) + b"last"
            video.write_bytes(payload)
            duplicate.write_bytes(payload)
            variant.write_bytes(payload[:-1] + b"x")
            link.symlink_to(video)

            groups = group_duplicates_by_sha256([video, duplicate, variant, link, video])

            self.assertEqual(groups, {
                (len(payload), hashlib.sha256(payload).hexdigest()): [duplicate, video]
            })
            self.assertTrue(all(path.exists() for path in (video, duplicate, variant, link)))
