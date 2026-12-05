"""Offline tests for the incremental update planner's rebuild triggers.

The planner must rebuild when:
1. the patch source publishes anything new (source signature changes);
2. the patches declare support for a newer app version (patches-list target);
3. the patches are version-agnostic and the app itself got a newer release
   (recorded on the manifest entry as ``version_agnostic``).

And it must NOT rebuild version-pinned apps merely because the store moved on.

Run with: python tests/test_update_planner.py
"""

import importlib.util
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))


def _load_planner():
    spec = importlib.util.spec_from_file_location(
        "check_app_updates_for_tests", ROOT / "scripts" / "check_app_updates.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


planner = _load_planner()


def _entry(apk="app-universal-src-v1.0.apk", built="1.0", sig="sig-1",
           agnostic=False, config_version=""):
    return {
        "app_name": "app",
        "source": "src",
        "arch": "universal",
        "config_version": config_version,
        "source_sig": sig,
        "apk": apk,
        "built_version": built,
        "version_agnostic": agnostic,
        # Planner state from a successfully published APK includes its verified
        # package ID. Keep it in the shared fixture so these tests isolate the
        # version/rebuild rules rather than triggering the legacy-manifest guard.
        "package_id": "com.example.app",
    }


def _plan(entry, store_latest="2.0", recommended="", current_sig="sig-1"):
    matrix = [{"app_name": "app", "source": "src", "arch": "universal"}]
    manifest = {"entries": {"app|src|universal": entry}}
    with mock.patch.object(planner, "load_app_config_version", lambda app: entry["config_version"]), \
         mock.patch.object(planner, "get_source_signature", lambda src: current_sig), \
         mock.patch.object(planner, "fetch_recommended_version", lambda app, src: recommended), \
         mock.patch.object(planner, "fetch_latest_app_version", lambda app: store_latest):
        return planner.plan_incremental(matrix, manifest, [entry["apk"]])


def _pairs(build):
    return [{"app_name": e["app_name"], "source": e["source"]} for e in build]


def test_version_agnostic_app_rebuilds_when_store_releases_newer_version():
    build, carry, entries = _plan(_entry(agnostic=True), store_latest="2.0")
    assert _pairs(build) == [{"app_name": "app", "source": "src"}]
    assert carry == []
    assert entries["app|src|universal"]["apk"] == "app-universal-src-v1.0.apk"


def test_version_agnostic_app_carries_when_store_version_unchanged():
    build, carry, _ = _plan(_entry(agnostic=True), store_latest="1.0")
    assert build == []
    assert carry == ["app-universal-src-v1.0.apk"]


def test_pinned_patch_app_does_not_rebuild_on_store_bump():
    build, carry, _ = _plan(_entry(agnostic=False), store_latest="9.9")
    assert build == [], "version-specific patches must not rebuild just because the store moved"
    assert carry == ["app-universal-src-v1.0.apk"]


def test_pinned_config_version_does_not_rebuild_on_store_bump():
    entry = _entry(agnostic=True, config_version="1.0")
    build, carry, _ = _plan(entry, store_latest="9.9")
    assert build == [], "an explicitly pinned config version must win"
    assert carry == ["app-universal-src-v1.0.apk"]


def test_patches_declaring_a_newer_version_trigger_rebuild():
    build, _, _ = _plan(_entry(agnostic=False), store_latest="1.0", recommended="2.0")
    assert _pairs(build) == [{"app_name": "app", "source": "src"}]


def test_patch_source_change_triggers_rebuild():
    build, _, _ = _plan(_entry(agnostic=False), store_latest="1.0", current_sig="sig-2")
    assert _pairs(build) == [{"app_name": "app", "source": "src"}]


def test_new_app_entry_triggers_rebuild():
    build, _, _ = _plan(_entry(apk="", built=""), store_latest="1.0", current_sig="sig-1")
    assert _pairs(build) == [{"app_name": "app", "source": "src"}]


def test_legacy_manifest_without_package_id_triggers_rebuild():
    entry = _entry()
    entry.pop("package_id")
    build, carry, _ = _plan(entry, store_latest="1.0")
    assert _pairs(build) == [{"app_name": "app", "source": "src"}]
    assert carry == []


def test_matrix_entry_carries_published_version():
    build, _, _ = _plan(_entry(built="1.0"), store_latest="1.0", current_sig="sig-2")
    assert build == [{"app_name": "app", "source": "src", "channel": "auto",
                      "built_version": "1.0", "built_patch_version": "",
                      "built_tool_version": "", "extra_patches": ""}]


def test_matrix_entry_carries_published_patch_version_and_extras():
    entry = _entry(apk="app-v1.0-src-v2.5.0.apk", built="1.0")
    entry["extra_patches"] = ["updater"]
    build, _, _ = _plan(entry, store_latest="1.0", current_sig="sig-2")
    assert build[0]["built_patch_version"] == "2.5.0"
    assert build[0]["extra_patches"] == "updater"


def test_legacy_dev_manifest_keeps_the_updater():
    entry = _entry(apk="app-v1.0-src-v2.5.0-dev.apk", built="1.0")
    with mock.patch.object(planner, "CHANNEL", "dev"):
        build, _, _ = _plan(entry, store_latest="1.0", current_sig="sig-2")
    assert build[0]["channel"] == "dev"
    assert build[0]["built_patch_version"] == "2.5.0"
    assert build[0]["extra_patches"] == "updater"


def test_legacy_auto_manifest_has_no_extra_patches():
    entry = _entry(apk="app-v1.0-src-v2.5.0.apk", built="1.0")
    build, _, _ = _plan(entry, store_latest="1.0", current_sig="sig-2")
    assert build[0]["extra_patches"] == ""


def test_pending_newer_version_after_fallback_triggers_rebuild():
    entry = _entry(built="1.0")
    entry["pending_app_version"] = "1.1"
    build, carry, entries = _plan(entry, store_latest="1.0")
    assert _pairs(build) == [{"app_name": "app", "source": "src"}]
    assert carry == []
    assert entries["app|src|universal"]["pending_app_version"] == "1.1"


def test_pending_version_already_shipped_does_not_rebuild():
    entry = _entry(built="1.1")
    entry["pending_app_version"] = "1.1"
    build, carry, _ = _plan(entry, store_latest="1.1")
    assert build == []
    assert carry == ["app-universal-src-v1.0.apk"]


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


SIG_WITH_TOOL = (
    "MorpheApp/morphe-desktop@v2.6.3@2026-12-03T08:59:34Z@2026-12-03T08:59:34Z"
    "|morphe-desktop-2.6.3-all.jar:sha256:21f8|sha:6ad87ef1f64d|role:tool;"
    "lavinhoque33/revanced-patches@v1.59.0@2026-12-04T00:41:10Z|patches-1.59.0.mpp"
    ":sha256:6b2d|sha:a234b154c30e|role:patch_changelog"
)


def test_published_tool_version_comes_from_the_source_signature():
    assert planner._published_tool_version({"source_sig": SIG_WITH_TOOL}) == "morphe-desktop@2.6.3"
    assert planner._published_tool_version({"source_sig": "sig-1"}) == ""
    assert planner._published_tool_version({}) == ""


def test_matrix_entry_carries_published_tool_version():
    entry = _entry(apk="app-v1.0-src-v2.5.0.apk", built="1.0")
    entry["source_sig"] = SIG_WITH_TOOL
    build, _, _ = _plan(entry, store_latest="1.0", current_sig="sig-2")
    assert build[0]["built_tool_version"] == "morphe-desktop@2.6.3"


def test_new_commit_without_release_does_not_queue_the_app():
    newer_commit = SIG_WITH_TOOL.replace("sha:a234b154c30e", "sha:238637d1f132")
    entry = _entry(apk="app-v1.0-src-v2.5.0.apk", built="1.0", sig=SIG_WITH_TOOL)
    build, _, _ = _plan(entry, store_latest="1.0", current_sig=newer_commit)
    assert build == []


def test_new_release_still_queues_the_app():
    newer_release = SIG_WITH_TOOL.replace("v1.59.0@", "v1.60.0@")
    entry = _entry(apk="app-v1.0-src-v2.5.0.apk", built="1.0", sig=SIG_WITH_TOOL)
    build, _, _ = _plan(entry, store_latest="1.0", current_sig=newer_release)
    assert _pairs(build) == [{"app_name": "app", "source": "src"}]


def test_repo_without_releases_still_tracks_commits():
    old = "u/r@@|sha:aaaaaaaaaaaa|role:patch"
    entry = _entry(apk="app-v1.0-src-v2.5.0.apk", built="1.0", sig=old)
    build, _, _ = _plan(entry, store_latest="1.0", current_sig=old.replace("aaaaaaaaaaaa", "bbbbbbbbbbbb"))
    assert _pairs(build) == [{"app_name": "app", "source": "src"}]
