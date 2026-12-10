"""scripts/remove_app.py removes one app (or one pair) from every repository file."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import remove_app  # noqa: E402


def _copy_repo(tmp: Path) -> Path:
    for name in ("patches", "sources", "apps", "site"):
        shutil.copytree(ROOT / name, tmp / name)
    for name in ("patch-config.json", "arch-config.json"):
        shutil.copy(ROOT / name, tmp / name)
    # Keep hxreborn referenced by another app so this test verifies shared-source retention.
    config_path = tmp / "patch-config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["patch_list"].append({"app_name": "other-app", "source": "hxreborn", "channel": "prerelease"})
    config_path.write_text(json.dumps(config), encoding="utf-8")
    (tmp / "docs" / "feed").mkdir(parents=True)
    for slug in ("viber", "youtube", "youtube-morphe"):
        (tmp / "docs" / "feed" / f"{slug}.html").write_text("x")
        (tmp / "docs" / "feed" / f"{slug}.json").write_text("{}")
    base = "https://zitli.github.io/AutoBuilds-APK/feed"
    (tmp / "obtainium-apps.json").write_text(json.dumps(
        [{"id": "com.viber.voip", "url": f"{base}/viber.html"}, {"id": "y", "url": f"{base}/youtube.html"}]))
    (tmp / "obtainium-status.json").write_text(json.dumps(
        [{"app_name": "viber", "source": "hxreborn"}, {"app_name": "youtube", "source": "rvx"}]))
    (tmp / "failed-pairs.json").write_text(json.dumps({"viber|hxreborn|dev": [], "youtube|rvx|auto": []}))
    (tmp / "build-failures.json").write_text(json.dumps([{"app": "viber", "source": "hxreborn"}]))
    (tmp / "build-report.json").write_text(json.dumps({
        "updated_at": "", "apps": {"viber|hxreborn|dev": {}},
        "history": [{"app": "viber", "source": "hxreborn"},
                    {"app": "youtube", "source": "rvx"}]}))
    return tmp


def test_remove_whole_app():
    with tempfile.TemporaryDirectory() as d:
        root = _copy_repo(Path(d))
        slugs, pairs = remove_app.remove("viber", root=root)
        assert slugs == ["viber"] and pairs == ["viber:hxreborn"]
        cfg = json.loads((root / "patch-config.json").read_text())
        assert not any(e["app_name"] == "viber" for e in cfg["patch_list"])
        assert not list(root.glob("apps/*/viber.json"))
        assert not list(root.glob("patches/viber-*.txt"))
        assert (root / "sources" / "hxreborn.json").is_file()  # other apps still use it
        assert "viber" not in json.loads((root / "site" / "meta.json").read_text())
        assert not (root / "docs" / "feed" / "viber.html").exists()
        assert (root / "docs" / "feed" / "youtube.html").exists()
        assert [e["id"] for e in json.loads((root / "obtainium-apps.json").read_text())] == ["y"]
        assert list(json.loads((root / "failed-pairs.json").read_text())) == ["youtube|rvx|auto"]
        assert json.loads((root / "build-failures.json").read_text()) == []
        build_report = json.loads((root / "build-report.json").read_text())
        assert build_report["apps"] == {}
        assert build_report["history"] == [{"app": "youtube", "source": "rvx"}]


def test_unknown_app_is_an_error():
    with tempfile.TemporaryDirectory() as d:
        root = _copy_repo(Path(d))
        try:
            remove_app.remove("no-such-app", root=root)
        except ValueError:
            return
        raise AssertionError("unknown app must fail")
