#!/usr/bin/env python3

import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

from name_normalizor import read_movie_nfo
from scripts.audit_common import audit_paths, movie_folders, print_summary, write_report

COLUMNS = [
    "status", "current_folder", "current_video",
    "nfo_source", "nfo_title", "nfo_year",
    "imdb_id", "tmdb_id",
    "proposed_folder", "proposed_video",
    "suggested_bucket", "flags"
]

def normalize(text):
    text = unicodedata.normalize("NFKD", text).casefold()
    return "".join(c for c in text if c.isalnum())

def remove_year(name):
    return re.sub(
        r"\s*\((?:18|19|20)\d{2}\)\s*$",
        "", name
    ).strip()

def filename_safe(title):
    forbidden = '<>:"/\\|?*'
    return (
        bool(title)
        and not any(c in title for c in forbidden)
        and not any(ord(c) < 32 for c in title)
        and not title.endswith((".", " "))
        and title.upper().split(".")[0] not in {
            "CON", "PRN", "AUX", "NUL",
            "COM1", "LPT1"
        }
    )

def suggested_bucket(title):
    first = title[:1].upper()
    if first.isascii() and first.isalpha():
        return first
    if first.isdigit():
        return "#"
    return "REVIEW"

def audit_naming(root, output):
    records = []
    counts = Counter()

    def add_record(folder, video="", nfo="", title="",
                   year="", imdb="", tmdb="", proposed="",
                   proposed_video="", bucket="", flags=None):
        flags = list(flags or [])
        relative = str(folder.relative_to(root))

        row = {
            "status": "",
            "current_folder": relative,
            "current_video": video,
            "nfo_source": str(nfo),
            "nfo_title": title,
            "nfo_year": year,
            "imdb_id": imdb,
            "tmdb_id": tmdb,
            "proposed_folder": proposed,
            "proposed_video": proposed_video,
            "suggested_bucket": bucket,
            "flags": flags
        }

        records.append(row)
        return row

    for folder, filenames, videos in movie_folders(root):
        counts["movie_folders"] += 1
        counts["video_files"] += len(videos)

        if len(videos) != 1:
            add_record(
                folder, flags=["MULTI_VIDEO"]
            )
            continue

        video = videos[0]
        flags = []

        if video.is_symlink():
            add_record(
                folder, video=video.name,
                flags=["SYMLINK_VIDEO"]
            )
            continue

        names = {f.casefold(): f for f in filenames}
        if len(names) != len(filenames):
            add_record(folder, video=video.name, flags=["CASE_COLLISION"])
            continue
        specific = names.get((video.stem + ".nfo").casefold())
        generic = names.get("movie.nfo")

        nfo_name = specific or generic

        if not nfo_name:
            add_record(
                folder, video=video.name,
                flags=["MISSING_NFO"]
            )
            continue

        nfo = folder / nfo_name

        try:
            title, year, ids = read_movie_nfo(nfo)
            imdb_ids = sorted(value for provider, value in ids if provider == "imdb")
            tmdb_ids = sorted(value for provider, value in ids if provider == "tmdb")
            imdb = imdb_ids[0] if imdb_ids else ""
            tmdb = tmdb_ids[0] if tmdb_ids else ""
            if len(imdb_ids) > 1 or len(tmdb_ids) > 1:
                flags.append("CONFLICTING_PROVIDER_IDS")

        except (ET.ParseError, OSError, ValueError):
            add_record(
                folder, video=video.name,
                nfo=nfo.name, flags=["INVALID_NFO"]
            )
            continue

        if not title:
            flags.append("MISSING_TITLE")

        if not re.fullmatch(r"(18|19|20)\d{2}", year):
            flags.append("MISSING_OR_INVALID_YEAR")

        if not imdb and not tmdb:
            flags.append("MISSING_PROVIDER_ID")

        if not filename_safe(title):
            flags.append("TITLE_REQUIRES_FILENAME_RULE")

        proposed_folder = ""
        proposed_video = ""
        bucket = ""

        if title and re.fullmatch(
            r"(18|19|20)\d{2}", year
        ) and filename_safe(title):

            canonical = f"{title} ({year})"
            parent = root if folder == root else folder.parent
            proposed_folder = str((parent / canonical).relative_to(root))
            proposed_video = canonical + video.suffix
            bucket = suggested_bucket(title)

            if normalize(remove_year(folder.name)) != normalize(title):
                flags.append("FOLDER_TITLE_DIFFERENCE")

            if normalize(remove_year(video.stem)) != normalize(title):
                flags.append("VIDEO_TITLE_DIFFERENCE")

            folder_year = re.search(
                r"\((\d{4})\)\s*$", folder.name
            )
            video_year = re.search(
                r"\((\d{4})\)\s*$", video.stem
            )

            if folder_year and folder_year.group(1) != year:
                flags.append("FOLDER_YEAR_CONFLICT")

            if video_year and video_year.group(1) != year:
                flags.append("VIDEO_YEAR_CONFLICT")

            parts = folder.relative_to(root).parts

            if len(parts) != 2:
                flags.append("UNEXPECTED_DIRECTORY_DEPTH")
            elif bucket != parts[0]:
                flags.append("BUCKET_REVIEW")

            if ((parent / canonical).exists() or (parent / canonical).is_symlink()) and (
                folder.name != canonical
            ):
                flags.append("TARGET_FOLDER_EXISTS")

        add_record(
            folder=folder,
            video=video.name,
            nfo=nfo.name,
            title=title,
            year=year,
            imdb=imdb,
            tmdb=tmdb,
            proposed=proposed_folder,
            proposed_video=proposed_video,
            bucket=bucket,
            flags=flags
        )

    # Detect different folders resolving to one canonical movie.
    canonical_groups = defaultdict(list)

    for row in records:
        if row["nfo_title"] and row["nfo_year"]:
            key = (
                normalize(row["nfo_title"]),
                row["nfo_year"]
            )
            canonical_groups[key].append(row)

    for group in canonical_groups.values():
        if len(group) > 1:
            for row in group:
                row["flags"].append(
                    "DUPLICATE_CANONICAL_IDENTITY"
                )

    # Assign statuses only after cross-folder checks.
    for row in records:
        flags = row["flags"]

        if flags:
            row["status"] = "REVIEW"
        elif (
            row["current_folder"] == row["proposed_folder"]
            and row["current_video"] == row["proposed_video"]
        ):
            row["status"] = "ALREADY_NAMED"
        else:
            row["status"] = "CANDIDATE"

        counts[row["status"]] += 1

        for flag in flags:
            counts["FLAG_" + flag] += 1

    for filename, rows in (
        ("naming-audit.csv", records),
        ("naming-review.csv", [row for row in records if row["status"] == "REVIEW"]),
    ):
        write_report(output, filename, COLUMNS, (
            [";".join(row[key]) if key == "flags" else row[key] for key in COLUMNS]
            for row in rows
        ))
    return counts


def main():
    root, output = audit_paths("Audit movie folder and video naming.")
    print_summary("NAMING", audit_naming(root, output), output)


if __name__ == "__main__":
    main()
