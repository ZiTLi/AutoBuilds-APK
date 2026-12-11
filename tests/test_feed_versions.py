"""Build tool and Updater versions travel build_meta -> record -> manifest -> feed,
so the next Telegram post can show "old -> new" for them."""
import json
import os
import runpy
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from src import extra_patches  # noqa: E402
from src import __main__ as pipeline  # noqa: E402
import update_obtainium  # noqa: E402


def test_updater_version():
    details = [{"source": "other", "version": "9"}, {"source": "updater", "version": "1.7.1"}]
    assert extra_patches.updater_version(details) == "1.7.1"
    assert extra_patches.updater_version([]) == ""
    assert extra_patches.updater_version(None) == ""


def test_build_meta_records_tool(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pipeline._write_build_meta("compat", "2026-12-10 10:00:00", "", tool="morphe-desktop 2.6.4")
    assert json.loads(Path("build_meta.json").read_text())["tool"] == "morphe-desktop 2.6.4"


def test_record_copies_tool_and_extra_details(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("build_meta.json").write_text(json.dumps({
        "tool": "morphe-desktop 2.6.4",
        "extra_patch_details": [{"source": "updater", "version": "1.7.1"}]}))
    apk = tmp_path / "plus-messenger-v13.4.6.0-v2.7.0.apk"
    apk.write_bytes(b"x")
    module = runpy.run_path(str(ROOT / "scripts" / "record_build.py"))
    main = module["main"]
    g = main.__globals__
    monkeypatch.setitem(g, "extract_package_id", lambda p: "org.telegram.plus")
    monkeypatch.setitem(g, "extract_version_code", lambda p: 1)
    monkeypatch.setenv("APP_NAME", "plus-messenger")
    monkeypatch.setenv("SOURCE", "plusmessenger")
    monkeypatch.setenv("APK_PATH", str(apk))
    monkeypatch.setenv("ARCH", "universal")
    assert main() == 0
    record = json.loads(next(Path("build_records").glob("*.json")).read_text())
    assert record["tool"] == "morphe-desktop 2.6.4"
    assert record["extra_patch_details"] == [{"source": "updater", "version": "1.7.1"}]


def _run_obtainium(tmp, entry_extra):
    (tmp / "app-manifests").mkdir()
    (tmp / "patch-config.json").write_text(json.dumps({"patch_list": [
        {"app_name": "plus-messenger", "source": "plusmessenger", "channel": "prerelease",
         "last_channel": "prerelease"}]}))
    entry = {"arch": "universal", "package_id": "org.telegram.plus",
             "apk": "plus-messenger-v13.4.6.0-v2.7.0.apk", **entry_extra}
    (tmp / "app-manifests" / "plus-messenger__plusmessenger.json").write_text(json.dumps({
        "app_name": "plus-messenger", "source": "plusmessenger", "channel": "prerelease",
        "app_version": "13.4.6.0", "patch_version": "2.7.0",
        "release_tag": "plus-messenger-v13.4.6.0-v2.7.0",
        "entries": {"plus-messenger|plusmessenger|universal": entry}}))
    with mock.patch.multiple(update_obtainium, CONFIG=tmp / "patch-config.json",
                             MANIFEST_DIR=tmp / "app-manifests", OUTPUT=tmp / "o.json",
                             STATUS_OUTPUT=tmp / "s.json", FEED_DIR=tmp / "feed"):
        update_obtainium.main()
    return json.loads((tmp / "feed" / "plus-messenger.json").read_text())


def test_feed_has_tool_and_updater_versions(tmp_path):
    feed = _run_obtainium(tmp_path, {"tool": "morphe-desktop 2.6.4",
                                     "extra_patch_details": [{"source": "updater", "version": "1.7.1"}]})
    assert feed["tool_version"] == "morphe-desktop 2.6.4"
    assert feed["updater_version"] == "1.7.1"


def test_feed_without_versions_is_empty_strings(tmp_path):
    feed = _run_obtainium(tmp_path, {})
    assert feed["tool_version"] == "" and feed["updater_version"] == ""
