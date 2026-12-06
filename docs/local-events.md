# Organize a library in place with Codex

Run these commands from the sorter checkout after setup. Close any active sorting job before scanning a new source or applying a plan. The dashboard uses a single active library.

1. Run `.venv/bin/python scripts/scan.py "/path/to/photos"` for a full scan and `.venv/bin/python scripts/dupes.py` for duplicate review. The scan also writes `work/media-index.json`. Open **Browse photos** in the dashboard to review folders and **Review duplicates** to inspect matching files.
2. Run `.venv/bin/python scripts/sheets.py` when you need visual context. Give Codex the index and relevant sheets in small batches. Look at capture dates and scene changes first. Use venue or festival calendars to corroborate identifications, and keep labels descriptive where the location or event is uncertain. Keep dates in folder names and capture times in the index. Keep items with missing capture metadata under Undated. An unreadable image needs recovery review.
3. Save optional annotations in an ignored local file such as `work/annotations.json`. Key it by the scan ID. Include only fields you know. IDs are scoped to a scan, so check the paths and hashes before reusing annotations after a rescan.

```json
{
  "24": {
    "event": "Coastal walk",
    "collection": "Weekend trip",
    "location": "Example Beach",
    "caption": "Wide shot of waves behind people walking",
    "tags": ["coast", "wide shot", "outdoors"]
  }
}
```

4. Run `.venv/bin/python scripts/events.py plan --annotations work/annotations.json --timezone Asia/Kolkata`. Omit flags you do not need. Review `work/event-plan.json` or use `--plan` with a fresh file name for revised plans. Exact and similar duplicates stay in the plan unless you separately review them. Companion files and unreadable items are skipped for manual review. Existing organized folders stay in place.
5. After authorizing the exact plan, run `.venv/bin/python scripts/events.py apply` with the same `--plan` if customized. On macOS, this renames originals on the same volume without overwriting and verifies recorded SHA-256 values. ExFAT uses the Swift compiler from the Xcode Command Line Tools for its move helper. The plan preserves old and new paths, and rerunning it verifies already completed moves. Reopen **Browse photos** to see the updated paths. Keep future imports in the intended library tree before scanning them.

## Duplicate review

Similarity is a visual review signal. The dashboard's macOS **Move to Trash** action accepts only selected exact copies and rechecks both the retained original and the selected copy. Recheck companion files or app-managed libraries before using it. The tool never empties Trash. The upstream **Start sorting** flow uses the configured labeling provider and produces sorted copies.

## Build a shortlist for a reel

Run `.venv/bin/python scripts/events.py index --annotations work/annotations.json` to refresh the index independently of sorting. It includes file paths relative to the source root, preview paths under `dashboard/data`, IDs and hashes, capture dates, dimensions, video duration when supplied by ffprobe, and optional annotations. Offset-aware dates default to UTC unless you pass `--timezone`. Unreadable entries carry a preview error. An index may contain private paths and captions and is local and ignored by Git.

Ask an AI to return a shortlist with each media ID or path, why it fits, and suggested clip timing for videos. Share only the index fields and previews needed for the project. For cuts within a video, inspect the original or additional frames because the catalog has one still preview per item.
