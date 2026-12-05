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
    (tmp / "build-report.json").write_text(json.dumps({"updated_at": "", "apps": {"viber|hxreborn|dev": {}}}))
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
        assert json.loads((root / "build-report.json").read_text())["apps"] == {}


def test_remove_one_pair_keeps_the_app():
    with tempfile.TemporaryDirectory() as d:
        root = _copy_repo(Path(d))
        slugs, _ = remove_app.remove("youtube", "morphe", root=root)
        assert slugs == ["youtube-morphe"]
        cfg = json.loads((root / "patch-config.json").read_text())
        assert [e["source"] for e in cfg["patch_list"] if e["app_name"] == "youtube"] == ["rvx"]
        assert list(root.glob("apps/*/youtube.json"))
        assert (root / "docs" / "feed" / "youtube.html").exists()
        assert not (root / "docs" / "feed" / "youtube-morphe.html").exists()


def test_unknown_app_is_an_error():
    with tempfile.TemporaryDirectory() as d:
        root = _copy_repo(Path(d))
        try:
            remove_app.remove("no-such-app", root=root)
        except ValueError:
            return
        raise AssertionError("unknown app must fail")
