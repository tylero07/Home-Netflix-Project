#!/usr/bin/env python3

import xml.etree.ElementTree as ET
from collections import Counter

from name_normalizor import read_movie_nfo
from scripts.audit_common import audit_paths, movie_folders, print_summary, write_report


def audit_library(root, output):
    plan = []
    review = []
    stats = Counter()

    def flag(category, path, reason):
        review.append([category, str(path), reason])
        stats[category] += 1

    def add_copy(source, target, kind, names):
        if not source.is_file() or source.is_symlink():
            return

        if target.name.casefold() in names or target.exists() or target.is_symlink():
            stats[f"{kind}_existing"] += 1
            return

        if source.suffix.lower() in {".jpg", ".jpeg"}:
            try:
                with source.open("rb") as f:
                    valid_jpeg = f.read(3) == b"\xff\xd8\xff"
            except OSError as e:
                flag("ARTWORK_ERROR", source, str(e))
                return

            if not valid_jpeg:
                flag("INVALID_JPEG", source, "Unexpected image format")
                return

        plan.append([kind, str(source), str(target)])
        stats[f"{kind}_planned"] += 1

    def validate_nfo(path):
        try:
            title, year, ids = read_movie_nfo(path)
            if not title:
                return False

            if not year:
                flag("MISSING_YEAR", path, title)

            if not ids:
                flag("MISSING_PROVIDER_ID", path, title)

            return True

        except (ET.ParseError, OSError, ValueError):
            return False

    for folder, filenames, videos in movie_folders(root):
        stats["movie_folders"] += 1
        stats["video_files"] += len(videos)

        if len(videos) != 1:
            flag("MULTI_VIDEO", folder, f"{len(videos)} video files")
            continue

        video = videos[0]
        if video.is_symlink():
            flag("SYMLINK_VIDEO", video, "Manual review")
            continue

        stem = video.stem
        names = {f.casefold(): f for f in filenames}
        if len(names) != len(filenames):
            flag("CASE_COLLISION", folder, "Multiple names differ only by case")
            continue

        generic_name = names.get("movie.nfo")
        specific_name = names.get((stem + ".nfo").casefold())

        if specific_name:
            stats["nfo_already_standardized"] += 1
            if generic_name:
                stats["both_nfo_types"] += 1

        if not specific_name and not generic_name:
            flag("MISSING_NFO", video, "No associated NFO")
            continue

        nfo_name = specific_name or generic_name
        nfo = folder / nfo_name

        if nfo.is_symlink() or not validate_nfo(nfo):
            flag("INVALID_NFO", nfo, "Invalid or unreadable movie XML")
            continue

        if not specific_name:
            add_copy(nfo, folder / f"{stem}.nfo", "NFO", names)

        for old, new, kind in [
            ("folder.jpg", f"{stem}-poster.jpg", "POSTER"),
            ("backdrop.jpg", f"{stem}-fanart.jpg", "FANART")
        ]:
            old_name = names.get(old.casefold())
            if old_name:
                add_copy(folder / old_name, folder / new, kind, names)

    write_report(output, "migration-plan.csv", ["type", "source", "destination"], plan)
    write_report(output, "review-required.csv", ["category", "path", "reason"], review)
    stats["planned_copies"] = len(plan)
    stats["review_entries"] = len(review)
    return stats


def main():
    root, output = audit_paths("Audit movie sidecars and plan metadata copies.")
    print_summary("LIBRARY", audit_library(root, output), output)


if __name__ == "__main__":
    main()
