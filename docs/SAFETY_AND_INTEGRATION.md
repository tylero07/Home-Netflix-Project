# Safety findings and integration plan

**Review date:** 2026-12-01. Based on the uploaded `PythonScraper.zip` and the live home-lab test results supplied in this conversation. Nothing in this document indicates the legacy programs were executed against production during this review.

## High-priority findings in existing code

1. **`sort_movies.py` confirmation bug — fixed locally.** Options 5 and 8 require separate `YES` confirmations and each invokes apply once. Changing either directory clears the saved plans.
2. **`sort_movies.py` overwrite behavior — fixed locally.** Apply uses exclusive rename for files and directories. It stops on conflicts or errors and records changes in a rollback manifest.
3. **`name_normalizor.py` identity and collision checks — tested locally.** The plan requires a movie NFO with a title, release year and IMDb or TMDb ID, and checks for corroboration in the video filename. Multiple videos in the same folder, shared identities and occupied sidecar targets go to review. This is a conservative offline check. Provider lookup and canonical folder renaming remain pending.
4. **`file_cleanup.py` duplicate reporting — tested locally.** Options 4 and 5 report full SHA-256 matches among same-size videos. Duplicate deletion and a separately approved cleanup manifest remain pending.
5. **Legacy extras convention.** Current files use `BONUS_FEATURES` exclusions. Live library conventions use `extras/` (Jellyfin; Zidoo exclusions configured). Update tests and exclusions in each legacy script before production use.
6. **Python compatibility.** `sort_movies.py`, `name_normalizor.py`, etc. contain Python 3.10+ annotations. The Synology available in the conversation runs Python 3.8.15. Keep read-only analysis on Ubuntu/macOS and use a deliberately compatible NAS publishing entry point, or upgrade the runtime only after planning/testing.
7. **No verified transactional rollback across this codebase.** CSV plans are not operation journals; provide preconditions, per-file recording, fail-closed collision checks, and tested restoration of changed paths, including on interrupted copies.

## Ownership and target integration

Do not start a separate parallel product. Add the following reviewed modules gradually, retaining existing names until regression tests exist:

```text
PythonScraper/
  README.md
  file_cleanup.py          # existing: read-only quality/variant reporting to retain
  name_normalizor.py       # existing: reuse token parsing only when appropriate
  sort_movies.py           # existing: fix unsafe menu before using Apply
  show_name_normal.py      # existing: TV-only workflows
  scripts/                 # read-only audit commands
    audit_library.py       # sidecar audit and copy proposals
    audit_naming.py        # movie naming audit
    normalize_library.py   # proposed coordinated, dry-run-first movie renamer
    migrate_metadata.py    # bring over NAS-side reviewed publisher (Python 3.8)
    verify_duplicates.py  # proposed SHA-256 comparison
  tests/                   # regression tests with synthetic files
  docs/
    README-legacy.md
    SAFETY_AND_INTEGRATION.md
```

Run the integrated audits together with `python3 -m scripts.audit`. The naming and metadata CSVs retain their original filenames and schemas.

## Workflow contracts

| Stage | Inputs | Writes? | Acceptance requirement |
| --- | --- | --- | --- |
| Library audit | NAS read-only movie tree | Reports only, on Ubuntu | Count video/NFO/artwork; flag invalid or missing identity |
| Naming audit | NFO title/year, provider IDs, video/folder stems | Reports only | Flag wrong movie, collision, duplicates, multi-version, bucket discrepancies |
| Identity review | Ambiguous NFOs, IDs, examples | Approved decisions, no video changes | Correct title and year corroborated; no silent guess |
| Naming apply | Approved naming manifest | NAS paths | Refuse collision, preserve media and sidecars, log rollback, retest clients |
| Metadata apply | **Regenerated** metadata plan after naming | NAS sidecars only | NFO/pictures valid, no overwrite, checksums match |
| Verification | NAS + Jellyfin + Zidoo | Report only | Re-audit, no wrong association, correct playback/discovery |
| Exceptions | Multi-version, unresolved `dup1`, missing year/ID | Review queue | Never silently deleted or mislabeled |

## Previously completed work — do not repeat

- Shared video-stem NFO and poster naming demonstrated with one live film; poster/fanart/NFO published and confirmed visible in both Jellyfin and Zidoo.
- Existing Ubuntu NAS media share intentionally read-only; NAS-side direct SSH was used for a controlled write.
- Two malformed title-specific NFO files fixed by archiving originals and copying verified `movie.nfo` sources.
- Four full-hash-identical `dup1` video copies deleted after verification; associated orphan NFOs archived.
- Ubuntu generated `migration-plan.csv`, `review-required.csv`, `naming-audit.csv`, `naming-review.csv`. They remain **host-local** and should not be mistaken for the historical CSV files in this ZIP.
- Python 3.8.15 present on Synology; modern `scp` SFTP subsystem failed but `scp -O` worked for the earlier transfers.

## Next engineering changes

1. Fix `sort_movies.py` Apply confirmation defect and add minimal automated tests with a temporary directory that verify cancellation changes nothing.
2. The Ubuntu auditors are integrated under `scripts/` and share traversal, exclusions, and NFO parsing. A combined audit has passed against synthetic media. A fresh production audit is pending.
3. Add an identity quality gate to the naming plan: verify NFO movie title/year/provider IDs, flag suspicious discrepancies (e.g. Godzilla), distinguish different encodes/editions from bad matches.
4. Define one canonical title rule with safe filename punctuation and a bucket policy. Regenerate plans; **do not** reuse the 7,167 earlier metadata-copy paths after renaming files.
5. Pilot no-overwrite NAS rename/publish with an append-only operation manifest and tested rollback, then complete the entire validation phase before unattended ingestion.


## Sorter recovery

Each approved apply writes a separate `sort-rollback-*.csv` in the directory where the sorter was launched. The sorter currently requires a filesystem and runtime that support same-filesystem exclusive rename. Cross-filesystem moves stop with an error. Source directory cleanup is a separate operation.

For recovery, start at the bottom of the manifest. For each `complete` move, verify that the destination still contains the moved item and that the original path is free before moving it back with no overwrite. Remove each `complete` mkdir only if the recorded directory is still empty. A `failed` rename made no move. A `pending` row without a matching outcome requires checking both paths before deciding whether recovery is needed. Keep the manifest until every recorded change is accounted for.

Run the synthetic tests with `python3 -m unittest discover -s tests -v`.
