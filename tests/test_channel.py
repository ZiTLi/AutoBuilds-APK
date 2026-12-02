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
    release_matches_channel, release_tag, release_title,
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
    assert apk_filename("youtube", "21.45.90", "rvx", "1.57.0", "auto") == "youtube-v21.45.90-rvx-v1.57.0.apk"
    assert apk_filename("youtube", "21.45.90", "rvx", "1.57.0", "dev") == "youtube-v21.45.90-rvx-v1.57.0-dev.apk"
    assert manifest_asset_name("youtube", "rvx", "auto") == "manifest-youtube-rvx.json"
    assert manifest_asset_name("youtube", "rvx", "dev") == "manifest-dev-youtube-rvx.json"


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
