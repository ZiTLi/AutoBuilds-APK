"""Failed (app version, patch version) pairs are remembered and skipped by
automatic builds (src/failed_pairs.py)."""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import failed_pairs  # noqa: E402


def _reset():
    failed_pairs._memory = None


def test_record_and_lookup_only_under_auto_policy(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _reset()
    with mock.patch.dict(os.environ, {"RELEASE_POLICY": "auto"}):
        failed_pairs.record("reddit", "morphe", "release", "2026.48.0", "2.5.0", "fingerprint")
        failed_pairs.record("reddit", "morphe", "release", "2026.48.0", "2.5.0", "again")
    new = json.loads((tmp_path / "failed_pairs" / "reddit__morphe.json").read_text())
    assert len(new["reddit|morphe|release"]) == 1

    (tmp_path / "failed-pairs.json").write_text(json.dumps(new))
    _reset()
    with mock.patch.dict(os.environ, {"RELEASE_POLICY": "auto"}):
        assert failed_pairs.is_failed("reddit", "morphe", "release", "2026.48.0", "2.5.0")
        assert not failed_pairs.is_failed("reddit", "morphe", "release", "2026.49.0", "2.5.0")
        assert not failed_pairs.is_failed("reddit", "morphe", "release", "2026.48.0", "2.5.1")
        assert not failed_pairs.is_failed("reddit", "morphe", "prerelease", "2026.48.0", "2.5.0")
    _reset()
    # A forced run and the manual workflow try everything again.
    for policy in ("force", ""):
        with mock.patch.dict(os.environ, {"RELEASE_POLICY": policy}):
            assert not failed_pairs.is_failed("reddit", "morphe", "release", "2026.48.0", "2.5.0")
            failed_pairs.record("x", "y", "release", "1", "2", "r")
    assert not (tmp_path / "failed_pairs" / "x__y.json").exists()


def test_merge_dedupes_and_expires_old_entries():
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    memory = {"a|s|release": [
        {"app_version": "1", "patch_version": "1", "failed_at": "2026-09-01T00:00:00Z"},
        {"app_version": "2", "patch_version": "1", "failed_at": "2026-12-01T00:00:00Z"},
    ]}
    new = {"a|s|release": [
        {"app_version": "2", "patch_version": "1", "failed_at": "2026-12-05T00:00:00Z"},
        {"app_version": "3", "patch_version": "1", "failed_at": "2026-12-05T00:00:00Z"},
    ]}
    merged = failed_pairs.merge(memory, new, now=now)
    assert [i["app_version"] for i in merged["a|s|release"]] == ["2", "3"]


def test_releases_below_the_published_patch_are_dropped_before_download():
    import src.__main__ as builder
    releases = [{"tag_name": "v2.6.0-dev.1"}, {"tag_name": "v2.5.0"},
                {"tag_name": "v2.5.0-dev.12"}, {"tag_name": "v2.4.0"}, {"tag_name": "v2.4.0-dev.15"}]
    tried = []

    def once(app, source, arch, patch_release=None):
        tried.append(patch_release["tag_name"])
        raise builder._PatchReleaseExhausted("nope")

    env = {"RELEASE_POLICY": "auto", "PREVIOUS_BUILT_VERSION": "2026.48.0",
           "PREVIOUS_PATCH_VERSION": "2.4.0"}
    with mock.patch.dict(os.environ, env), \
         mock.patch.object(builder.downloader, "get_patch_release_candidates",
                           lambda source, limit: releases[:limit]) as _, \
         mock.patch.object(builder, "_run_build_once", once):
        try:
            builder.run_build("reddit", "morphe")
        except builder._PatchReleaseExhausted:
            pass
    assert tried == ["v2.6.0-dev.1", "v2.5.0", "v2.5.0-dev.12", "v2.4.0"]


def test_automatic_builds_search_deeper_than_manual_ones():
    import src.__main__ as builder
    seen = {}

    def candidates(source, limit):
        seen["limit"] = limit
        return [None]

    with mock.patch.object(builder.downloader, "get_patch_release_candidates", candidates), \
         mock.patch.object(builder, "_run_build_once", lambda *a, **k: "ok.apk"):
        with mock.patch.dict(os.environ, {"RELEASE_POLICY": "auto"}):
            builder.run_build("a", "s")
            assert seen["limit"] == builder.downloader.MAX_PATCH_RELEASES_AUTO
        with mock.patch.dict(os.environ, {"RELEASE_POLICY": ""}):
            builder.run_build("a", "s")
            assert seen["limit"] == builder.downloader.MAX_PATCH_RELEASES


def test_newer_tool_gets_a_new_attempt(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RELEASE_POLICY", "auto")
    monkeypatch.setattr(failed_pairs, "_memory", {
        "reddit|morphe|release": [
            {"app_version": "2026.48.0", "patch_version": "2.5.0",
             "tool": "morphe-desktop@2.6.3", "reason": "x", "failed_at": "2026-12-05T00:00:00Z"},
            {"app_version": "2026.47.0", "patch_version": "2.5.0",
             "reason": "legacy", "failed_at": "2026-12-05T00:00:00Z"},
        ]})
    is_failed = failed_pairs.is_failed
    assert is_failed("reddit", "morphe", "release", "2026.48.0", "2.5.0", "morphe-desktop@2.6.3")
    assert not is_failed("reddit", "morphe", "release", "2026.48.0", "2.5.0", "morphe-desktop@2.6.4")
    # An entry without a tool blocks the pair for any tool.
    assert is_failed("reddit", "morphe", "release", "2026.47.0", "2.5.0", "morphe-desktop@2.6.4")


def test_record_stores_the_tool_and_merge_keeps_both_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("RELEASE_POLICY", "auto")
    failed_pairs.record("reddit", "morphe", "release", "1", "2", "r", out_dir=tmp_path,
                        tool="morphe-desktop@2.6.3")
    failed_pairs.record("reddit", "morphe", "release", "1", "2", "r", out_dir=tmp_path,
                        tool="morphe-desktop@2.6.4")
    data = failed_pairs.load(tmp_path / "reddit__morphe.json")
    assert [i["tool"] for i in data["reddit|morphe|release"]] == [
        "morphe-desktop@2.6.3", "morphe-desktop@2.6.4"]
    merged = failed_pairs.merge(data, data)
    assert len(merged["reddit|morphe|release"]) == 2
