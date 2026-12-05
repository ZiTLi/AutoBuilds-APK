"""Fixes from the 2026-12-05 audit check: Codeberg release lists, the letter
case of the "Hoo" source, and planning when one published manifest can't be read."""

import importlib.util
import json
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from src import extra_patches  # noqa: E402
import build_site  # noqa: E402


def _load_planner():
    spec = importlib.util.spec_from_file_location(
        "check_app_updates_audit_tests", ROOT / "scripts" / "check_app_updates.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


planner = _load_planner()


def test_codeberg_release_list_gives_a_real_signature():
    releases = [{"tag_name": "v2", "published_at": "2026-12-05"},
                {"tag_name": "v1", "published_at": "2026-12-01"}]
    with mock.patch.object(planner.provider_utils, "fetch_json", lambda url: releases):
        sig = planner._fetch_codeberg_signature("u", "r", "")
    assert sig == "v2@2026-12-05"
    assert not planner._is_unreliable_source_sig(sig)


def test_bundle_fetch_error_is_an_unreliable_signature():
    def boom(url):
        raise OSError("down")
    with mock.patch.object(planner.provider_utils, "fetch_json", boom):
        sig = planner._fetch_bundle_signature("https://example.com/b.json")
    assert planner._is_unreliable_source_sig(sig)


def test_updater_feed_url_is_lowercase():
    values = extra_patches.option_values("cake", "Hoo", "universal", "dev")
    url = extra_patches._fill("https://x/feed/{app}-{source}.json", values)
    assert url == "https://x/feed/cake-hoo.json"


def test_site_finds_source_file_whatever_the_case():
    assert build_site.source_file("hoo").name == "Hoo.json"


@pytest.mark.parametrize("name", ["smart_launcher", "cake"])
def test_manual_build_accepts_names_from_patch_config(name):
    import re
    text = (ROOT / "scripts" / "resolve_manual_channel.py").read_text(encoding="utf-8")
    pattern = re.search(r're\.fullmatch\(r"([^"]+)", app\)', text).group(1)
    assert re.fullmatch(pattern, name)


def _releases(*pairs):
    return [[{"tag_name": f"{app}-v1-v1", "published_at": "2026-12-01",
              "assets": [{"name": planner.manifest_asset_name(app, src, "auto")}]}
             for app, src in pairs]]


def _fake_gh(releases, broken=()):
    def run(args, timeout=120):
        if args[0] == "api":
            return 0, json.dumps(releases), ""
        tag, asset, out_dir = args[2], args[6], Path(args[8])
        if tag in broken:
            return 1, "", "HTTP 502"
        app = tag.split("-v")[0]
        src = asset.removesuffix(".json").rsplit("-", 1)[-1]
        (out_dir / asset).write_text(json.dumps({
            "app_name": app, "source": src, "channel": "auto",
            "entries": {f"{app}|{src}|universal": {"apk": f"{app}.apk"}}}))
        return 0, "", ""
    return run


def _config(*pairs):
    return [{"app_name": a, "source": s, "auto": True, "last_channel": "auto"} for a, s in pairs]


def test_pair_not_published_in_channel_is_planned_as_new(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(planner, "load_patch_config", lambda: _config(("aaa", "s"), ("bbb", "s")))
    monkeypatch.setattr(planner, "run_gh", _fake_gh(_releases(("aaa", "s"))))
    manifest, _ = planner.fetch_dedicated_release_state()
    assert manifest is not None
    assert list(manifest["entries"]) == ["aaa|s|universal"]


def test_unreadable_manifest_fails_planning_instead_of_full_rebuild(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(planner, "load_patch_config", lambda: _config(("aaa", "s")))
    monkeypatch.setattr(planner, "run_gh", _fake_gh(_releases(("aaa", "s")), broken={"aaa-v1-v1"}))
    monkeypatch.setattr(planner.time, "sleep", lambda s: None)
    with pytest.raises(planner.ManifestStateError):
        planner.fetch_dedicated_release_state()


def test_retry_recovers_from_one_failure(monkeypatch):
    calls = iter([(1, "", "HTTP 502"), (0, "ok", "")])
    monkeypatch.setattr(planner, "run_gh", lambda args, timeout=120: next(calls))
    monkeypatch.setattr(planner.time, "sleep", lambda s: None)
    assert planner.run_gh_retry(["api", "x"]) == (0, "ok", "")


GIN = ("MorpheApp/morphe-cli@v1.5.0@2026-11-01|a|sha:1;"
       "ginDoki19/GinArena-patch@v2.18.0@2026-12-05|b|sha:2|role:patch_changelog")
HAI = ("MorpheApp/morphe-cli@v1.5.0@2026-11-01|a|sha:1;"
       "HaiGH-Space/morphe-patches@v1.3.1@2026-12-05|c|sha:3|role:patch_changelog")


def test_patch_repos_leave_out_tools():
    assert planner._patch_repos(GIN) == {"gindoki19/ginarena-patch"}


def test_switched_patch_repository_is_detected():
    assert planner.patch_source_switched({"source_sig": GIN, "pending_source_sig": HAI})
    assert not planner.patch_source_switched({"source_sig": GIN, "pending_source_sig": GIN})
    assert not planner.patch_source_switched({"source_sig": GIN, "pending_source_sig": ""})


def test_floor_after_switch_keeps_app_version_only():
    from src.release_floor import ReleaseFloor
    floor = ReleaseFloor(app_version="26.11.1", patch_version="", force=False)
    assert floor.pair_allowed("26.11.2", "1.3.1")
    assert floor.pair_allowed("26.11.1", "1.3.1")
    assert not floor.pair_allowed("26.11.0", "1.3.1")
