"""Shared read-only movie audit traversal and report output."""

import argparse
import csv
import os
import subprocess
import tempfile
from pathlib import Path

from sort_movies import EXTRAS_DIRS, VALID_VIDEO_EXTENSIONS

NAS_ROOT = Path("/mnt/nas/Media/movies")
EXPECTED_SHARE = "//192.168.50.122/Media"
EXCLUDED = EXTRAS_DIRS | {
    "sample", "samples", "trailer", "trailers", "recycle", "@eadir"
}


def audit_paths(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--root", type=Path, default=NAS_ROOT)
    parser.add_argument("--output", type=Path,
                        default=Path.home() / "media-pipeline-tools/reports")
    args = parser.parse_args()
    root = args.root.resolve()
    output = args.output.resolve()
    if not root.is_dir():
        parser.error(f"Movie library unavailable: {root}")
    if output.is_relative_to(root):
        parser.error("Report output must be outside the movie library")
    if root == NAS_ROOT.resolve():
        try:
            mounts = subprocess.check_output(
                ["findmnt", "-rn", "-T", str(root), "-o", "SOURCE,FSTYPE"], text=True
            )
        except (OSError, subprocess.CalledProcessError) as error:
            parser.error(f"Cannot verify NAS mount: {error}")
        if [EXPECTED_SHARE, "cifs"] not in [line.split() for line in mounts.splitlines()]:
            parser.error("Expected NAS CIFS mount missing")
    return root, output


def raise_walk_error(error):
    raise error


def movie_folders(root):
    for directory, subdirs, filenames in os.walk(root, onerror=raise_walk_error):
        folder = Path(directory)
        subdirs[:] = sorted(
            name for name in subdirs
            if name.casefold() not in EXCLUDED and not name.startswith(".")
            and not (folder / name).is_symlink()
        )
        filenames.sort()
        videos = [folder / name for name in filenames
                  if Path(name).suffix.lower() in VALID_VIDEO_EXTENSIONS]
        if videos:
            yield folder, filenames, videos


def write_report(output, filename, columns, rows):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", newline="", encoding="utf-8", dir=output, delete=False
    ) as stream:
        temporary = Path(stream.name)
        try:
            writer = csv.writer(stream)
            writer.writerow(columns)
            writer.writerows(rows)
            stream.close()
            temporary.replace(output / filename)
        finally:
            temporary.unlink(missing_ok=True)


def print_summary(label, counts, output):
    print(f"\n=== {label} AUDIT SUMMARY ===")
    for key, count in sorted(counts.items()):
        print(f"{key}: {count}")
    print(f"Reports saved to: {output}")
