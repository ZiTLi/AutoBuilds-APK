"""Offline tests for AUTO/DEV release channel naming and compatibility."""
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
    apk_filename, channel_for_entry, extract_patch_version, is_auto_entry, manifest_asset_name,
    release_matches_channel, release_tag, release_title, validate_slugs,
)


def test_legacy_config_defaults_to_auto():
    assert is_auto_entry({"app_name": "youtube", "source": "rvx"}) is True
    assert channel_for_entry({"app_name": "youtube", "source": "rvx"}) == "auto"


def test_false_config_selects_dev_and_true_selects_auto():
    assert channel_for_entry({"app_name": "youtube", "source": "rvx", "auto": False}) == "dev"
    assert channel_for_entry({"app_name": "youtube", "source": "rvx", "auto": True}) == "auto"


def test_non_boolean_auto_is_rejected():
    try:
        is_auto_entry({"app_name": "youtube", "source": "rvx", "auto": "false"})
    except ValueError:
        return
    raise AssertionError("string auto values must be rejected")


def test_release_names_are_separate_but_app_version_name_stays_channel_neutral():
    assert release_tag("youtube", "21.45.90", "1.57.0", "auto") == "youtube-v21.45.90-v1.57.0"
    assert release_tag("youtube", "21.45.90", "1.57.0", "dev") == "dev-youtube-v21.45.90-v1.57.0"
    assert release_title("YouTube 21.45.90 v1.57.0", "auto") == "YouTube 21.45.90 v1.57.0"
    assert release_title("YouTube 21.45.90 v1.57.0", "dev") == "YouTube 21.45.90 v1.57.0 DEV"


def test_apk_and_manifest_names_are_channel_specific():
    assert apk_filename("youtube", "21.45.90", "rvx", "1.57.0", "auto") == "youtube-v21.45.90-v1.57.0.apk"
    assert apk_filename("youtube", "21.45.90", "rvx", "1.57.0", "dev") == "youtube-v21.45.90-v1.57.0-dev.apk"
    assert manifest_asset_name("youtube", "rvx", "auto") == "manifest-youtube.json"
    assert manifest_asset_name("youtube", "rvx", "dev") == "manifest-dev-youtube.json"
    # The second source of an app has its own slug from patch-config.json.
    assert apk_filename("youtube", "21.45.90", "morphe", "1.2.0", "dev") == "youtube-morphe-v21.45.90-v1.2.0-dev.apk"
    assert release_tag("youtube", "21.45.90", "1.2.0", "dev", "morphe") == "dev-youtube-morphe-v21.45.90-v1.2.0"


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
    assert extract_patch_version("youtube-v21.45.90-v1.57.0-dev.apk", "youtube", "rvx", "dev") == "1.57.0"
    assert extract_version_from_filename("youtube-v21.45.90-v1.57.0-dev.apk", "youtube", "rvx") == "21.45.90"
    assert extract_version_from_filename("youtube-morphe-v21.45.90-v1.2.0.apk", "youtube", "morphe") == "21.45.90"


def test_release_channel_tag_matching():
    assert release_matches_channel("youtube-v1-v1", "auto")
    assert not release_matches_channel("dev-youtube-v1-v1", "auto")
    assert release_matches_channel("dev-youtube-v1-v1", "dev")
    assert not release_matches_channel("youtube-v1-v1", "dev")


def test_patch_version_parser_accepts_only_matching_channel_suffix():
    assert extract_patch_version(
        "youtube-v21.45.90-rvx-v1.57.0.apk", "youtube", "rvx", "auto"
    ) == "1.57.0"
    assert extract_patch_version(
        "youtube-v21.45.90-rvx-v1.57.0-dev.apk", "youtube", "rvx", "dev"
    ) == "1.57.0"
    for filename, channel in (
        ("youtube-v21.45.90-rvx-v1.57.0-dev.apk", "auto"),
        ("youtube-v21.45.90-rvx-v1.57.0.apk", "dev"),
    ):
        try:
            extract_patch_version(filename, "youtube", "rvx", channel)
        except ValueError:
            continue
        raise AssertionError("mismatched APK channel must be rejected")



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
            planner.CHANNEL = "dev"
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
