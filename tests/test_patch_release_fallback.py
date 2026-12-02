"""Offline tests for the patch-release fallback chain and the per-mirror
HTTP-403 circuit breaker added after Auto Build and Release Morphe #64-67
(APKMirror looping through every candidate app version while returning
HTTP 403 on all of them, and a crashing patch in one release of
Akash-Sriram's Google Photos patches failing every supported app version).

Run with: python tests/test_patch_release_fallback.py
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import downloader  # noqa: E402


def _with_source(name: str, entries: list[dict], fn):
    """Run fn() with cwd set to a temp dir containing sources/<name>.json."""
    tmp_dir = Path(tempfile.mkdtemp())
    cwd = Path.cwd()
    try:
        sources_dir = tmp_dir / "sources"
        sources_dir.mkdir()
        (sources_dir / f"{name}.json").write_text(json.dumps(entries), encoding="utf-8")
        os.chdir(tmp_dir)
        return fn()
    finally:
        os.chdir(cwd)
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_is_tool_entry_recognizes_cli_and_desktop_but_not_a_plain_patch_repo():
    # The real akash-sriram.json: the patches repo name ("morphe-google-photos")
    # does not contain "patch" at all, unlike most other sources.
    assert downloader._is_tool_entry({"repo": "morphe-cli"})
    assert downloader._is_tool_entry({"repo": "morphe-desktop"})
    assert downloader._is_tool_entry({"repo": "anything", "role": "tool"})
    assert not downloader._is_tool_entry({"repo": "morphe-google-photos"})
    assert not downloader._is_tool_entry({"repo": "morphe-patches"})
    assert not downloader._is_tool_entry({"repo": "GinArena-patch"})


def test_pinned_tag_disables_the_release_fallback():
    """A source pinned to "latest" (or an exact tag) must never be silently
    retried against a dev/prerelease build; only tag "" opts in."""
    entries = [
        {"name": "x"},
        {"user": "Org", "repo": "some-cli", "tag": "latest", "role": "tool"},
        {"user": "Org", "repo": "some-patches", "tag": "latest"},
    ]
    called = []

    def check():
        with mock.patch.object(downloader.utils, "list_recent_releases", lambda *a, **k: called.append(1) or []):
            return downloader.get_patch_release_candidates("pinned", limit=3)

    result = _with_source("pinned", entries, check)
    assert result == [None]
    assert not called, "a pinned tag must never trigger a release listing call"


def test_unpinned_tag_lists_releases_for_the_fallback_chain():
    entries = [
        {"name": "morphe-google-photos"},
        {"user": "MorpheApp", "repo": "morphe-cli", "tag": "latest"},
        {"user": "Akash-Sriram", "repo": "morphe-google-photos", "tag": ""},
    ]
    fake_releases = [
        {"tag_name": "v1.20.0-dev.1"},
        {"tag_name": "v1.19.0"},
        {"tag_name": "v1.19.0-dev.9"},
    ]

    def check():
        with mock.patch.object(downloader.utils, "list_recent_releases", lambda user, repo, limit=3: fake_releases[:limit]):
            return downloader.get_patch_release_candidates("akash-sriram", limit=3)

    result = _with_source("akash-sriram", entries, check)
    assert result == fake_releases


def test_platform_breaker_disables_after_two_403s_and_resets_on_success():
    downloader.reset_platform_breaker()
    try:
        assert not downloader.platform_disabled("apkmirror")
        downloader.record_platform_outcome("apkmirror", failed_with_403=True)
        assert not downloader.platform_disabled("apkmirror"), "one 403 must not disable a mirror"
        downloader.record_platform_outcome("apkmirror", failed_with_403=True)
        assert downloader.platform_disabled("apkmirror"), "two consecutive 403s must disable it"
        downloader.record_platform_outcome("apkmirror", failed_with_403=False)
        assert not downloader.platform_disabled("apkmirror"), "a success must reset the breaker"
    finally:
        downloader.reset_platform_breaker()


def test_candidate_list_is_capped_to_three_versions():
    many_versions = [f"8.{i}.0" for i in range(10)]
    with mock.patch.object(downloader, "_load_app_config", lambda app, platform: {"package": "com.example.app"}), \
         mock.patch.object(downloader.utils, "get_supported_versions", lambda *a, **k: many_versions):
        candidates, mode = downloader.get_candidate_versions("app", "cli.jar", "patches.mpp", ["apkmirror"])
    assert candidates == many_versions[:3]
    assert mode == "compat"


def main():
    tests = [
        value
        for name, value in sorted(globals().items())
        if name.startswith("test_") and callable(value)
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"\n{len(tests)} tests passed")


if __name__ == "__main__":
    main()
