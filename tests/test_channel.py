"""Offline tests for Release / Pre-release channel naming and compatibility."""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from record_build import extract_version_from_filename
import check_app_updates as planner

from src.channel import (
    apk_filename, build_patch_version, channel_for_entry, channel_label, extract_patch_version, find_channel_release,
    channel_id, is_auto_entry, manifest_asset_name, manifest_asset_names, normalize_channel,
    other_channel, release_channel,
    release_matches_channel, release_tag, release_title, validate_slugs,
)


def test_config_channel_field_and_old_auto_flag():
    assert channel_for_entry({"app_name": "youtube", "source": "rvx", "channel": "release"}) == "release"
    assert channel_for_entry({"app_name": "youtube", "source": "rvx", "channel": "prerelease"}) == "prerelease"
    # Old field: "auto": true / false; missing -> Release.
    assert channel_for_entry({"app_name": "youtube", "source": "rvx"}) == "release"
    assert channel_for_entry({"app_name": "youtube", "source": "rvx", "auto": True}) == "release"
    assert channel_for_entry({"app_name": "youtube", "source": "rvx", "auto": False}) == "prerelease"
    assert is_auto_entry({"app_name": "youtube", "source": "rvx", "channel": "release"}) is True
    for bad in ({"auto": "false"}, {"channel": "beta"}):
        try:
            channel_for_entry({"app_name": "youtube", "source": "rvx", **bad})
        except ValueError:
            continue
        raise AssertionError(f"must be rejected: {bad}")


def test_repository_config_uses_the_new_field():
    import json
    from pathlib import Path
    entries = json.loads((Path(__file__).resolve().parents[1] / "patch-config.json").read_text())["patch_list"]
    for entry in entries:
        assert "auto" not in entry and entry["channel"] in ("release", "prerelease"), entry
        assert entry.get("last_channel", "release") in ("release", "prerelease"), entry


def test_release_and_prerelease_share_one_name():
    # Pre-release is a GitHub flag, not a name: tag, title, APK and manifest
    # are the same in both channels.
    for channel in ("auto", "dev", "release", "prerelease", "Pre-release"):
        assert release_tag("youtube", "21.45.90", "1.57.0", channel) == "youtube-v21.45.90-v1.57.0"
        assert release_title("YouTube 21.45.90 v1.57.0", channel) == "YouTube 21.45.90 v1.57.0"
        assert apk_filename("youtube", "21.45.90", "rvx", "1.57.0", channel) == "youtube-v21.45.90-v1.57.0.apk"
        assert manifest_asset_name("youtube", "rvx", channel) == "manifest-youtube.json"
    # The second source of an app has its own slug from patch-config.json.
    assert apk_filename("youtube", "21.45.90", "morphe", "1.2.0", "dev") == "youtube-morphe-v21.45.90-v1.2.0.apk"
    assert release_tag("youtube", "21.45.90", "1.2.0", "dev", "morphe") == "youtube-morphe-v21.45.90-v1.2.0"


def test_channel_labels_and_old_names():
    assert channel_label("release") == "Release"
    assert channel_label("prerelease") == "Pre-release"
    # Published manifests, feeds and journals may still say "auto" / "dev".
    assert normalize_channel("auto") == "release"
    assert normalize_channel("dev") == "prerelease"
    assert normalize_channel("Pre-release") == "prerelease"
    assert normalize_channel(None) == "release"
    assert other_channel("dev") == "release" and other_channel("release") == "prerelease"
    assert channel_id("beta") == "beta"
    try:
        normalize_channel("beta")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown channels must be rejected")


def test_old_prerelease_manifest_name_is_still_found():
    assert manifest_asset_names("youtube", "rvx", "dev") == ["manifest-youtube.json", "manifest-dev-youtube.json"]
    assert manifest_asset_names("youtube", "rvx", "auto") == ["manifest-youtube.json"]


def test_slug_rules():
    validate_slugs([{"app_name": "a", "source": "x"}, {"app_name": "a", "source": "y", "slug": "a-y"}])
    for bad in (
        [{"app_name": "a", "source": "x"}, {"app_name": "a", "source": "y"}],
        [{"app_name": "a", "source": "x", "slug": "b"}],
        [{"app_name": "a", "source": "x", "slug": "a v2"}],
    ):
        try:
            validate_slugs(bad)
        except ValueError:
            continue
        raise AssertionError(f"slugs must be rejected: {bad}")
    # The repository config itself is valid.
    import json
    from pathlib import Path
    validate_slugs(json.loads((Path(__file__).resolve().parents[1] / "patch-config.json").read_text())["patch_list"])


def test_new_apk_names_parse():
    assert extract_patch_version("youtube-v21.45.90-v1.57.0.apk", "youtube", "rvx", "auto") == "1.57.0"
    assert extract_version_from_filename("youtube-v21.45.90-v1.57.0-dev.apk", "youtube", "rvx") == "21.45.90"
    assert extract_version_from_filename("youtube-morphe-v21.45.90-v1.2.0.apk", "youtube", "morphe") == "21.45.90"


def _rel(tag, prerelease=False, assets=(), published="2026-01-01T00:00:00Z", draft=False):
    return {"tag_name": tag, "prerelease": prerelease, "draft": draft, "published_at": published,
            "assets": [{"name": n} for n in assets]}


def test_release_channel_from_github_flag_or_old_tag():
    assert release_channel(_rel("youtube-v1-v1")) == "release"
    assert release_channel(_rel("youtube-v1-v1", prerelease=True)) == "prerelease"
    # Published before the rename: "dev-" tag, not marked as pre-release.
    assert release_channel(_rel("dev-youtube-v1-v1")) == "prerelease"
    assert release_matches_channel(_rel("youtube-v1-v1", prerelease=True), "prerelease")
    assert not release_matches_channel(_rel("youtube-v1-v1", prerelease=True), "auto")


def test_find_channel_release_picks_newest_of_the_channel():
    releases = [
        _rel("youtube-v1-v1", assets=["manifest-youtube.json"], published="2026-01-01T00:00:00Z"),
        _rel("dev-youtube-v2-v1", assets=["manifest-dev-youtube.json"], published="2026-02-01T00:00:00Z"),
        _rel("youtube-v3-v1", prerelease=True, assets=["manifest-youtube.json"], published="2026-03-01T00:00:00Z"),
        _rel("youtube-v4-v1", draft=True, assets=["manifest-youtube.json"], published="2026-04-01T00:00:00Z"),
        _rel("updater-patch", prerelease=True, assets=["updater.mpp"], published="2026-05-01T00:00:00Z"),
        _rel("other-v9-v9", assets=["manifest-other.json"], published="2026-06-01T00:00:00Z"),
    ]
    rel, asset = find_channel_release(releases, "youtube", "rvx", "dev")
    assert (rel["tag_name"], asset) == ("youtube-v3-v1", "manifest-youtube.json")
    rel, asset = find_channel_release(releases, "youtube", "rvx", "auto")
    assert (rel["tag_name"], asset) == ("youtube-v1-v1", "manifest-youtube.json")
    # Only the old-style Pre-release exists.
    rel, asset = find_channel_release(releases[:2], "youtube", "rvx", "dev")
    assert (rel["tag_name"], asset) == ("dev-youtube-v2-v1", "manifest-dev-youtube.json")
    assert find_channel_release([], "youtube", "rvx", "dev") == (None, "manifest-youtube.json")


def test_moving_a_release_between_channels_changes_only_its_flag():
    """Same pair, other channel: the same tag; flipping the GitHub flag moves it."""
    rel = _rel("youtube-v1-v1", assets=["manifest-youtube.json"])
    assert find_channel_release([rel], "youtube", "rvx", "auto")[0] is rel
    assert find_channel_release([rel], "youtube", "rvx", "dev")[0] is None
    rel["prerelease"] = True
    assert find_channel_release([rel], "youtube", "rvx", "dev")[0] is rel
    assert find_channel_release([rel], "youtube", "rvx", "auto")[0] is None


def test_patch_version_of_fresh_builds_is_literal():
    assert build_patch_version("youtube-v21.45.90-v1.57.0.apk", "youtube", "rvx") == "1.57.0"
    # A patch bundle may itself be a "-dev" version: never cut off.
    assert build_patch_version("youtube-v21.45.90-v1.0.0-dev.apk", "youtube", "rvx") == "1.0.0-dev"
    assert build_patch_version("youtube-v21.45.90-v1.2.0-dev.3.apk", "youtube", "rvx") == "1.2.0-dev.3"


def test_patch_version_of_published_names():
    assert extract_patch_version("youtube-v21.45.90-v1.57.0.apk", "youtube", "rvx", "auto") == "1.57.0"
    assert extract_patch_version("youtube-v21.45.90-v1.57.0.apk", "youtube", "rvx", "dev") == "1.57.0"
    # Old Pre-release name: the "-dev" suffix is the channel, not the version.
    assert extract_patch_version("youtube-v21.45.90-v1.57.0-dev.apk", "youtube", "rvx", "dev") == "1.57.0"
    assert extract_patch_version("youtube-v21.45.90-v1.0.0-dev.apk", "youtube", "rvx", "auto") == "1.0.0-dev"
    try:
        extract_patch_version("tiktok-v1-v2.apk", "youtube", "rvx", "auto")
    except ValueError:
        pass
    else:
        raise AssertionError("another app's APK must be rejected")


def test_record_build_extracts_app_version_from_dev_filename():
    assert extract_version_from_filename(
        "youtube-v21.45.90-rvx-v1.57.0-dev.apk", "youtube", "rvx"
    ) == "21.45.90"




def test_last_published_channel_change_requests_rebuild():
    original = (
        planner.PATCH_CONFIG,
        planner.CHANNEL,
        planner.ONLY_APP,
        planner.ONLY_SOURCE,
        set(planner.CHANNEL_MIGRATIONS),
    )
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "patch-config.json"
            config_path.write_text(json.dumps({
                "patch_list": [{
                    "app_name": "youtube",
                    "source": "rvx",
                    "auto": False,
                    "last_channel": "auto",
                }]
            }), encoding="utf-8")
            planner.PATCH_CONFIG = config_path
            planner.CHANNEL = "prerelease"
            planner.ONLY_APP = ""
            planner.ONLY_SOURCE = ""
            selected = planner.load_patch_config()
            assert len(selected) == 1
            assert ("youtube", "rvx") in planner.CHANNEL_MIGRATIONS
    finally:
        (planner.PATCH_CONFIG, planner.CHANNEL, planner.ONLY_APP,
         planner.ONLY_SOURCE, previous_migrations) = original
        planner.CHANNEL_MIGRATIONS.clear()
        planner.CHANNEL_MIGRATIONS.update(previous_migrations)



if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test_case in tests:
        test_case()
        print(f"ok  {test_case.__name__}")
    print(f"\n{len(tests)} channel tests passed")


def test_patch_source_switch_keeps_only_app_floor():
    assert planner.patch_source_switched({"source_switched_from": "ginarena"})
    assert planner.patch_source_switched({
        "source_sig": "ginDoki19/GinArena-patch@v2.18.0;MorpheApp/morphe-cli@v1|role:tool",
        "pending_source_sig": "HaiGH-Space/morphe-patches@v1.0.4;MorpheApp/morphe-cli@v1|role:tool",
    })
    assert not planner.patch_source_switched({
        "source_sig": "HaiGH-Space/morphe-patches@v1.0.3;MorpheApp/morphe-cli@v1|role:tool",
        "pending_source_sig": "HaiGH-Space/morphe-patches@v1.0.4;MorpheApp/morphe-cli@v2|role:tool",
    })
    assert not planner.patch_source_switched({})


def test_signature_names_the_release_patch_version():
    sig = ("MorpheApp/morphe-cli@v2.6.3@2026-12-03T08:59:34Z|morphe-desktop-2.6.3-all.jar:sha256:x|sha:6ad8;"
           "icysymmetra/tiktok-patches-for-morphe@v0.11.0-dev.7@2026-11-14T15:11:47Z|"
           "patches-0.11.0-dev.6.mpp:sha256:a,patches-0.11.0-dev.7.mpp:sha256:b|sha:8759|role:patch_changelog")
    assert planner._sig_patch_version(sig) == "0.11.0-dev.7"
    assert planner._sig_patch_version("MorpheApp/morphe-cli@v2.6.3|x") == ""
    assert planner._sig_patch_version("gitlab:a/b@err:timeout") == ""


def test_planner_prefers_the_recorded_patch_version():
    entry = {"app_name": "youtube", "source": "rvx", "apk": "youtube-v1-v1.0.0-dev.apk"}
    from unittest import mock
    with mock.patch.object(planner, "CHANNEL", "dev"):
        # Old Pre-release: the name's "-dev" is the channel suffix.
        assert planner._published_patch_version(entry) == "1.0.0"
        # New Pre-release of a "1.0.0-dev" patch bundle: the manifest says so.
        assert planner._published_patch_version({**entry, "patch_version": "1.0.0-dev"}) == "1.0.0-dev"

def test_new_manual_target_is_not_marked_as_previously_published(tmp_path, monkeypatch):
    """A newly registered manual target has no last_channel until a release succeeds."""
    import sys
    from scripts import resolve_manual_channel

    (tmp_path / "sources").mkdir()
    (tmp_path / "apps" / "apkpure").mkdir(parents=True)
    (tmp_path / "sources" / "patchlab.json").write_text("[]", encoding="utf-8")
    (tmp_path / "apps" / "apkpure" / "obsidian.json").write_text(
        json.dumps({"name": "obsidian", "package": "md.obsidian", "version": ""}),
        encoding="utf-8",
    )
    config_path = tmp_path / "patch-config.json"
    config_path.write_text(json.dumps({"patch_list": []}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "resolve_manual_channel.py", "--app", "obsidian", "--source", "patchlab"
    ])

    resolve_manual_channel.main()

    entry = json.loads(config_path.read_text(encoding="utf-8"))["patch_list"][0]
    assert entry["app_name"] == "obsidian"
    assert entry["source"] == "patchlab"
    assert entry["channel"] == "prerelease"
    assert "last_channel" not in entry
