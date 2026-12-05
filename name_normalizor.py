#!/usr/bin/env python3
"""
Rename messy media filenames into a consistent format:
  Title (Year).ext

Also renames matching sidecars (subtitles, .nfo, etc.) using the same base name.
Menu-driven UI for easier navigation.
"""

import csv
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import os
from typing import Iterator, Iterable, Set, List, Optional
import subprocess

from collections import Counter
import unicodedata
import xml.etree.ElementTree as ET

from sort_movies import ARTWORK_EXTENSIONS, ARTWORK_SUFFIXES, EXTRAS_DIRS, MoveItem, apply_sort_plan

def walk_files(root: Path, *, ignore_dir_names: Iterable[str] = ()) -> Iterator[Path]:
    """
    Walk ALL nested dirs under root (top-down) and yield file Paths.
    Only prunes directories whose name matches ignore_dir_names (case-insensitive).
    """
    root = Path(root)
    ignore: Set[str] = {n.lower() for n in ignore_dir_names}

    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        # prune dirs we want to ignore (but DO NOT prune "looks-good" dirs)
        dirnames[:] = [d for d in dirnames if d.lower() not in ignore]

        for fn in filenames:
            yield Path(dirpath) / fn

IGNORE_DIRS = EXTRAS_DIRS | {".git", "__pycache__", "reports"}
TRAILING_COPY_RE = re.compile(r"""\s*(?:\(\d+\)|\d+|copy|dup\d*)\s*$""", re.IGNORECASE)
VALID_VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".m2ts"}
SIDECAR_EXTENSIONS = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".nfo"}
MEDIA_EXTS = {e.lower() for e in VALID_VIDEO_EXTENSIONS}
SIDECAR_EXTS = {e.lower() for e in SIDECAR_EXTENSIONS}
KNOWN_JUNK_NAMES = {
    "480p","720p","1080p","2160p","4k","uhd",
    "x264","x265","h264","h265","hevc",
    "bluray","bdrip","brrip","remux","web","webrip","webdl","hdrip","dvdrip","hdtv",
    "hdr","hdr10","hdr10+","dv","dolbyvision",
    "aac","ac3","eac3","dd","ddp","dts","dtshd","truehd","atmos",
    "5.1","7.1","2.0",
    "yify","rarbg",
    "unrated","proper","repack", "dl", "web-dl", "webrip", "hdrip", "brrip", "dvdrip",  
    "copy", "sample",
    "jyk", "rarbg", "ettv", "evo"
}

PROPER_YEAR_FORMATS = re.compile(r"^(19\d{2}|20\d{2})$")
PARSE_ON = re.compile(r"[.\-_\s\[\]\(\)\{\};:,]+")
CURRENT_YEAR = datetime.now().year
YEAR_IN_TOKEN = re.compile(r"(19\d{2}|20\d{2})")


@dataclass
class RenameItem:
    original: Path
    proposed: Path
    action: str   # rename_video / rename_sidecar
    title: str
    year: str
    reason: str = ""

def extract_year(tok: str) -> Optional[str]:
    m = YEAR_IN_TOKEN.search(tok)
    if not m:
        return None
    y = int(m.group(1))
    if 1900 <= y <= CURRENT_YEAR:
        return m.group(1)
    return None

def is_year(tok: str) -> bool:
    if not PROPER_YEAR_FORMATS.match(tok):
        return False
    y = int(tok)
    return 1900 <= y <= CURRENT_YEAR

SPACE_RE = re.compile(r"\s+")

def normalized_name_for_ext(name: str) -> str:
    """
    Normalize filename so extension checks still work on 'file.mkv 2', 'file.mp4 (1)', etc.
    """
    n = name.strip()
    # If it ends with a normal extension already, fine
    lower = n.lower()
    for ext in MEDIA_EXTS | SIDECAR_EXTS:
        if lower.endswith(ext):
            return n
    
    # Otherwise try stripping trailing " 2", "(2)", "copy", "dup1", etc then re-check
    stripped = TRAILING_COPY_RE.sub("", n).strip()
    lower2 = stripped.lower()
    for ext in MEDIA_EXTS | SIDECAR_EXTS:
        if lower2.endswith(ext):
            return stripped

    return n  # fallback (won't match)

def iter_media_files(root: Path) -> List[Path]:
    out: List[Path] = []
    for p in walk_files(root, ignore_dir_names=IGNORE_DIRS):
        if not p.is_file():
            continue

        nn = normalized_name_for_ext(p.name).lower()
        if any(nn.endswith(ext) for ext in (MEDIA_EXTS | SIDECAR_EXTS)):
            out.append(p)

    return sorted(out)

def normalize_spaces(s: str) -> str:
    """Collapse multiple spaces into one and strip ends."""
    return SPACE_RE.sub(" ", s).strip()

def smart_title(tokens: List[str]) -> str:
    out = []
    for t in tokens:
        if re.fullmatch(r"[ivxlcdm]+", t.lower()):
            out.append(t.upper())
        else:
            out.append(t[:1].upper() + t[1:].lower() if t else t)
    # collapse any accidental multi-space
    return re.sub(r"\s+", " ", " ".join(out)).strip()

def is_same_file(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except FileNotFoundError:
        return False
    except OSError:
        # safe fallback (not perfect across mounts)
        return a.resolve() == b.resolve()

def parse_base_name(stem: str) -> tuple[str, Optional[str]]:
    raw_tokens = [t for t in PARSE_ON.split(stem) if t]
    title_tokens: List[str] = []
    year: Optional[str] = None

    for tok in raw_tokens:
        low = tok.lower()

        # skip junk after title has started
        if low in KNOWN_JUNK_NAMES and title_tokens:
            continue

        y = extract_year(tok)
        if y and title_tokens:
            year = y
            break

        if low not in KNOWN_JUNK_NAMES:
            title_tokens.append(tok)

    title = smart_title(title_tokens) if title_tokens else stem
    return title, year


def iter_files_for_rename(root: Path) -> list[Path]:
    out: list[Path] = []
    for p in walk_files(root, ignore_dir_names=IGNORE_DIRS):
        if p.is_file():
            out.append(p)
    return sorted(out)


def identity_words(value: str) -> list[str]:
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFC", value).casefold())


def path_key(path: Path) -> str:
    return unicodedata.normalize("NFC", str(path.absolute())).casefold()


def find_sidecars(video: Path, stem: str) -> list[Path]:
    sidecars = []
    for path in sorted(video.parent.iterdir()):
        if path.suffix.lower() in SIDECAR_EXTENSIONS and path.name.startswith(stem + "."):
            sidecars.append(path)
        elif path.suffix.lower() in ARTWORK_EXTENSIONS and path.stem in {
            stem + suffix for suffix in ARTWORK_SUFFIXES
        }:
            sidecars.append(path)
    return sidecars


def read_movie_nfo(nfo: Path) -> tuple[str, str, set[tuple[str, str]]]:
    if nfo.is_symlink() or not nfo.is_file():
        raise ValueError(f"Invalid NFO path: {nfo.name}")
    movie = ET.parse(nfo).getroot()
    if movie.tag.casefold() != "movie":
        raise ValueError(f"Unexpected XML root in {nfo.name}")
    title = " ".join((movie.findtext("title") or "").split())
    year = (movie.findtext("year") or "").strip()
    ids = {(node.get("type", "").casefold(), (node.text or "").strip())
           for node in movie.findall("uniqueid")}
    ids.update((provider, (movie.findtext(provider + "id") or "").strip())
               for provider in ("imdb", "tmdb"))
    return title, year, {(provider, value) for provider, value in ids if value}


def read_movie_identity(nfo: Path) -> tuple[str, str, frozenset[tuple[str, str]]]:
    title, year, ids = read_movie_nfo(nfo)
    if not identity_words(title) or not is_year(year):
        raise ValueError(f"Missing movie title or valid year in {nfo.name}")
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', title):
        raise ValueError(f"Title requires filename punctuation review: {title}")
    ids = {(provider, value) for provider, value in ids if
           (provider == "imdb" and re.fullmatch(r"tt[0-9]+", value)) or
           (provider == "tmdb" and re.fullmatch(r"[1-9][0-9]*", value))}
    if not ids or len(ids) != len({provider for provider, _ in ids}):
        raise ValueError(f"Missing or conflicting IMDb/TMDb IDs in {nfo.name}")
    return title, year, frozenset(ids)


def build_rename_plan(video_files: List[Path], include_noops: bool = False) -> List[RenameItem]:
    videos = sorted({p for p in video_files if
                     Path(normalized_name_for_ext(p.name)).suffix.lower() in MEDIA_EXTS
                     and not any(part.lower() in EXTRAS_DIRS for part in p.parts)})
    proposals = []
    plan = []
    for video in videos:
        normalized = Path(normalized_name_for_ext(video.name))
        stem = normalized.stem
        title = year = ""
        try:
            if video.is_symlink() or not video.is_file():
                raise ValueError("Video must be a regular file")
            neighbors = [
                path for path in video.parent.iterdir()
                if Path(normalized_name_for_ext(path.name)).suffix.lower() in MEDIA_EXTS
            ]
            if len(neighbors) != 1:
                raise ValueError("Multiple videos in the folder require review")
            specific = video.with_name(stem + ".nfo")
            generic = video.with_name("movie.nfo")
            nfos = [path for path in dict.fromkeys((specific, generic)) if os.path.lexists(path)]
            if not nfos:
                raise ValueError("Missing movie NFO")
            title, year, ids = read_movie_identity(nfos[0])
            for nfo in nfos[1:]:
                other_title, other_year, other_ids = read_movie_identity(nfo)
                if (identity_words(other_title) != identity_words(title) or other_year != year
                        or not ids & other_ids
                        or len(ids | other_ids) != len({provider for provider, _ in ids | other_ids})):
                    raise ValueError("Video-specific and generic NFO identities disagree")
            expected = identity_words(title) + [year]
            words = identity_words(stem)
            if words[:len(expected)] != expected:
                raise ValueError("Video filename does not corroborate the NFO title and year")
            if re.search(r"\bdup[0-9]+\b", stem, re.IGNORECASE):
                raise ValueError("Existing duplicate suffix requires review")

            base = f"{title} ({year})"
            target = video.with_name(base + normalized.suffix)
            bundle = [RenameItem(video, target, "rename_video", title, year)]
            for sidecar in find_sidecars(video, stem):
                if sidecar.is_symlink() or not sidecar.is_file():
                    raise ValueError(f"Invalid sidecar path: {sidecar.name}")
                if sidecar == generic:
                    continue
                proposed = sidecar.with_name(base + sidecar.name[len(stem):])
                bundle.append(RenameItem(sidecar, proposed, "rename_sidecar", title, year))
            if stem != base:
                current_sidecars = {item.original for item in bundle}
                for path in find_sidecars(video, base):
                    if path not in current_sidecars:
                        raise ValueError(f"Target collision: {path.name}")
            proposals.append((bundle, ids))
        except (OSError, ET.ParseError, ValueError) as error:
            plan.append(RenameItem(video, video, "review", title, year, str(error)))

    targets = Counter(path_key(item.proposed) for bundle, _ in proposals for item in bundle)
    identities = Counter(provider_id for _, ids in proposals for provider_id in ids)
    titles = Counter((tuple(identity_words(bundle[0].title)), bundle[0].year)
                     for bundle, _ in proposals)
    for bundle, ids in proposals:
        first = bundle[0]
        reason = ""
        if (any(identities[provider_id] > 1 for provider_id in ids)
                or titles[tuple(identity_words(first.title)), first.year] > 1):
            reason = "Shared movie identity requires variant review"
        else:
            for item in bundle:
                if targets[path_key(item.proposed)] > 1 or any(
                    path != item.original and path_key(path) == path_key(item.proposed)
                    for path in item.proposed.parent.iterdir()
                ):
                    reason = f"Target collision: {item.proposed.name}"
                    break
        if reason:
            plan.append(RenameItem(first.original, first.proposed, "review", first.title,
                                   first.year, reason))
            continue
        for item in bundle:
            if item.original != item.proposed:
                plan.append(item)
            elif include_noops and item == first:
                plan.append(RenameItem(item.original, item.proposed, "noop_video",
                                       item.title, item.year))
    return plan


def effective_extension_from_name(name: str) -> str:
    """
    Return the *real* media/sidecar extension from the end of a filename.
    Works even if the filename contains many dots.
    """
    lower = name.lower().strip()

    # prefer longest matches first (handles .eng.srt, .en.srt, etc)
    candidates = sorted((MEDIA_EXTS | SIDECAR_EXTS), key=len, reverse=True)

    for ext in candidates:
        if lower.endswith(ext):
            return ext
    return Path(name).suffix.lower()  # fallback

def write_plan_csv(plan: List[RenameItem], csv_path: Path) -> None:
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["action", "original", "proposed", "title", "year", "reason"])
        for item in plan:
            w.writerow([item.action, str(item.original), str(item.proposed), item.title, item.year, item.reason])


def apply_plan(plan: List[RenameItem], *, manifest_dir: Path | None = None) -> Path | None:
    actions = {"rename_video": "move_video", "rename_sidecar": "move_sidecar"}
    moves = [MoveItem(item.original, item.proposed, actions[item.action])
             for item in plan if item.action in actions]
    if moves:
        return apply_sort_plan(moves, manifest_dir=manifest_dir or Path.cwd())
    return None


def clear_screen():
    os.system('cls' if os.name == 'nt' else 'clear')

import shutil
import subprocess

def build_plan_preview(plan: List[RenameItem]) -> str:
    lines = []
    for i, item in enumerate(plan, start=1):
        lines.append(f"{i:5d}. {item.action:13s}  {item.original.name}  ->  {item.proposed.name}  {item.reason}".rstrip())
    return "\n".join(lines)

def show_in_pager(text: str) -> None:
    """
    Show text in a pager like `less`, similar to `man`.
    Falls back to printing if no pager exists.
    """
    pager = os.environ.get("PAGER")

    if not pager:
        # Prefer less if available, else more, else None
        if shutil.which("less"):
            pager = "less -R"
        elif shutil.which("more"):
            pager = "more"
        else:
            pager = ""

    if not pager:
        print(text)
        input("\n(press Enter to return)")
        return

    # Use shell=True so "less -R" works as a single string command
    proc = subprocess.Popen(pager, shell=True, stdin=subprocess.PIPE, text=True)
    try:
        proc.communicate(text)
    except KeyboardInterrupt:
        pass

def print_menu(cwd: Path) -> None:
    print("\nCurrent directory:")
    print(f"  {cwd}\n")
    print("Choose an action:")
    print("  1) List directory/Easy Folder Change")
    print("  2) Change directory Using Manual Path")
    print("  3) Scan and Prep (Will prep for rename and generate csv plan)")
    print("  4) Show planned renames (uses man pages controls)")
    print("  5) Apply renames")
    print("  6) Exit")

def plan_changes_only(plan: List[RenameItem]) -> List[RenameItem]:
    return [x for x in plan if x.action in {"rename_video", "rename_sidecar"}]

def build_noop_preview(videos_scanned: List[Path]) -> str:
    # If you don't include no-ops in the plan, this shows a quick count-only fallback
    return f"Note: no-op items aren't currently stored in the plan.\nVideos scanned: {len(videos_scanned)}\n"

def count_dir_stats(dirpath: Path) -> tuple[int, int]:
    """
    Returns (subdir_count, video_file_count)
    Non-recursive on purpose — fast and safe.
    Skips directories we can't read (PermissionError).
    """
    subdirs = 0
    videos = 0

    try:
        it = list(dirpath.iterdir())
    except PermissionError:
        return 0, 0
    except FileNotFoundError:
        return 0, 0

    for p in it:
        try:
            if p.is_dir():
                subdirs += 1
            elif p.is_file() and p.suffix.lower() in VALID_VIDEO_EXTENSIONS:
                videos += 1
        except PermissionError:
            # Some entries inside might also be protected
            continue

    return subdirs, videos




def interactive_menu(start_dir: Path) -> None:
    cwd = start_dir.resolve()
    last_plan: List[RenameItem] = []
    last_report_path = Path("rename_plan.csv").resolve()

    while True:
        clear_screen()
        print_menu(cwd)
        choice = input("Enter number: ").strip()
        clear_screen()

        if choice == "1":
            last_plan = []
            while True:
                dirs = []
                try:
                    for p in cwd.iterdir():
                        try:
                            if p.is_dir():
                                dirs.append(p)
                        except PermissionError:
                            continue
                except PermissionError:
                    dirs = []


                print("\nFolders:")
                print("  0) .. (Go to parent directory/folder)")

                for i, d in enumerate(dirs, start=1):
                    subdir_count, video_count = count_dir_stats(d)
                    print(
                        f"  {i}) {d.name}/ "
                        f"[{subdir_count} dirs | {video_count} videos]"
                    )

                print("\nOptions:")
                print("  r) refresh")
                print("  b) back to main menu")

                sel = input("Select folder #: ").strip()

                if sel.lower() == "b":
                    break
                if sel == "r":
                    continue
                if sel == "0":
                    parent = cwd.parent
                    if parent != cwd:
                        cwd = parent
                    continue

                # allow manual path entry
                if not sel.isdigit():
                    maybe = (cwd / sel).resolve()
                    if maybe.exists() and maybe.is_dir():
                        cwd = maybe
                    else:
                        print("!!!!!!!!!!!!!!Invalid selection/path!!!!!!!!!!!!!!")
                    continue

                idx = int(sel)
                if 1 <= idx <= len(dirs):
                    cwd = dirs[idx - 1]
                else:
                    print("Invalid folder number.")


        elif choice == "2":
            last_plan = []
    
            while True:
                dirs = []
                try:
                    for p in cwd.iterdir():
                        try:
                            if p.is_dir():
                                dirs.append(p)
                        except PermissionError:
                            continue
                except PermissionError:
                    dirs = []


                print("\nFolders:")
                for i, d in enumerate(dirs, start=1):
                    subdir_count, video_count = count_dir_stats(d)
                    print(f"  {i}) {d.name}/ [{subdir_count} dirs | {video_count} videos]")

    
                raw = input("Enter directory path (absolute or relative) or b to go back to menu: ").strip()
                if not raw:
                    print("No path entered.")
                    continue
                maybe = (cwd / raw).expanduser().resolve() if not Path(raw).is_absolute() else Path(raw).expanduser().resolve()
                if raw == "b":
                    break
                if maybe.exists() and maybe.is_dir():
                    cwd = maybe
                else:
                    print("Invalid directory:", maybe)
                continue

        elif choice == "3":
            files = iter_media_files(cwd)
            last_plan = build_rename_plan(files, include_noops=True)
            write_plan_csv(last_plan, last_report_path)
            print(f"Scan complete. Planned renames: {len(plan_changes_only(last_plan))}")
            print(f"CSV written to: {last_report_path}")
            input("\n(press Enter to return)")


        elif choice == "4":
            if not last_plan:
                print("No scan results yet. Run Scan first.")
                input("Press Enter to return...")
                continue

            while True:
                clear_screen()
                print("View Options:")
                print("  1) Changes only")
                print("  2) All entries")
                print("  b) Back")
                sel = input("Choose: ").strip().lower()

                if sel == "b":
                    break

                if sel == "1":
                    filtered = plan_changes_only(last_plan)
                    preview = build_plan_preview(filtered)
                    show_in_pager(preview)
                    break

                if sel == "2":
                    preview = build_plan_preview(last_plan)
                    show_in_pager(preview)
                    break

                print("Invalid choice.")
                input("Press Enter...")


                

        elif choice == "5":
            if not plan_changes_only(last_plan):
                print("Nothing to apply. Run Scan first.")
                continue
            confirm = input("Type 1 to confirm apply or 2 to cancel: ").strip()
            if confirm == "1":
                approved_plan, last_plan = last_plan, []
                try:
                    if approved_plan != build_rename_plan(iter_media_files(cwd), include_noops=True):
                        print("Scan results changed. Rescan and review the new plan.")
                        continue
                    apply_plan(approved_plan)
                except (OSError, ValueError) as error:
                    print(f"Apply stopped. Review any rollback manifest. {error}")
                else:
                    print("Renames applied.")
            else:
                print("Cancelled.")

        elif choice == "6":
            print("Exiting.")
            break

        else:
            print("Invalid choice.")


if __name__ == "__main__":
    interactive_menu(Path.cwd())
