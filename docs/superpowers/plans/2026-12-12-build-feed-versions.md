# Build feed version transitions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Each build-feed event on the site's build report page shows, per part (APK, patches, tool), what changed from which version to which, or what stayed behind and why.

**Architecture:** The builder records `previous` (versions published before the run) in each report entry; the site's feed renders per-part rows from `previous`/`used`/`newest`/`behind`.

**Tech Stack:** Python 3, unittest/pytest, static site generator `scripts/build_site.py`, CSS in `docs/assets/site.css`.

**Spec:** `docs/superpowers/specs/2026-12-12-build-feed-versions-design.md`

## Global Constraints
- Bilingual text via `T(ru, en)`; versions through `esc()`.
- Entries without `previous` (old history) must render as today (no crash, no transitions).
- Tool row only when it changed or is behind. Collapsed "checked, nothing new" stays one line per day.
- Bump `ASSET_VERSION` in `scripts/build_site.py` when CSS changes.

## Review Focus
- Entry has no `previous` / empty `used`: renders old way.
- First-ever publish (previous empty, used set): show "new: X", not "'' → X".
- Status `failed` with `used` empty: no `→` with empty side.
- Versions with `<`/`&`: escaped.
- Same version on a part: shown grey, no arrow.

---

### Task 1: Record `previous` in report entries

**Files:** Modify `src/build_report.py`; Test `tests/test_build_report.py`

**Interfaces:** Produces: entry key `previous: {app_version, patch_version, cli}` = `_published_used()` (empty keys dropped), written by `finish()` for every status.

- [ ] **Step 1:** Add test `test_entry_records_previous_published_versions`: with `ENV`, after `note_used("2026.49.0","2.5.0","morphe-desktop@2.6.4")` and `finish(..., "published")`, assert `entry["previous"] == {"app_version": "2026.48.0", "patch_version": "2.4.0", "cli": "morphe-desktop 2.6.3"}` and `entry["used"]["app_version"] == "2026.49.0"`; also for `skipped`, `previous == used`. Update the module docstring entry field list.
- [ ] **Step 2:** Run `python -m pytest tests/test_build_report.py -q`; expect the new test FAILS (KeyError).
- [ ] **Step 3:** In `finish()`, add `"previous": _published_used()` to `entry` (compute once before `used`).
- [ ] **Step 4:** Run the same command; expect all PASS.
- [ ] **Step 5:** Commit `Record previously published versions in build report entries`.

### Task 2: Render per-part version rows in the feed

**Files:** Modify `scripts/build_site.py` (`build_events`, `build_history_item`, `build_feed`, `ASSET_VERSION`), `docs/assets/site.css`; Test `tests/test_build_site.py`

**Interfaces:**
- Produces: `version_rows(ev) -> list[tuple[str, str, str]]` (kind, label_key, html) where kind is `up` (previous != used), `same`, or `behind`; `build_events` events gain `previous`, `used`, `newest` (dicts) and `behind` (list), copied from the report entry.
- Consumes: entry fields from Task 1; `behind_reason(b)` for reasons; `_ver`-style escaping.

- [ ] **Step 1: Tests** in `tests/test_build_site.py`, in the feed test class: 
  - `test_feed_shows_update_transition`: published event with `previous {app_version "1.286.0", patch_version "2.29.0"}`, `used {1.287.0, 2.29.1}` -> `build_feed` html contains `1.286.0 → 1.287.0` and `2.29.0 → 2.29.1`.
  - `test_feed_shows_not_updated_with_reason`: skipped/failed entry with `used 355.9`, `newest 355.10`, `behind [{"part":"app","used":"355.9","newest":"355.10","code":"patch-failed","failed_patches":["Hook X"]}]` -> html contains `355.9`, `355.10`, `Hook X`, class `vr-behind`.
  - `test_feed_without_previous_renders_as_before`: entry lacking `previous` -> no `→`, no exception.
  - `test_feed_first_publish_and_escaping`: `previous {}` -> contains "new"/«новая» text and no `→`; version `<b>` is escaped.
  - `test_feed_tool_row_only_when_changed`: unchanged tool -> no "Инструмент" row; changed -> row present.
  - `test_skipped_day_line_lists_versions_when_expanded`: skipped events still render one `Проверены, новых версий нет` per day, with each app's `used` versions inside the expanded block.
- [ ] **Step 2:** Run `python -m pytest tests/test_build_site.py -q -k feed`; expect new tests FAIL.
- [ ] **Step 3:** Implement `version_rows` (parts: app, patch, cli; use `behind` rows for `behind` kind with `behind_reason`), carry fields in `build_events` (published events matched to a release get them from the matched report entry), and replace the one-line `versions` in `build_history_item` with the rows (`<ul class="version-rows">`, `li.vr-up|vr-same|vr-behind`). Keep the current one-line text when the entry has no `previous`. In `build_feed`'s skipped block append `used` versions after each app name.
- [ ] **Step 4:** Add CSS: `.version-rows{list-style:none;margin:4px 0 0;padding:0;font-size:14px}`, `.vr-up .vr-new{color:var(--release)}`, `.vr-behind{color:var(--bad)}`, `.vr-same{color:var(--muted)}`; bump `ASSET_VERSION` to "20".
- [ ] **Step 5:** Run `python -m pytest tests -q`; expect PASS.
- [ ] **Step 6:** Regenerate the site with the repo's usual command (`python scripts/build_site.py`), open `docs/errors.html`, confirm rows render; commit `Show version transitions in the build feed` including regenerated `docs/` if tracked.
