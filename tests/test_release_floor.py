"""Release floor of the automatic build: never older than the published pair,
the same pair only when forced (src/release_floor.py)."""
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import release_floor  # noqa: E402
from src.release_floor import ReleaseFloor  # noqa: E402


def test_patch_versions_order_releases_above_their_prereleases():
    cmp = release_floor.compare_patch_versions
    assert cmp("1.59.0", "1.58.0") == 1
    assert cmp("1.20.0", "1.20.0-dev.3") == 1
    assert cmp("1.20.0-dev.3", "1.20.0-dev.2") == 1
    assert cmp("1.20.0-dev.10", "1.20.0-dev.9") == 1
    assert cmp("v2.4.0", "2.4.0") == 0
    assert cmp("1.21.0-dev.1", "1.20.0") == 1
    assert cmp("unknown", "1.0.0") is None


def test_new_app_with_same_patch_is_allowed():
    floor = ReleaseFloor("21.45.90", "1.59.0", force=False)
    assert floor.pair_allowed("21.46.10", "1.59.0")


def test_same_app_with_new_patch_is_allowed():
    floor = ReleaseFloor("21.45.90", "1.59.0", force=False)
    assert floor.pair_allowed("21.45.90", "1.60.0")


def test_same_pair_is_skipped_unless_forced():
    assert not ReleaseFloor("21.45.90", "1.59.0", force=False).pair_allowed("21.45.90", "1.59.0")
    assert ReleaseFloor("21.45.90", "1.59.0", force=True).pair_allowed("21.45.90", "1.59.0")


def test_same_pair_rebuilds_only_when_patch_declares_a_different_version_code():
    floor = ReleaseFloor("580.0.0.49.91", "0.0.5", force=False)
    # The published APK used a different rollout build; Morphe requires this exact code.
    assert floor.pair_allowed("580.0.0.49.91", "0.0.5", 346013387, 346213473)
    # A legacy manifest without versionCode gets one corrective rebuild.
    assert floor.pair_allowed("580.0.0.49.91", "0.0.5", 346013387, None)
    # Once the correct build is recorded, the same pair is skipped again.
    assert not floor.pair_allowed("580.0.0.49.91", "0.0.5", 346013387, 346013387)
    # Without a patch-declared versionCode, the ordinary floor remains intact.
    assert not floor.pair_allowed("580.0.0.49.91", "0.0.5")


@pytest.mark.parametrize("force", [False, True])
def test_older_app_or_patch_is_never_allowed(force):
    floor = ReleaseFloor("21.45.90", "1.59.0", force=force)
    assert not floor.pair_allowed("21.44.00", "1.60.0")
    assert not floor.pair_allowed("21.46.00", "1.58.0")
    assert not floor.patch_allowed("1.58.0")
    assert floor.patch_allowed("1.59.0")


def test_unknown_published_version_means_no_floor():
    floor = ReleaseFloor("", "", force=False)
    assert floor.pair_allowed("1.0", "0.1.0")
    assert floor.patch_allowed("0.0.1")


def test_policy_comes_from_the_environment():
    with mock.patch.dict(os.environ, {"RELEASE_POLICY": ""}):
        assert release_floor.current_floor() is None
    env = {"RELEASE_POLICY": "force", "PREVIOUS_BUILT_VERSION": "1.0",
           "PREVIOUS_PATCH_VERSION": "2.0.0"}
    with mock.patch.dict(os.environ, env):
        assert release_floor.current_floor() == ReleaseFloor("1.0", "2.0.0", True)
    with mock.patch.dict(os.environ, {"RELEASE_POLICY": "bogus"}):
        with pytest.raises(ValueError):
            release_floor.current_floor()


def test_latest_source_falls_back_to_stable_releases_only_under_a_policy():
    from src import downloader
    from tests.test_patch_release_fallback import _with_source
    entries = [
        {"name": "x"},
        {"user": "Org", "repo": "some-cli", "tag": "latest", "role": "tool"},
        {"user": "Org", "repo": "some-patches", "tag": "latest"},
    ]
    releases = [
        {"tag_name": "v3.0.0-dev.1", "prerelease": True},
        {"tag_name": "v2.0.0"},
        {"tag_name": "v1.0.0"},
    ]

    def check():
        with mock.patch.object(downloader.utils, "list_recent_releases", lambda *a, **k: list(releases)):
            with mock.patch.dict(os.environ, {"RELEASE_POLICY": "auto"}):
                tags = [r["tag_name"] for r in downloader.get_patch_release_candidates("s", limit=3)]
            with mock.patch.dict(os.environ, {"RELEASE_POLICY": ""}):
                manual = downloader.get_patch_release_candidates("s", limit=3)
        return tags, manual

    tags, manual = _with_source("s", entries, check)
    assert tags == ["v2.0.0", "v1.0.0"]
    assert manual == [None]


def test_stable_fallback_looks_past_many_prereleases():
    from src import downloader
    from tests.test_patch_release_fallback import _with_source
    entries = [
        {"name": "x"},
        {"user": "Org", "repo": "some-cli", "tag": "latest", "role": "tool"},
        {"user": "Org", "repo": "some-patches", "tag": "latest"},
    ]
    # Like MorpheApp/morphe-patches: v2.5.0, then 15 dev builds, then v2.4.0.
    releases = [{"tag_name": "v2.5.0"}] + [
        {"tag_name": f"v2.5.0-dev.{n}", "prerelease": True} for n in range(15, 0, -1)
    ] + [{"tag_name": "v2.4.0"}, {"tag_name": "v2.3.0"}]

    def fake_list(user, repo, limit=3):
        return releases[:limit]

    def check():
        with mock.patch.object(downloader.utils, "list_recent_releases", fake_list):
            with mock.patch.dict(os.environ, {"RELEASE_POLICY": "auto"}):
                return [r["tag_name"] for r in downloader.get_patch_release_candidates("s", limit=3)]

    assert _with_source("s", entries, check) == ["v2.5.0", "v2.4.0", "v2.3.0"]


def test_nothing_new_is_a_skip_under_a_policy_and_an_error_without_one():
    import src.__main__ as builder

    def exhausted(*_a, **_k):
        raise builder._NothingNewToPublish("patches support nothing newer")

    with mock.patch.object(builder, "_build_arches_with_fallback", exhausted):
        with mock.patch.dict(os.environ, {"RELEASE_POLICY": "auto", "GITHUB_STEP_SUMMARY": ""}):
            with pytest.raises(SystemExit) as stop:
                builder._build_and_maybe_skip("app", "src", ["universal"])
            assert stop.value.code == 0
        with mock.patch.dict(os.environ, {"RELEASE_POLICY": ""}):
            with pytest.raises(builder._PatchReleaseExhausted):
                builder._build_and_maybe_skip("app", "src", ["universal"])


def test_tool_errors_still_fail_under_a_policy():
    import src.__main__ as builder

    def crash(*_a, **_k):
        raise RuntimeError("java crashed")

    with mock.patch.object(builder, "_build_arches_with_fallback", crash):
        with mock.patch.dict(os.environ, {"RELEASE_POLICY": "auto"}):
            with pytest.raises(RuntimeError):
                builder._build_and_maybe_skip("app", "src", ["universal"])


def test_tool_file_version():
    v = release_floor.tool_file_version
    assert v("morphe-desktop-2.6.3-all.jar") == "morphe-desktop@2.6.3"
    assert v("morphe-cli-1.4.0-dev.2-all.jar") == "morphe-cli@1.4.0-dev.2"
    assert v("revanced-cli-5.0.1-all.jar") == "revanced-cli@5.0.1"
    assert v("/tmp/x/morphe-desktop-2.6.4.jar") == "morphe-desktop@2.6.4"
    assert v("patches.jar") == ""


def test_tool_is_newer_only_for_the_same_tool_and_a_higher_version():
    newer = release_floor.tool_is_newer
    assert newer("morphe-desktop-2.6.4-all.jar", "morphe-desktop@2.6.3")
    assert newer("morphe-desktop-2.7.0-dev.1-all.jar", "morphe-desktop@2.6.3")
    assert not newer("morphe-desktop-2.6.3-all.jar", "morphe-desktop@2.6.3")
    assert not newer("morphe-desktop-2.6.2-all.jar", "morphe-desktop@2.6.3")
    assert not newer("revanced-cli-9.0.0-all.jar", "morphe-desktop@2.6.3")
    assert not newer("morphe-desktop-2.6.4-all.jar", "")
    assert not newer("weird.jar", "morphe-desktop@2.6.3")


def test_morphe_cli_and_morphe_desktop_are_one_tool():
    # MorpheApp/morphe-cli ships morphe-desktop-*.jar; a manifest names it
    # after the repo, a build after the jar.
    newer = release_floor.tool_is_newer
    assert newer("morphe-desktop-2.6.4-all.jar", "morphe-cli@2.6.3")
    assert not newer("morphe-desktop-2.6.3-all.jar", "morphe-cli@2.6.3")
    assert newer("morphe-cli-2.6.4-all.jar", "morphe-desktop@2.6.3")
    assert release_floor.canonical_tool("morphe-cli@2.6.3") == "morphe-desktop@2.6.3"
    assert release_floor.canonical_tool("revanced-cli@5.0.1") == "revanced-cli@5.0.1"


def test_newer_tool_allows_the_published_pair_but_nothing_older():
    with mock.patch.dict(os.environ, {"PREVIOUS_TOOL_VERSION": "morphe-desktop@2.6.3"}):
        floor = ReleaseFloor("21.45.90", "1.59.0", force=False).with_tool(
            "morphe-desktop-2.6.4-all.jar")
    assert floor.tool_upgraded
    assert floor.pair_allowed("21.45.90", "1.59.0")
    assert not floor.pair_allowed("21.39.525", "1.59.0")
    assert not floor.pair_allowed("21.45.90", "1.58.0")


def test_same_tool_keeps_skipping_the_published_pair():
    with mock.patch.dict(os.environ, {"PREVIOUS_TOOL_VERSION": "morphe-desktop@2.6.3"}):
        floor = ReleaseFloor("21.45.90", "1.59.0", force=False).with_tool(
            "morphe-desktop-2.6.3-all.jar")
    assert not floor.tool_upgraded
    assert not floor.pair_allowed("21.45.90", "1.59.0")
