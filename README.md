# PythonScraper — Media Library Tools

**Status:** legacy tools under review; NAS library standardization in progress.

**Last documentation update:** December 1, 2026.

> **Production status:** Sorter approval and no-overwrite behavior have been tested with synthetic files. Production NAS use remains pending. See the [safety and integration plan](docs/SAFETY_AND_INTEGRATION.md).

## Purpose

This project is the existing toolkit for auditing, organizing, sorting, and analyzing a personally maintained media library. Its long-term role is the **library foundation** of the home-lab media pipeline: keep canonical movie files and portable metadata on the NAS, then let **Jellyfin** (Ubuntu streaming) and **Zidoo** (direct SMB playback) read the same collection.

Our current design is **validate identity → plan safe naming → review conflicts/versions → apply approved names → standardize sidecars → verify Jellyfin and Zidoo**. Do not automatically rename files merely because a scraper-provided NFO is well-formed.

The `PythonScraper` name is historical; its scripts are primarily organizers and auditors. They are **not** yet one integrated metadata scraping / publishing system.

## What exists today

| Script | Current behavior in this archive | Risk / next improvement |
| --- | --- | --- |
| `name_normalizor.py` | Dry-run movie naming plan with NFO title/year and IMDb/TMDb ID checks, plus matched sidecars | Ambiguous identities, variants and collisions go to review. Approved renames write a rollback manifest. |
| `sort_movies.py` | Interactive source→destination organization, alphabetical buckets, CSV plan, moves folders, videos and sidecars | Apply requires `YES`, uses exclusive rename, and writes a rollback manifest. NAS deployment is pending. |
| `file_cleanup.py` | Quality and variant reports, plus a read-only SHA-256 duplicate report | Legacy trash and variant cleanup actions remain separate from duplicate reporting. |
| `show_name_normal.py` | TV series / seasons / episodes naming and move plans | Separate from movie logic; moving files is supported, but hasn't been qualified for NAS deployment. |
| `bonus_test.sh`, `test_tree.sh`, `test_script.sh` | Shell scripts building/test-driving example layouts | Preserve as historical tests; inspect paths and actions before running. |
| `*_plan.csv`, `reports/*.csv` | Historical plans and observations supplied with this archive | Not live NAS truth; regenerate after any migration or rename. CSV files are ignored by the current `.gitignore`. |

The original Ubuntu auditors are integrated under `scripts/`. The NAS-side `migrate_metadata.py` publisher is separate and remains outside this repository. The audit commands produce review reports and proposed metadata copies.

## Environment and dependencies

- Existing Python scripts use Python **3.10+ syntax** (for example, `Path | None` and `tuple[...]` types). Run on macOS or a suitable Ubuntu Python environment; **do not assume** the Synology's Python 3.8.15 can run them.
- Python standard library covers most functionality. `ffprobe` / FFmpeg is optional for the quality inspections in `file_cleanup.py`. Without it, filename heuristics are less reliable.
- On Ubuntu, the movie library is readable at `/mnt/nas/Media/movies` via a **read-only** CIFS mount. On the NAS its filesystem path is `/volume1/Media/movies`. Do not change Jellyfin's read-only mount to work around a write error.
- Jellyfin on Ubuntu consumes media and local sidecars; it no longer saves NFO or artwork into the media directories. TMDb/OMDb remain configured as fallbacks. Zidoo plays directly from NAS SMB, with NFO preference and local artwork enabled.

For a correctly matched Zidoo title that is missing from its collection, see [Zidoo collection repair](docs/ZIDOO_COLLECTION_REPAIR.md).

### Run the read-only movie audits

From the repository root on Ubuntu, run both audits against the expected NAS CIFS mount:

```bash
python3 -m scripts.audit
```

By default, reports go to `~/media-pipeline-tools/reports`. For a local fixture, pass `--root /path/to/movies --output /path/to/reports`. The report directory must be outside the movie tree. Run `python3 -m scripts.audit_library` or `python3 -m scripts.audit_naming` to generate just one set of reports.

The library audit writes `migration-plan.csv` and `review-required.csv`. The naming audit writes `naming-audit.csv` and `naming-review.csv`. Review both sets and regenerate metadata plans after approved naming changes. Audit output does not authorize publishing.

### Inspect the legacy tools safely

From your local `PythonScraper` directory:

```bash
python3 --version
python3 -m py_compile name_normalizor.py sort_movies.py file_cleanup.py show_name_normal.py
```

For **interactive preview/report use only**, in a disposable test directory or a **read-only mounted** library:

```bash
python3 name_normalizor.py   # scan/preview only; do not choose Apply (menu 5)
python3 sort_movies.py      # scan/preview only; do not choose Apply (menu 5)
python3 file_cleanup.py     # reports: menu 3, 4, 6; avoid cleanup/delete actions
python3 show_name_normal.py # inspect generated plan; do not approve Apply
```

These are descriptions of available entry points, **not validated production runbooks**. Do not run against the live NAS until the safety issues, idempotency and rollback tests are addressed.

## Movie and metadata standards (validated on one live pilot)

Single-movie baseline:

```text
movies/
  G/
    Goldfinger (1964)/
      Goldfinger (1964).mkv
      Goldfinger (1964).nfo
      Goldfinger (1964)-poster.jpg
      Goldfinger (1964)-fanart.jpg
      extras/
        Behind the Scenes.mkv
```

- The **video stem** is the naming source for associated NFO and artwork; retain a supported video extension, don't force MKV conversion.
- The chosen folder/video stem is the **verified canonical movie title and release year**, not a guessed title from a filename or an arbitrary existing NFO. Known provider IDs help corroborate an identity but don't by themselves prove the video is correct.
- Old names `movie.nfo`, `folder.jpg`, `backdrop.jpg` can be copied to stem-specific names **after validation**. Keep originals during pilot and rollout; never overwrite collisions silently.
- `extras/` is the active bonus-video convention. The original README's `BONUS_FEATURES` requirement is **obsolete** for the current Jellyfin/Zidoo setup. Both are excluded by our new audit scripts, but the legacy sorting/renaming scripts currently hard-code `BONUS_FEATURES` and must be updated before reuse.
- Keep 1080p/4K and alternate editions until explicitly classified; multi-video folders are a separate workflow. Don't call them extras merely because they contain two videos.
- Proposed alphabetical bucket rule is under review; numbers are currently under `#`. Don't move folders between letter buckets until the canonical-title policy, existing collisions and client scan effects are approved.

## Current live NAS progress (2026-12-01)

These numbers come from the **separate Ubuntu/NAS audit scripts**, not the CSV artifacts contained in this ZIP.

| Finding | Observed state |
| --- | --- |
| Shared sidecar naming | Confirmed working for `10 Cloverfield Lane (2016)` in both Jellyfin and Zidoo |
| Generic NFO XML validation | 2,479/2,479 candidates parsed successfully in earlier check |
| Invalid video-specific NFOs | 2 repaired (Dune Part One and The Super Mario Bros. Movie), malformed originals archived |
| Identical ` - dup1` video pairs | 4 SHA-256-confirmed copies deleted; originals kept |
| Associated orphan NFOs | 4 archived outside scanned library |
| Other ` - dup1` videos | 33 reported with no same-named original in the folder; not approved for deletion |
| Last basic library audit | 2,620 folders, 2,754 video files, 134 multi-video folders; 7,167 proposed metadata copies; **no bulk publication** |
| Last naming audit | 2,619 folders, 2,753 video files: 621 already named, 532 naming candidates, 1,466 review folders |
| Naming flags | 623 duplicate-canonical-identity **flagged entries** (not confirmed duplicate files), 314 pre-existing targets, 221 missing/invalid years, 217 missing provider IDs |
| Known wrong identification | `1 Godzilla (2014)` NFO describes `Godzilla VS Anguirus - Part 1`; hold for identity review |
| Bond movie matching | Casino Royale/Goldfinger NFOs have usable fields/IDs, but Zidoo entries remained unmatched; do not presume metadata is incomplete |

The one-folder difference between audit snapshots has **not** been reconciled. Validate a current baseline again before production changes. The 7,167-operation report is a **pre-renaming plan**; it becomes outdated when directory or video stems change.

## Working sequence — what to do next

1. **Preserve existing software and reports.** Do not run bulk metadata `--apply` or the legacy move/rename actions yet.
2. **Review fresh audit reports** from the integrated Ubuntu auditors before preparing any NAS pilot. Keep the NAS `migrate_metadata.py` separate from read-only tooling.
3. **Repair the safety defects** in `sort_movies.py` and collision behavior in `name_normalizor.py`. Add test fixtures for cases like ` - dup1`, symlinks, existing destinations, extras, multiple versions and partial failures.
4. **Resolve naming/identity conflicts** and generate a new `naming-plan.csv` with safe/blocked review categories. Treat unknown years/IDs or radically different titles as review items.
5. **Apply a tiny, reviewed pilot** on the NAS with a rollback manifest, checking both Jellyfin and Zidoo. Regenerate metadata manifests **after** approved movie renames.
6. **Standardize remaining NFO/poster/fanart sidecars** in controlled batches; validate checksum, identity, artwork and client discovery. Keep original media and sidecars until acceptance is documented.
7. **Only then** add unattended tinyMediaManager enrichment, acquisition orchestration and Hermes supervision.

See [Safety and integration plan](docs/SAFETY_AND_INTEGRATION.md) for precise blockers and ownership boundaries.

## Project conventions

- Reports and temporary captures stay **outside** Git by default (`*.csv`, media, secrets, scratch files). Use documented synthetic fixtures for tests.
- Never commit raw media files, tokens, VPN/SMB credentials, API keys, or private NAS configuration.
- Commands labeled *preview* must be side-effect-free on the media library; commands labeled *apply* require explicit, reviewed manifests and a working rollback plan.
- Take backups/snapshots before any destructive cleanup. Different bitrate or codec alone is **not** a delete criterion; only approved, hash-identical duplicate files can enter automated deletion.

## Historical context

The original README, retained at [`docs/README-legacy.md`](docs/README-legacy.md), describes the first iteration, before the Synology migration and cross-player metadata tests. It is not the current operational guide.
