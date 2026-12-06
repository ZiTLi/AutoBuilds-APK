"""Obtainium keeps working when Pre-release drops the "dev" names.

Users already have the settings from obtainium-apps.json stored in Obtainium;
they never change on their phones. Those settings must match old Pre-release
files (...-dev.apk in a dev-... release), new ones (same name as a Release)
and a move between the two channels, and give the same version as the
APK's own versionName ("<app> v<patches>").
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.channel import apk_filename, release_tag  # noqa: E402
from src.version_name import build_version_name  # noqa: E402

BASE = "https://github.com/ZiTLi/AutoBuilds-APK/releases/download"


def stored_settings():
    for entry in json.loads((ROOT / "obtainium-apps.json").read_text(encoding="utf-8")):
        slug = entry["url"].rsplit("/", 1)[-1].removesuffix(".html")
        yield slug, json.loads(entry["additionalSettings"])


def obtainium_version(settings, url):
    """apkFilterRegEx on the link and on "<hash>-<file>", then the version."""
    assert re.search(settings["apkFilterRegEx"], url), url
    assert re.search(settings["apkFilterRegEx"], "123456789-" + url.rsplit("/", 1)[-1]), url
    m = re.search(settings["versionExtractionRegEx"], url)
    assert m, url
    return settings["matchGroupToUse"].replace("$1", m.group(1)).replace("$2", m.group(2))


def test_rar_example_old_and_new_names():
    slug = "rar"
    settings = dict(stored_settings())[slug]
    old = f"{BASE}/dev-rar-v7.23.build134-v1.23.1/rar-v7.23.build134-v1.23.1-dev.apk"
    new = f"{BASE}/rar-v7.23.build134-v1.23.1/rar-v7.23.build134-v1.23.1.apk"
    assert release_tag("rar", "7.23.build134", "1.23.1", "dev") == "rar-v7.23.build134-v1.23.1"
    assert apk_filename("rar", "7.23.build134", "rushiranpise", "1.23.1", "dev") == "rar-v7.23.build134-v1.23.1.apk"
    assert obtainium_version(settings, old) == obtainium_version(settings, new) == "7.23.build134 v1.23.1"
    assert obtainium_version(settings, new) == build_version_name("7.23.build134", "1.23.1")


def test_every_imported_app_survives_the_rename_and_a_channel_move():
    versions = [("21.45.90", "1.57.0"), ("12.46.1-prod.01", "3.1.0"), ("8.2.1", "1.19.0-dev.9")]
    for slug, settings in stored_settings():
        for app_ver, patch_ver in versions:
            want = build_version_name(app_ver, patch_ver)
            name = f"{slug}-v{app_ver}-v{patch_ver}"
            # Old Pre-release, then the same build as a new Pre-release, then
            # moved to Release: the same tag and file, only the GitHub flag.
            for url in (f"{BASE}/dev-{name}/{name}-dev.apk", f"{BASE}/{name}/{name}.apk"):
                assert obtainium_version(settings, url) == want, (slug, url)


def test_page_with_the_new_link_only_is_unambiguous():
    """The release tag now has the file's shape; the version still comes from the file."""
    for slug, settings in stored_settings():
        url = f"{BASE}/{slug}-v2.0-v3.0/{slug}-v2.0-v3.0.apk"
        m = re.search(settings["versionExtractionRegEx"], url)
        assert m.start() == url.rindex("/"), slug
