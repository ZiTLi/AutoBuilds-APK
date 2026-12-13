"""Full reset removes generated publication state without touching source configuration."""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import manage_releases  # noqa: E402


def test_reset_generated_state_clears_history_and_site_outputs():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, content in {
            "build-failures.json": '[{"app":"demo"}]',
            "build-report.json": '{"apps":{"demo|source|release":{}},"history":[{"app":"demo","source":"source"}]}',
            "failed-pairs.json": '{"demo|source|release":[]}',
            "obtainium-apps.json": '[{"id":"demo"}]',
            "obtainium-status.json": '[{"slug":"demo"}]',
        }.items():
            (root / name).write_text(content, encoding="utf-8")

        feed = root / "docs" / "feed"
        feed.mkdir(parents=True)
        (feed / ".gitkeep").write_text("", encoding="utf-8")
        (feed / "demo.html").write_text("generated", encoding="utf-8")
        (feed / "demo.json").write_text("{}", encoding="utf-8")
        docs = root / "docs"
        (docs / "index.html").write_text("generated catalog", encoding="utf-8")
        (docs / "assets").mkdir()
        (docs / "assets" / "site.css").write_text("preserve", encoding="utf-8")

        manage_releases.reset_generated_state(root)

        assert json.loads((root / "build-failures.json").read_text()) == []
        assert json.loads((root / "build-report.json").read_text()) == {"apps": {}, "history": []}
        assert json.loads((root / "failed-pairs.json").read_text()) == {}
        assert json.loads((root / "obtainium-apps.json").read_text()) == []
        assert json.loads((root / "obtainium-status.json").read_text()) == []
        assert sorted(p.name for p in feed.iterdir()) == [".gitkeep"]
        assert not (docs / "index.html").exists()
        assert (docs / "assets" / "site.css").read_text() == "preserve"


def test_reset_preserves_patch_and_site_configuration():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "patch-config.json").write_text('{"patch_list":[{"app_name":"demo"}]}')
        (root / "site").mkdir()
        (root / "site" / "meta.json").write_text('{"demo":{"description":"keep"}}')
        before_patch = (root / "patch-config.json").read_text()
        before_meta = (root / "site" / "meta.json").read_text()

        manage_releases.reset_generated_state(root)

        assert (root / "patch-config.json").read_text() == before_patch
        assert (root / "site" / "meta.json").read_text() == before_meta


def test_finished_test_releases_and_their_orphan_tags_are_planned_for_deletion():
    releases = [{"tag_name": "updater-ci-111"}, {"tag_name": "updater-ci-222"},
                {"tag_name": "updater-patch"}, {"tag_name": "youtube-v1-v2"}]
    tags = {"updater-ci-111", "updater-ci-222", "updater-ci-333", "updater-ci-444",
            "updater-patch", "youtube-v1-v2", "updater-ci-x"}
    running = {"222", "444"}
    delete, orphans, keep = manage_releases.plan_test_releases(
        releases, tags, lambda run_id: run_id not in running)
    assert delete == {"updater-ci-111"}
    assert orphans == {"updater-ci-333"}
    assert keep == {"updater-ci-222", "updater-ci-444"}


def test_test_release_is_kept_when_its_run_state_is_unknown(monkeypatch):
    class Result:
        def __init__(self, code, out="", err=""):
            self.returncode, self.stdout, self.stderr = code, out, err
    answers = {
        "1": Result(0, "completed\n"), "2": Result(0, "in_progress\n"),
        "3": Result(1, err="gh: Not Found (HTTP 404)"), "4": Result(1, err="HTTP 502"),
    }
    monkeypatch.setattr(manage_releases.subprocess, "run",
                        lambda cmd, **kw: answers[cmd[2].rsplit("/", 1)[1]])
    assert manage_releases.test_run_finished("1", "o/r") is True
    assert manage_releases.test_run_finished("2", "o/r") is False
    assert manage_releases.test_run_finished("3", "o/r") is True   # run deleted: its release is left over
    assert manage_releases.test_run_finished("4", "o/r") is False  # unknown: keep
    assert manage_releases.test_run_finished("1", "") is False
