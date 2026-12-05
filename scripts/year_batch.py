#!/usr/bin/env python3
"""Preview or apply selected year-only audit rows on Synology (Python 3.8+)."""

import argparse
import csv
import ctypes
import json
import os
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".m2ts"}
PROVIDERS = {"imdb": "imdb_id", "tmdb": "tmdb_id"}


def free(path):
    if any(entry.name.casefold() == path.name.casefold() for entry in path.parent.iterdir()):
        raise ValueError(f"Destination already exists: {path}")


def regular(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular file: {path}")


def build_plan(root, audit, selected):
    with audit.open(newline="", encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    counts = {column: Counter(row[column] for row in rows) for column in PROVIDERS.values()}
    indexed = {}
    for row in rows:
        indexed.setdefault(row["current_folder"], []).append(row)

    plan = []
    seen = set()
    for key in selected:
        matches = indexed.get(key, [])
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one audit row for {key}")
        row = matches[0]
        if row["status"] != "CANDIDATE" or row["flags"] or row["nfo_source"] != "movie.nfo":
            raise ValueError(f"Not an unflagged candidate with a generic NFO: {key}")

        bucket, _, name = key.partition("/")
        title, year = row["nfo_title"], row["nfo_year"]
        if (not re.fullmatch(r"[A-Z#]", bucket) or "/" in name or name != title
                or not name or name in {".", ".."}
                or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
                or not re.fullmatch(r"(18|19|20)\d{2}", year)):
            raise ValueError(f"Unsupported title, year, or path: {key}")
        stem = f"{title} ({year})"
        old, new = root / bucket / title, root / bucket / stem
        current = row["current_video"]
        ext = Path(current).suffix
        if (ext.lower() not in VIDEO_EXTENSIONS or current != title + ext
                or row["proposed_folder"] != f"{bucket}/{stem}"
                or row["proposed_video"] != stem + ext):
            raise ValueError(f"Audit row changes more than the year: {key}")
        if not old.is_dir() or any(path.is_symlink() for path in (old, *old.parents)):
            raise ValueError(f"Invalid source folder: {old}")

        entries = list(old.iterdir())
        video = old / current
        if [path for path in entries if path.suffix.lower() in VIDEO_EXTENSIONS] != [video]:
            raise ValueError(f"Expected exactly one video in {old}")
        regular(video)
        free(new)
        free(old / (stem + ext))
        nfo = old / "movie.nfo"
        regular(nfo)
        movie = ET.parse(nfo).getroot()
        if (movie.tag.casefold() != "movie"
                or (movie.findtext("title") or "").strip() != title
                or (movie.findtext("year") or "").strip() != year):
            raise ValueError(f"NFO identity changed: {nfo}")
        for provider, column in PROVIDERS.items():
            value = row[column]
            values = {(movie.findtext(provider + "id") or "").strip()}
            values.update((node.text or "").strip() for node in movie.findall("uniqueid")
                          if node.get("type", "").casefold() == provider)
            pattern = r"tt[0-9]+" if provider == "imdb" else r"[1-9][0-9]*"
            if not re.fullmatch(pattern, value) or counts[column][value] != 1 or values - {""} != {value}:
                raise ValueError(f"Missing, changed, or shared {provider} ID: {nfo}")

        moves = [(old, new), (new / current, new / (stem + ext))]
        copies = []
        for source, suffix in (
            ("movie.nfo", ".nfo"), ("folder.jpg", "-poster.jpg"),
            ("backdrop.jpg", "-fanart.jpg"),
        ):
            path = old / source
            if source != "movie.nfo" and not os.path.lexists(path):
                print(f"Missing artwork, skipping this copy: {path}")
                continue
            regular(path)
            if path.suffix == ".jpg":
                with path.open("rb") as image:
                    if image.read(3) != b"\xff\xd8\xff":
                        raise ValueError(f"Expected JPEG: {path}")
            free(old / (stem + suffix))
            copies.append((path, new / (stem + suffix)))

        # A matching legacy sidecar might need a separate rename or review.
        extras = [p.name for p in entries if p != video and
                  p.name.casefold().startswith((title.casefold() + ".", title.casefold() + "-"))]
        if extras:
            raise ValueError(f"Existing video-stem sidecars need review in {old}: {extras}")
        destination = str(new).casefold()
        if destination in seen:
            raise ValueError(f"Repeated destination: {new}")
        seen.add(destination)
        plan.append((moves, copies))
    return plan


def exclusive_rename():
    libc = ctypes.CDLL(None, use_errno=True)
    function = getattr(libc, "renameat2", None)
    if function is None:
        raise ValueError("No-overwrite rename is unavailable on this host")
    function.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    function.restype = ctypes.c_int

    def rename(source, target):
        if function(-100, os.fsencode(source), -100, os.fsencode(target), 1):
            error = ctypes.get_errno()
            raise OSError(error, f"{source} -> {target}: {os.strerror(error)}")

    return rename


def apply_plan(plan, rename):
    # Keep the recovery journal in the first bucket, outside the moved folders.
    bucket = plan[0][0][0][0].parent
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=bucket,
                                     prefix=".year-batch-", suffix=".jsonl", delete=False) as log:
        print(f"Recovery journal: {log.name}", flush=True)

        def record(state, action, source, target):
            print(json.dumps([state, action, str(source), str(target)]), file=log, flush=True)
            os.fsync(log.fileno())

        completed = []
        try:
            with ExitStack() as staging:
                staged = {}
                for moves, copies in plan:
                    parent = moves[0][0].parent
                    temp = Path(staging.enter_context(tempfile.TemporaryDirectory(
                        prefix=".year-batch-stage-", dir=parent)))
                    for source, target in copies:
                        staged[target] = temp / target.name
                        shutil.copy2(source, staged[target])

                for moves, copies in plan:
                    for action, pairs in (("move", moves), ("copy", copies)):
                        for source, target in pairs:
                            record("pending", action, source, target)
                            if action == "move":
                                rename(source, target)
                            else:
                                os.link(staged[target], target)
                            completed.append((action, source, target))
                            record("done", action, source, target)
        except OSError as error:
            for index, (action, source, target) in enumerate(reversed(completed)):
                try:
                    if action == "move":
                        rename(target, source)
                    else:
                        parked = target.parent / f"{Path(log.name).name}.copy-{index}"
                        rename(target, parked)
                        record("parked", action, target, parked)
                        continue
                    record("restored", action, target, source)
                except OSError as rollback_error:
                    raise ValueError(f"{error}; rollback stopped: {rollback_error}; review {log.name}")
            raise ValueError(f"{error}; completed operations reversed; review {log.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("folders", nargs="+", help="Exact current_folder values from the audit")
    parser.add_argument("--root", type=Path, default=Path("/volume1/Media/movies"))
    parser.add_argument("--apply", action="store_true", help="Prompt before writing")
    args = parser.parse_args()
    try:
        plan = build_plan(args.root.absolute(), args.audit, args.folders)
        for moves, copies in plan:
            for action, pairs in (("MOVE", moves), ("COPY", copies)):
                for source, target in pairs:
                    print(f"{action} {source} -> {target}")
        if not args.apply:
            print("Preview only.")
            return
        if input("After verifying the releases, type APPLY YEAR BATCH to proceed: ").strip() != "APPLY YEAR BATCH":
            raise SystemExit("Cancelled.")
        if build_plan(args.root.absolute(), args.audit, args.folders) != plan:
            raise ValueError("Plan changed during confirmation")
        apply_plan(plan, exclusive_rename())
        print("Done. Verify the renamed titles in Jellyfin and Zidoo.")
    except (OSError, ValueError, KeyError, ET.ParseError) as error:
        raise SystemExit(f"STOP: {error}")


if __name__ == "__main__":
    main()
