"""Per-app build report for the site (src/build_report.py)."""
import json
import os
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import build_report as br  # noqa: E402

ENV = {"RELEASE_POLICY": "auto", "GITHUB_RUN_NUMBER": "91", "GITHUB_RUN_ID": "9",
       "GITHUB_REPOSITORY": "ZiTLi/AutoBuilds-APK", "GITHUB_EVENT_NAME": "schedule",
       "CHANNEL": "release", "PREVIOUS_BUILT_VERSION": "2026.48.0",
       "PREVIOUS_PATCH_VERSION": "2.4.0", "PREVIOUS_TOOL_VERSION": "morphe-desktop@2.6.3"}


def test_published_behind_newest_explains_each_part(tmp_path):
    with mock.patch.dict(os.environ, ENV):
        br.note_newest(patch_version="v2.5.0")
        br.note_newest(app_version="2026.49.0", patch_version="2.5.0",
                       tool="morphe-desktop@2.6.4")
        br.note("2026.49.0", "2.5.0", "download-failed", error="no mirror had this app version")
        br.note("2026.48.0", "2.5.0", "patch-failed",
                failed_patches=["Hide navigation buttons"], error="Failed to match the fingerprint")
        br.note_used("2026.48.0", "2.5.0-dev.2", "morphe-desktop@2.6.4")
        entry = br.finish("reddit", "morphe", "published", out_dir=tmp_path)
    assert entry["status"] == "published"
    assert entry["used"] == {"app_version": "2026.48.0", "patch_version": "2.5.0-dev.2",
                             "cli": "morphe-desktop 2.6.4"}
    assert entry["newest"] == {"patch_version": "2.5.0", "app_version": "2026.49.0",
                               "cli": "morphe-desktop 2.6.4"}
    parts = {row["part"]: row for row in entry["behind"]}
    assert set(parts) == {"app", "patch"}
    assert parts["app"]["code"] == "download-failed"
    assert parts["patch"]["code"] == "patch-failed"
    assert parts["patch"]["failed_patches"] == ["Hide navigation buttons"]
    assert entry["run_number"] == 91
    assert json.loads((tmp_path / "reddit__morphe.json").read_text())["app"] == "reddit"


def test_skipped_uses_the_published_pair_and_flags_an_older_tool(tmp_path):
    with mock.patch.dict(os.environ, ENV):
        br.note_newest(app_version="2026.48.0", patch_version="2.4.0",
                       tool="morphe-desktop@2.6.4")
        br.note("2026.48.0", "2.4.0", "pair-remembered", detail="already failed")
        entry = br.finish("reddit", "morphe", "skipped", out_dir=tmp_path)
    assert entry["used"]["cli"] == "morphe-desktop 2.6.3"
    [row] = entry["behind"]
    assert row["part"] == "cli" and row["code"] == "pair-remembered"


def test_morphe_cli_release_is_not_behind_the_same_morphe_desktop(tmp_path):
    # WPS Office: the manifest names the tool after its repo (morphe-cli),
    # the check after the jar (morphe-desktop); same 2.6.3, so not behind.
    env = dict(ENV, PREVIOUS_TOOL_VERSION="morphe-cli@2.6.3")
    with mock.patch.dict(os.environ, env):
        br.note_newest(app_version="2026.48.0", patch_version="2.4.0",
                       tool="morphe-desktop@2.6.3")
        entry = br.finish("wps-office", "haigh", "skipped", out_dir=tmp_path)
    assert entry["used"]["cli"] == "morphe-desktop 2.6.3"
    assert entry["behind"] == []


def test_report_needs_policy_or_build_report_flag(tmp_path):
    with mock.patch.dict(os.environ, {"RELEASE_POLICY": "", "BUILD_REPORT": ""}):
        assert br.finish("reddit", "morphe", "published", out_dir=tmp_path) is None


def test_manual_build_writes_its_entry(tmp_path):
    # Manual Patch has no floor policy but sets BUILD_REPORT=1.
    with mock.patch.dict(os.environ, {"RELEASE_POLICY": "", "BUILD_REPORT": "1", "CHANNEL": "dev",
                                      "GITHUB_EVENT_NAME": "workflow_dispatch"}):
        br.reset()
        br.note_used("29.6.0.0", "1.98.0-dev.3", "morphe-desktop@2.6.3")
        entry = br.finish("viber", "hxreborn", "published", out_dir=tmp_path)
    assert entry["channel"] == "prerelease" and entry["used"]["app_version"] == "29.6.0.0"
    assert (tmp_path / "viber__hxreborn.json").is_file()


def test_merge_replaces_built_apps_keeps_others_and_marks_publish_failures():
    report = {"updated_at": "x", "apps": {
        "a|s|release": {"app": "a", "source": "s", "channel": "release", "status": "skipped"},
        "b|s|release": {"app": "b", "source": "s", "channel": "release", "status": "published"}}}
    new = [{"app": "a", "source": "s", "channel": "release", "status": "published",
            "at": "2026-12-10T09:00:00Z", "used": {"app_version": "2"}, "behind": []}]
    merged = br.merge(report, new, {"a|s|release": ["patch-source-updated"]},
                      publish_failed={"a|s|release"}, now="t")
    assert merged["apps"]["b|s|release"]["status"] == "published"
    a = merged["apps"]["a|s|release"]
    assert a["status"] == "failed" and a["reasons"] == ["patch-source-updated"]
    assert merged["history"][0]["status"] == "failed"
    assert {entry["app"] for entry in merged["history"]} == {"a", "b"}
    assert br.merge(merged, []) == merged


def test_merge_keeps_only_the_newest_distinct_results(monkeypatch):
    monkeypatch.setattr(br, "MAX_HISTORY_ENTRIES", 20)
    entries = [
        {"app": "demo", "source": f"source-{i}", "channel": "release",
         "status": "published", "at": f"2026-12-{i + 1:02d}T00:00:00Z"}
        for i in range(25)
    ]
    merged = br.merge({}, entries, now="now")
    assert len(merged["history"]) == 20
    assert merged["history"][0]["source"] == "source-24"
    assert merged["history"][-1]["source"] == "source-5"
    assert br.merge(merged, [entries[-1]])["history"] == merged["history"]


def test_entry_records_previous_published_versions(tmp_path):
    with mock.patch.dict(os.environ, ENV):
        br.reset()
        br.note_used("2026.49.0", "2.5.0", "morphe-desktop@2.6.4")
        entry = br.finish("reddit", "morphe", "published", out_dir=tmp_path)
    assert entry["previous"] == {"app_version": "2026.48.0", "patch_version": "2.4.0",
                                 "cli": "morphe-desktop 2.6.3"}
    assert entry["used"]["app_version"] == "2026.49.0"
    with mock.patch.dict(os.environ, ENV):
        br.reset()
        skipped = br.finish("reddit", "morphe", "skipped", out_dir=tmp_path)
    assert skipped["previous"] == skipped["used"]
