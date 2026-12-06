"""Journal of failed builds for the site (src/build_failures.py)."""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import build_failures as bf  # noqa: E402

OUTPUT = """INFO: Applied: Fix NSFW warnings and unintended reveals
ERROR: Failed: Hide navigation buttons
ERROR: Patching aborted: Patching failed: Patch "Hide navigation buttons" failed: Failed to match the fingerprint: app.morphe.patches.reddit.layout.navigation.SubredditToolbarFingerprint@3b06c10e
ERROR: app.morphe.patcher.patch.PatchException: Failed to match the fingerprint: app.morphe.patches.reddit.layout.navigation.SubredditToolbarFingerprint@3b06c10e
"""

ENV = {"RELEASE_POLICY": "auto", "GITHUB_RUN_NUMBER": "87", "GITHUB_RUN_ID": "4745",
       "GITHUB_REPOSITORY": "ZiTLi/AutoBuilds-APK", "GITHUB_EVENT_NAME": "schedule",
       "CHANNEL": "release"}


def test_parse_patch_output_names_the_patch_and_a_short_error():
    names, error = bf.parse_patch_output(OUTPUT)
    assert names == ["Hide navigation buttons"]
    assert error == "Failed to match the fingerprint: SubredditToolbarFingerprint"


def test_record_writes_one_entry_with_run_details(tmp_path):
    with mock.patch.dict(os.environ, ENV):
        bf.set_cli("morphe-desktop-2.6.3-all.jar")
        names, error = bf.parse_patch_output(OUTPUT)
        bf.record("reddit", "morphe", "patch", app_version="2026.48.0",
                  patch_version="2.5.0", failed_patches=names, error=error,
                  remembered=True, out_dir=tmp_path)
    [entry] = json.loads((tmp_path / "reddit__morphe.json").read_text())
    assert entry["kind"] == "patch"
    assert entry["failed_patches"] == ["Hide navigation buttons"]
    assert entry["cli"] == "morphe-desktop 2.6.3"
    assert entry["run_number"] == 87
    assert entry["run_url"] == "https://github.com/ZiTLi/AutoBuilds-APK/actions/runs/4745"
    assert entry["trigger"] == "schedule"
    assert entry["force"] is False
    assert entry["remembered"] is True


def test_manual_builds_write_nothing(tmp_path):
    with mock.patch.dict(os.environ, {"RELEASE_POLICY": ""}):
        bf.record("reddit", "morphe", "patch", out_dir=tmp_path)
    assert not (tmp_path / "reddit__morphe.json").exists()


def test_discard_drops_attempts_of_a_build_that_worked(tmp_path):
    with mock.patch.dict(os.environ, ENV):
        bf.record("reddit", "morphe", "download", app_version="1", out_dir=tmp_path)
    assert bf.has_entries("reddit", "morphe", tmp_path)
    bf.discard("reddit", "morphe", tmp_path)
    assert not bf.has_entries("reddit", "morphe", tmp_path)


def _item(app, at, **kw):
    return {"app": app, "source": "s", "channel": "release", "at": at, **kw}


def test_merge_newest_first_with_reasons_age_and_size_limits():
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    journal = [_item("old", "2026-09-01T00:00:00Z"), _item("b", "2026-12-01T00:00:00Z")]
    new = [_item("a", "2026-12-04T00:00:00Z", run_url="r1")]
    merged = bf.merge(journal, new, {"a|s|release": ["patch-source-updated"]}, now=now)
    assert [i["app"] for i in merged] == ["a", "b"]
    assert merged[0]["reasons"] == ["patch-source-updated"]
    assert "reasons" not in merged[1]
    many = [_item(f"x{i}", f"2026-12-04T00:00:{i:02d}Z") for i in range(10)]
    assert len(bf.merge([], many, now=now, max_entries=3)) == 3


def test_merge_is_stable_when_nothing_new():
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    journal = [_item("b", "2026-12-01T00:00:00Z")]
    assert bf.merge(journal, [], now=now) == journal


def test_cli_records_a_publish_failure(tmp_path):
    bf._cli_main(["publish", "--app", "wps", "--source", "g", "--error", "HTTP 502",
                  "--out-dir", str(tmp_path)])
    [entry] = json.loads((tmp_path / "wps__g.json").read_text())
    assert entry["kind"] == "publish" and entry["error"] == "HTTP 502"
