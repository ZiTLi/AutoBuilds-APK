"""scripts/persist_manual_config.py: the build job (third-party tools run there,
read-only token) only EXPORTS the new app configuration as an artifact; a
separate job validates it against a whitelist and commits it."""
import json
import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MOD = runpy.run_path(str(ROOT / "scripts" / "persist_manual_config.py"))


def _report(**over):
    data = {"compatibility_validated": True, "app": "cake", "source": "hoo",
            "source_config": "sources/hoo.json", "app_config": "apps/apkpure/cake.json",
            "patch_selection": "patches/cake-hoo.txt", "site_meta_config": "site/meta.json"}
    data.update(over)
    return data


def _build_tree(root: Path, report):
    for rel, text in {"sources/hoo.json": '[{"name": "morphe-patches"}]',
                      "apps/apkpure/cake.json": '{"package": "a.b"}',
                      "patches/cake-hoo.txt": "+x\n",
                      "site/meta.json": json.dumps({"cake": {"category": "Другое"}, "other": {}}),
                      "patch-config.json": "{}"}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    (root / "manual-updater-test-preparation.json").write_text(json.dumps(report))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    build = tmp_path / "build"; build.mkdir()
    repo = tmp_path / "repo"; (repo / "site").mkdir(parents=True)
    (repo / "site" / "meta.json").write_text(json.dumps({"existing": {"category": "A"}}))
    (repo / "arch-config.json").write_text("[]")
    monkeypatch.chdir(build)
    return build, repo


def test_export_then_persist(repo, tmp_path):
    build, repo_dir = repo
    _build_tree(build, _report())
    art = tmp_path / "artifact"
    MOD["export_config"](Path("."), art)
    files = MOD["persist"](art, repo_dir, "cake", "hoo", "arm64-v8a")
    assert (repo_dir / "sources/hoo.json").is_file() and (repo_dir / "patches/cake-hoo.txt").is_file()
    meta = json.loads((repo_dir / "site/meta.json").read_text())
    assert meta == {"existing": {"category": "A"}, "cake": {"category": "Другое"}}  # only the new key
    assert json.loads((repo_dir / "arch-config.json").read_text()) == [
        {"app_name": "cake", "source": "hoo", "arches": ["arm64-v8a"]}]
    assert set(files) == {"sources/hoo.json", "apps/apkpure/cake.json", "patches/cake-hoo.txt",
                          "site/meta.json", "arch-config.json"}


def test_existing_files_are_never_overwritten(repo, tmp_path):
    build, repo_dir = repo
    _build_tree(build, _report())
    (repo_dir / "sources").mkdir()
    (repo_dir / "sources/hoo.json").write_text("ORIGINAL")
    art = tmp_path / "artifact"
    MOD["export_config"](Path("."), art)
    MOD["persist"](art, repo_dir, "cake", "hoo", "universal")
    assert (repo_dir / "sources/hoo.json").read_text() == "ORIGINAL"


@pytest.mark.parametrize("field,value", [
    ("source_config", ".github/workflows/patch.yml"),
    ("app_config", "src/telegram.py"),
    ("patch_selection", "../outside.txt"),
    ("app_config", "apps/evil/cake.json"),
    ("source_config", "sources/../scripts/x.json"),
    ("site_meta_config", "scripts/notify_telegram.py"),
])
def test_paths_outside_the_whitelist_are_refused(repo, tmp_path, field, value):
    build, repo_dir = repo
    _build_tree(build, _report(**{field: value}))
    art = tmp_path / "artifact"; art.mkdir()
    (art / "manual-updater-test-preparation.json").write_text(json.dumps(_report(**{field: value})))
    with pytest.raises(SystemExit):
        MOD["persist"](art, repo_dir, "cake", "hoo", "universal")
    assert not (repo_dir / ".github").exists() and not (repo_dir / "src").exists()


def test_unvalidated_report_is_refused(repo, tmp_path):
    build, repo_dir = repo
    art = tmp_path / "artifact"; art.mkdir()
    (art / "manual-updater-test-preparation.json").write_text(json.dumps(_report(compatibility_validated=False)))
    with pytest.raises(SystemExit):
        MOD["persist"](art, repo_dir, "cake", "hoo", "universal")


def test_bad_names_are_refused(repo, tmp_path):
    build, repo_dir = repo
    art = tmp_path / "artifact"; art.mkdir()
    (art / "manual-updater-test-preparation.json").write_text(json.dumps(_report()))
    with pytest.raises(SystemExit):
        MOD["persist"](art, repo_dir, "../cake", "hoo", "universal")
    with pytest.raises(SystemExit):
        MOD["persist"](art, repo_dir, "cake", "hoo", "x86")
