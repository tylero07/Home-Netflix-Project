#!/usr/bin/env python3
"""
Movie sorter (menu UI)

Sorts movies into:
  DEST/movies/<LETTER>/<Title (Year)>/<Title (Year)>.ext

- Excludes extras/ and BONUS_FEATURES/ from independent sorting
- Skips TV episodes (SxxExx)
- If video is inside a "single-movie folder" (video + sidecars + BONUS_FEATURES only),
  moves/renames the whole folder as the movie folder.
- Dry-run by default; writes CSV plan; APPLY only on explicit confirmation.
"""
import ctypes
import sys
import tempfile
import pydoc
import csv
import re
from dataclasses import dataclass
from pathlib import Path
import os
from typing import Iterator, Iterable, Set, List, Tuple
import errno



EXTRAS_DIRS = {"bonus_features", "extras"}
IGNORE_DIRS = EXTRAS_DIRS | {".git", "__pycache__", "reports"}
VALID_VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".m2ts"}
SIDECAR_EXTENSIONS = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".nfo"}
ARTWORK_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
ARTWORK_SUFFIXES = ("-poster", "-fanart")
NEEDS_ATTENTION_DIR = "NEEDS_ATTENTION"
MACOS_SYSTEM_DIRS = {
    ".spotlight-v100",
    ".fseventsd",
    ".trashes",
    ".temporaryitems",
    ".documentrevisions-v100",
}

TRASH_FILES = {".ds_store", "thumbs.db"}
TRASH_PREFIXES = {"._"}  # AppleDouble

# include .mvi here as "weird"

TV_EP_RE = re.compile(r"\bS\d{1,2}E\d{1,2}\b", re.IGNORECASE)


# -------------------- Core planner types --------------------

@dataclass
class MoveItem:
    original: Path
    proposed: Path
    action: str  # mkdir / move_video / move_sidecar / move_folder


# -------------------- Helpers --------------------
def walk_files(root: Path, *, ignore_dir_names: Iterable[str] = ()) -> Iterator[Path]:
    root = Path(root)
    ignore: Set[str] = {n.lower() for n in ignore_dir_names}
    ignore |= {d.lower() for d in MACOS_SYSTEM_DIRS}   # <-- add here

    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        dirnames[:] = [d for d in dirnames if d.lower() not in ignore]
        for fn in filenames:
            yield Path(dirpath) / fn

def clear_screen() -> None:
    os.system("cls" if os.name == "nt" else "clear")

C_RESET  = "\033[0m"
C_GREEN  = "\033[32m"
C_RED    = "\033[31m"
C_YELLOW = "\033[33m"

def colorize(text: str, color: str) -> str:
    return f"{color}{text}{C_RESET}"

def is_trash_file(p: Path) -> bool:
    n = p.name.lower()
    return n in TRASH_FILES or any(n.startswith(pref) for pref in TRASH_PREFIXES)

def is_bonus_dir(p: Path) -> bool:
    return p.is_dir() and p.name.lower() in EXTRAS_DIRS

def status_line(label: str, path: Path | None, ok: bool, warn: bool = False) -> str:
    if not path:
        return f"{label}: (not set)"
    s = str(path)
    if ok:
        return f"{label}: {colorize(s, C_GREEN)}"
    if warn:
        return f"{label}: {colorize(s, C_YELLOW)}"
    return f"{label}: {colorize(s, C_RED)}"

def is_tv_episode_name(name: str) -> bool:
    return bool(TV_EP_RE.search(name))


def is_in_bonus_features(path: Path) -> bool:
    return any(part.lower() in EXTRAS_DIRS for part in path.parts)



def bucket_letter(title_base: str) -> str:
    for ch in title_base:
        if ch.isalpha():
            return ch.upper()
        if ch.isdigit():
            return "#"
    return "_"


def resolve_collision_path(target: Path) -> Path:
    """If file target exists, append ' - dupN' before extension."""
    if not target.exists():
        return target
    base = target.with_suffix("")
    ext = target.suffix
    for i in range(1, 1000):
        cand = Path(f"{base} - dup{i}{ext}")
        if not cand.exists():
            return cand
    raise RuntimeError(f"Too many file collisions for {target}")


def resolve_collision_dir(target: Path) -> Path:
    """If folder target exists, append ' - dupN'."""
    if not target.exists():
        return target
    for i in range(1, 1000):
        cand = Path(str(target) + f" - dup{i}")
        if not cand.exists():
            return cand
    raise RuntimeError(f"Too many folder collisions for {target}")

def iter_all_files(root: Path) -> List[Path]:
    return [
        path for path in walk_files(root, ignore_dir_names=IGNORE_DIRS)
        if path.is_file() and not path.is_symlink()
    ]

def iter_video_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for p in walk_files(root, ignore_dir_names=IGNORE_DIRS):
        if p.is_file() and p.suffix.lower() in VALID_VIDEO_EXTENSIONS:
            out.append(p)
    return sorted(out)

def build_video_stem_index(source_root: Path) -> dict[Path, set[str]]:
    """
    Map directory -> set of video stems in that directory.
    Used to decide if a sidecar is orphaned (no matching video stem).
    """
    videos = iter_video_files(source_root)

    idx: dict[Path, set[str]] = {}
    for v in videos:
        idx.setdefault(v.parent, set()).add(v.stem)
    return idx

def ext_bucket_name(p: Path) -> str:
    """
    Bucket by the LAST suffix only:
      Movie.eng.srt  -> "srt"
      junk.something.mkv123 -> "mkv123"
      no suffix -> "_noext"
    """
    if not p.suffixes:
        return "_noext"
    return p.suffix.lower().lstrip(".")


def build_needs_attention_plan(
    source_root: Path,
    dest_root: Path,
    handled_sources: set[Path],
) -> List[MoveItem]:
    """
    Move anything NOT handled into DEST/NEEDS_ATTENTION/...
    Buckets:
      - orphaned_sidecars
      - mvi
      - other_files
    Preserves relative parent structure under the bucket.
    """
    plan: List[MoveItem] = []

    all_files = iter_all_files(source_root)
    all_files.sort()

    base_na = dest_root / NEEDS_ATTENTION_DIR

    for p in all_files:
        if p in handled_sources:
            continue

        rel_parent = p.parent.relative_to(source_root)  # mirror structure

        # Bucket selection
        # Bucket by last extension only (optionally split out trash)
        if is_trash_file(p):
            ext_bucket = "_trash"     # optional
        else:
            ext_bucket = ext_bucket_name(p)

        target_dir = base_na / ext_bucket / rel_parent
        plan.append(MoveItem(original=target_dir, proposed=target_dir, action="mkdir"))

        proposed = resolve_collision_path(target_dir / p.name)
        plan.append(MoveItem(original=p, proposed=proposed, action="move_attention"))


    # de-dupe mkdirs
    seen = set()
    out: List[MoveItem] = []
    for item in plan:
        if item.action == "mkdir":
            k = str(item.proposed)
            if k in seen:
                continue
            seen.add(k)
        out.append(item)

    return out
def is_single_movie_folder(folder: Path) -> bool:
    """
    True if folder contains:
      - exactly 1 video (non-TV episode)
      - any number of sidecars
      - optionally a BONUS_FEATURES directory
      - optionally trash files (.DS_Store, ._*)
    and nothing else.
    """
    if not folder.is_dir():
        return False

    video_files = []
    for p in folder.iterdir():
        if p.is_file() and p.suffix.lower() in VALID_VIDEO_EXTENSIONS and not is_tv_episode_name(p.name):
            video_files.append(p)

    if len(video_files) != 1:
        return False

    # validate everything else in folder is allowed
    for p in folder.iterdir():
        if p.is_symlink():
            return False
        if p == video_files[0]:
            continue

        if is_bonus_dir(p):
            continue

        if p.is_file():
            if is_trash_file(p):
                continue

            suffixes = {s.lower() for s in p.suffixes}
            if suffixes & SIDECAR_EXTENSIONS or p.suffix.lower() in ARTWORK_EXTENSIONS:
                continue

        # anything else breaks the "single movie folder" assumption
        return False

    return True



def find_sidecars(video_file: Path) -> List[Path]:
    parent = video_file.parent
    stem = video_file.stem
    out: List[Path] = []

    for p in parent.iterdir():
        if not p.is_file() or p.is_symlink() or is_in_bonus_features(p):
            continue

        if p.suffix.lower() in ARTWORK_EXTENSIONS and p.stem in {
            stem + suffix for suffix in ARTWORK_SUFFIXES
        }:
            out.append(p)
            continue

        # exact stem or stem.<something>
        if p.stem != stem and not p.name.startswith(stem + "."):
            continue

        if any(s.lower() in SIDECAR_EXTENSIONS for s in p.suffixes):
            out.append(p)

    return out



# ---- Replace this later by importing your normalizer's create_new_base ----
def create_new_base(file: Path) -> str:
    # Assumes already normalized: "Title (Year).ext"
    return file.stem
# ------------------------------------------------------------------------


def build_sort_plan(source_root: Path, dest_root: Path) -> List[MoveItem]:
    plan: List[MoveItem] = []

    videos = iter_video_files(source_root)

    videos.sort()

    seen_movie_folders = set()

    for vid in videos:
        if is_tv_episode_name(vid.name) or vid.is_symlink():
            continue
        parent = vid.parent

        # Single-movie folder: move the folder as the movie directory
        if parent != source_root and is_single_movie_folder(parent):
            if str(parent) in seen_movie_folders:
                continue
            seen_movie_folders.add(str(parent))

            base = create_new_base(vid)
            letter = bucket_letter(base)

            dest_movie_dir = dest_root / "Movies" / letter / base
            dest_movie_dir = resolve_collision_dir(dest_movie_dir)

            plan.append(MoveItem(
                original=parent,
                proposed=dest_movie_dir,
                action="move_folder"
            ))
            continue

        # Loose movie: mkdir + move file + move sidecars
        base = create_new_base(vid)
        letter = bucket_letter(base)

        movie_dir = dest_root / "Movies" / letter / base
        plan.append(MoveItem(original=movie_dir, proposed=movie_dir, action="mkdir"))

        proposed_vid = resolve_collision_path(movie_dir / (base + vid.suffix.lower()))
        plan.append(MoveItem(original=vid, proposed=proposed_vid, action="move_video"))

        for sc in find_sidecars(vid):
            tail = sc.name[len(vid.stem):]
            proposed_sc = resolve_collision_path(movie_dir / (base + tail))
            plan.append(MoveItem(original=sc, proposed=proposed_sc, action="move_sidecar"))

    # De-dupe mkdir entries
    seen = set()
    deduped: List[MoveItem] = []
    for item in plan:
        if item.action == "mkdir":
            key = str(item.proposed)
            if key in seen:
                continue
            seen.add(key)
        deduped.append(item)

    return deduped


def write_sort_csv(plan: List[MoveItem], csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["action", "original", "proposed"])
        for item in plan:
            w.writerow([item.action, str(item.original), str(item.proposed)])

def rename_exclusive(source: Path, destination: Path) -> None:
    """Rename atomically, failing if the destination already exists."""
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rename = libc.renamex_np
        arguments = (os.fsencode(source), os.fsencode(destination), 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        rename = libc.renameat2
        arguments = (-100, os.fsencode(source), -100, os.fsencode(destination), 1)
        # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise OSError(errno.ENOTSUP, "Exclusive rename is unavailable on this platform")

    if rename(*arguments) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(source), None, str(destination))


def apply_sort_plan(plan: List[MoveItem], *, manifest_dir: Path) -> Path:
    """Apply an approved plan once and journal changes for reverse-order recovery."""
    targets: set[Path] = set()
    sources: set[Path] = set()
    moves = [item for item in plan if item.action != "mkdir"]
    order = {"move_folder": 0, "move_sidecar": 1, "move_video": 2, "move_attention": 3}
    moves.sort(key=lambda item: order[item.action])

    for item in moves:
        source, destination = item.original.absolute(), item.proposed.absolute()
        if source in sources or destination in targets:
            raise ValueError(f"Repeated source or destination: {source} -> {destination}")
        if not source.exists():
            raise FileNotFoundError(f"Missing source: {source}")
        if os.path.lexists(destination):
            raise FileExistsError(f"Destination already exists: {destination}")
        for path in (source, destination.parent):
            if any(part.is_symlink() for part in (path, *path.parents)):
                raise ValueError(f"Symlink in move path: {path}")
        if destination.is_relative_to(source):
            raise ValueError(f"Destination is inside the source: {destination}")
        sources.add(source)
        targets.add(destination)

    with tempfile.NamedTemporaryFile(
        mode="w", newline="", encoding="utf-8", prefix="sort-rollback-",
        suffix=".csv", dir=manifest_dir, delete=False,
    ) as manifest:
        manifest_path = Path(manifest.name)
        print(f"Rollback manifest: {manifest_path}")
        writer = csv.writer(manifest)
        writer.writerow(["state", "action", "original", "proposed"])

        def record(state: str, action: str, source: Path | str, destination: Path) -> None:
            writer.writerow([state, action, source, destination])
            manifest.flush()
            os.fsync(manifest.fileno())

        for item in moves:
            source, destination = item.original.absolute(), item.proposed.absolute()
            missing_parents = []
            parent = destination.parent
            while not parent.exists():
                missing_parents.append(parent)
                parent = parent.parent

            for directory in reversed(missing_parents):
                record("pending", "mkdir", "", directory)
                directory.mkdir()
                record("complete", "mkdir", "", directory)

            record("pending", item.action, source, destination)
            try:
                rename_exclusive(source, destination)
            except OSError:
                record("failed", item.action, source, destination)
                raise
            record("complete", item.action, source, destination)

    return manifest_path


# -------------------- Menu / UI --------------------

def count_dir_stats(dirpath: Path) -> Tuple[int, int]:
    """(subdir_count, video_count) non-recursive for speed."""
    subdirs = 0
    videos = 0
    try:
        for p in dirpath.iterdir():
            try:
                if p.is_dir():
                    subdirs += 1
                elif p.is_file() and p.suffix.lower() in VALID_VIDEO_EXTENSIONS:
                    videos += 1
            except PermissionError:
                # Can't stat this entry; ignore it
                continue
    except PermissionError:
        # Can't list this directory at all
        return (0, 0)
    return subdirs, videos


def list_dirs_numbered(cwd: Path) -> List[Path]:
    

    dirs: List[Path] = []
    try:
        # Only include dirs we can actually access enough to browse
        for p in cwd.iterdir():
            try:
                if p.is_dir() and p.name.lower() not in MACOS_SYSTEM_DIRS:
                    dirs.append(p)
            except PermissionError:
                continue

    except PermissionError:
        print("\nFolders:")
        print("  0) .. (up one level)")
        print("  (No permission to list this directory.)")
        return []

    dirs.sort()

    print("\nFolders:")
    print("  0) .. (up one level)")
    for i, d in enumerate(dirs, start=1):
        subdir_count, video_count = count_dir_stats(d)
        print(f"  {i}) {d.name}/ [{subdir_count} dirs | {video_count} videos]")
    return dirs


def select_directory(start: Path) -> Path:
    cwd = start.resolve()
    while True:
        clear_screen()
        print(f"Current: {cwd}")
        dirs = list_dirs_numbered(cwd)
        print("\nOptions: r=refresh, m=manual path, b=back/confirm")
        sel = input("Select #: ").strip().lower()

        if sel == "b":
            return cwd
        if sel == "r":
            continue
        if sel == "0":
            if cwd.parent != cwd:
                cwd = cwd.parent
            continue
        if sel == "m":
            raw = input("Enter absolute or relative path: ").strip()
            maybe = (cwd / raw).expanduser().resolve() if not Path(raw).is_absolute() else Path(raw).expanduser().resolve()
            if maybe.exists() and maybe.is_dir():
                cwd = maybe
            else:
                input(f"Invalid dir: {maybe} (enter)")
            continue

        if sel.isdigit():
            idx = int(sel)
            if 1 <= idx <= len(dirs):
                cwd = dirs[idx - 1]
            else:
                input("Invalid selection. (enter)")
        else:
            input("Invalid input. (enter)")


def validate_paths(source: Path, dest: Path) -> List[str]:
    issues = []
    if not source.exists() or not source.is_dir():
        issues.append("SOURCE does not exist or is not a directory.")
    if not dest.exists() or not dest.is_dir():
        issues.append("DEST does not exist or is not a directory.")
    # prevent dest inside source (or same)
    try:
        src = source.resolve()
        dst = dest.resolve()
        if dst == src:
            issues.append("DEST cannot be the same as SOURCE.")
        if dst.is_relative_to(src):
            issues.append("DEST cannot be inside SOURCE (would re-ingest moved files).")
    except Exception:
        # is_relative_to may fail on older python / weird paths
        pass
    return issues


def pager(text: str) -> None:
    """
    Use system pager (like 'less') when available.
    Controls: q to quit, arrows/pgup/pgdn/space to scroll.
    """
    pydoc.pager(text)



def plan_to_lines(plan: List[MoveItem], changes_only: bool) -> List[str]:
    out = []
    for item in plan:
        if changes_only and item.action == "mkdir":
            continue
        out.append(f"[{item.action}] {item.original} -> {item.proposed}")
    return out


def print_menu(source: Path | None, dest: Path | None) -> None:
    # Validity checks (only if both set)
    src_ok = bool(source and source.exists() and source.is_dir())
    dst_ok = bool(dest and dest.exists() and dest.is_dir())

    pair_ok = False
    pair_warn = False

    if src_ok and dst_ok and source and dest:
        issues = validate_paths(source, dest)
        if not issues:
            pair_ok = True
        else:
            # treat as "warn" if the only problem is something like dest inside source
            pair_warn = True

    print("Movie Sorter Menu\n")

    # if individually ok but pair invalid, show yellow to nudge you
    src_color_ok = src_ok and (pair_ok or not pair_warn)
    dst_color_ok = dst_ok and (pair_ok or not pair_warn)

    print(status_line("SOURCE", source, src_color_ok, warn=(src_ok and pair_warn)))
    print(status_line("DEST  ", dest, dst_color_ok, warn=(dst_ok and pair_warn)))
    print()

    print("1) Set SOURCE (browse)")
    print("2) Set DEST (browse)")
    print("3) Scan movie sort (dry-run) + write CSV plan")
    print("4) View movie sort plan (changes-only / all) in pager")
    print("5) Apply movie sort plan")
    print("6) Scan NEEDS_ATTENTION sweep (dry-run) + write CSV plan")
    print("7) View NEEDS_ATTENTION plan (pager)")
    print("8) Apply NEEDS_ATTENTION sweep")
    print("9) Exit")



def handled_sources_from_plan(plan: List[MoveItem], source_root: Path) -> Set[Path]:
    handled: Set[Path] = set()

    for item in plan:
        if item.action in {"move_video", "move_sidecar"}:
            handled.add(item.original)

        elif item.action == "move_folder":
            # everything inside that folder is considered handled
            folder = item.original
            try:
                for p in folder.rglob("*"):
                    if p.is_file():
                        handled.add(p)
            except Exception:
                pass

    return handled

def interactive_menu() -> None:
    
    sort_applied = False
    cwd = Path.cwd()
    source: Path | None = None
    dest: Path | None = None

    last_plan: List[MoveItem] = []
    last_applied_plan: List[MoveItem] = []


    last_report_path: Path = (cwd / "sort_plan.csv").resolve()
    last_attention_plan: List[MoveItem] = []
    last_attention_report: Path = (cwd / "needs_attention_plan.csv").resolve()

    while True:
        clear_screen()
        print_menu(source, dest)
        choice = input("\nEnter number: ").strip()

        if choice in {"1", "2"}:
            if choice == "1":
                source = select_directory(cwd).resolve()
            else:
                dest = select_directory(cwd).resolve()
            last_plan = []
            last_applied_plan = []
            last_attention_plan = []
            sort_applied = False

        elif choice == "3":
            if source is None or dest is None:
                input("Set SOURCE and DEST first. (enter)")
                continue

            issues = validate_paths(source, dest)
            if issues:
                clear_screen()
                print("Path issues:\n")
                for x in issues:
                    print(f"- {x}")
                input("\nFix and try again. (enter)")
                continue

            last_plan = build_sort_plan(source, dest)
            write_sort_csv(last_plan, last_report_path)
            last_attention_plan = []  # invalidate until re-scan
            input(f"Scan complete. Items in plan: {len(last_plan)}\nCSV: {last_report_path}\n(enter)")

        elif choice == "4":
            if not last_plan:
                input("No plan yet. Run Scan first. (enter)")
                continue
            clear_screen()
            mode = input("View (1) changes-only or (2) all entries? ").strip()
            changes_only = (mode != "2")
            lines = plan_to_lines(last_plan, changes_only=changes_only)
            pager("\n".join(lines) + "\n")

        elif choice == "5":
            if not last_plan:
                input("Nothing to apply. Run Scan first. (enter)")
                continue

            issues = validate_paths(source, dest)
            if issues:
                clear_screen()
                print("Path issues:\n")
                for x in issues:
                    print(f"- {x}")
                input("\nFix and try again. (enter)")
                continue

            clear_screen()
            print(f"About to APPLY {len(last_plan)} actions.")
            print(f"SOURCE: {source}")
            print(f"DEST:   {dest}")
            confirm = input("\nType YES to confirm: ").strip()
            if confirm != "YES":
                input("Cancelled. (enter)")
                continue

            approved_plan, last_plan = last_plan, []
            last_applied_plan = []
            last_attention_plan = []
            sort_applied = False
            try:
                apply_sort_plan(approved_plan, manifest_dir=cwd)
            except (OSError, ValueError) as error:
                input(f"Apply stopped. Review any rollback manifest before rescanning.\n{error}\n(enter)")
                continue
            sort_applied = True
            last_applied_plan = approved_plan
            input("Applied. (enter)")


        elif choice == "6":
            if source is None or dest is None:
                input("Set SOURCE and DEST first. (enter)")
                continue

            issues = validate_paths(source, dest)
            if issues:
                clear_screen()
                print("Path issues:\n")
                for x in issues:
                    print(f"- {x}")
                input("\nFix and try again. (enter)")
                continue

            if not sort_applied:
                input("Apply movie sort first (option 5) before sweeping leftovers. (enter)")
                continue

            if not last_applied_plan:
                input("No applied plan saved. Run scan (3) then apply (5) first. (enter)")
                continue

            handled = handled_sources_from_plan(last_applied_plan, source)
            last_attention_plan = build_needs_attention_plan(source, dest, handled)
            write_sort_csv(last_attention_plan, last_attention_report)

            input(
                f"NEEDS_ATTENTION scan complete. Items: {len(last_attention_plan)}\n"
                f"CSV: {last_attention_report}\n(enter)"
            )



        elif choice == "7":
            if not last_attention_plan:
                input("No NEEDS_ATTENTION plan yet. Run option 6 first. (enter)")
                continue
            clear_screen()
            lines = plan_to_lines(last_attention_plan, changes_only=False)
            pager("\n".join(lines) + "\n")

        elif choice == "8":
            if not last_attention_plan:
                input("Nothing to apply. Run option 6 first. (enter)")
                continue

            issues = validate_paths(source, dest)
            if issues:
                clear_screen()
                print("Path issues:\n")
                for x in issues:
                    print(f"- {x}")
                input("\nFix and try again. (enter)")
                continue

            clear_screen()
            print(f"About to APPLY {len(last_attention_plan)} NEEDS_ATTENTION actions.")
            print(f"SOURCE: {source}")
            print(f"DEST:   {dest}")
            confirm = input("\nType YES to confirm: ").strip()
            if confirm != "YES":
                input("Cancelled. (enter)")
                continue

            approved_plan, last_attention_plan = last_attention_plan, []
            try:
                apply_sort_plan(approved_plan, manifest_dir=cwd)
            except (OSError, ValueError) as error:
                input(f"Apply stopped. Review any rollback manifest before rescanning.\n{error}\n(enter)")
                continue
            input("Applied. (enter)")

        elif choice == "9":
            clear_screen()
            print("Exiting.")
            return
        
        else:
            input("Invalid choice. (enter)")


if __name__ == "__main__":
    interactive_menu()
