"""The feed carries the patch list for the in-app "Patch status" screen."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_site  # noqa: E402


def _app(**kw):
    base = {"slug": "viber", "extras": [], "patch_details": [], "patches_on": [], "patches_off": [], "applied": None}
    base.update(kw)
    return base


def test_groups_follow_the_site_order_and_carry_descriptions():
    app = _app(
        extras=[{"name": "AutoBuilds updater", "description_ru": "Автообновление", "description_en": "Auto update"}],
        patch_details=[
            {"name": "Off one", "description": "d", "on": False, "skipped": False},
            {"name": "Skipped one", "description": "s", "on": True, "skipped": True},
            {"name": "On one", "description": "o", "on": True, "skipped": False,
             "description_ru": "вкл", "description_en": "on"},
        ])
    got = build_site.feed_patch_list(app)
    assert [(p["name"], p["status"]) for p in got] == [
        ("AutoBuilds updater", "on"), ("On one", "on"), ("Skipped one", "skipped"), ("Off one", "off")]
    assert got[0]["ours"] and not got[1]["ours"]
    assert got[1]["description_ru"] == "вкл" and got[1]["description_en"] == "on"
    assert got[2]["description_ru"] == "s" == got[2]["description_en"]


def test_falls_back_to_patch_file_names():
    app = _app(patches_on=["A", "B"], patches_off=["C"], applied=["A"])
    got = build_site.feed_patch_list(app)
    assert [(p["name"], p["status"]) for p in got] == [("A", "on"), ("B", "skipped"), ("C", "off")]


def test_add_patches_to_feed_keeps_schema(tmp_path):
    feed = tmp_path / "feed"
    feed.mkdir()
    (feed / "viber.json").write_text(json.dumps({"schema": 1, "slug": "viber"}))
    build_site.add_patches_to_feed(tmp_path, [_app(patches_on=["A"])])
    data = json.loads((feed / "viber.json").read_text())
    assert data["schema"] == 1 and data["patches"][0]["name"] == "A"


def test_no_patches_leaves_the_feed_alone(tmp_path):
    feed = tmp_path / "feed"
    feed.mkdir()
    (feed / "viber.json").write_text(json.dumps({"schema": 1}))
    build_site.add_patches_to_feed(tmp_path, [_app()])
    assert "patches" not in json.loads((feed / "viber.json").read_text())
