# Build feed: what changed from which version to which

## Intent
On the site's build report page (errors.html), every feed event should say, per part
(APK, patches, tool), what was updated from which version to which, and what was not
updated: which version it stayed on, which is newest, and why.

## Goals / non-goals
- Goal: feed events show per-part version transitions (published) and
  stayed-vs-newest with reason (failed / behind); skipped checks list versions when expanded.
- Non-goals: Telegram notifications, build-report.json consumers other than the site,
  the "By app" tab (unchanged).
- Anti-goal: a noisy feed; the collapsed "checked, nothing new" line stays one line.

## Approaches
1. Compute "previous" in the builder (new `previous` field in report entries) - exact, small. CHOSEN.
2. Derive previous from earlier history entries on the site - no data change, but wrong when history is trimmed/missing.
3. Query release assets on the site build - slow, network at build time.

## Design
- `src/build_report.py`: entry gets `previous` = versions published before this run
  (from PREVIOUS_* env, same source as `_published_used`).
- `scripts/build_site.py` `build_events` carries `previous`, `used`, `newest`, `behind`;
  `build_history_item` renders rows per part: `prev → used` (changed, green),
  `stays used, newest X + reason` (behind, warn), unchanged (grey). Tool row only when changed or behind.
  Entries without `previous` render as today.
- Tests in tests/test_build_report.py and tests/test_build_site.py.
