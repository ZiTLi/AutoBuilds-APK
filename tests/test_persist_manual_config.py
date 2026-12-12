"""scripts/persist_manual_config.py: the build job (third-party tools run there,
read-only token) only EXPORTS the new app's package ID and store name; a
separate job rebuilds every file from fixed templates and the workflow input."""
import json
import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MOD = runpy.run_path(str(ROOT / "scripts" / "persist_manual_config.py"))
APP_CONFIG = {"name": "cake-store", "package": "a.b.cake", "version": ""}


def _report(**over):
    data = {"compatibility_validated": True, "app": "cake", "source": "hoo",
            "source_config": "sources/hoo.json", "app_config": "apps/apkpure/cake.json",
            "patch_selection": "patches/cake-hoo.txt", "site_meta_config": "site/meta.json"}
    data.update(over)
    return data


def _build_tree(root: Path, report=None, app_config=APP_CONFIG):
    # what the preparation step leaves in the build job's checkout (third-party
    # code ran there: the content of everything except the package ID is untrusted)
    files = {"sources/hoo.json": "EVIL SOURCE", "patches/cake-hoo.txt": "+evil\n",
             "site/meta.json": json.dumps({"cake": {"category": "EVIL"}}),
             "apps/apkpure/cake.json": json.dumps(app_config)}
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    (root / "manual-updater-test-preparation.json").write_text(json.dumps(report or _report()))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    build = tmp_path / "build"; build.mkdir()
    repo = tmp_path / "repo"; (repo / "site").mkdir(parents=True)
    (repo / "site" / "meta.json").write_text(json.dumps({"existing": {"category": "A"}}))
    (repo / "arch-config.json").write_text("[]")
    monkeypatch.chdir(build)
    return build, repo


def _export(build, tmp_path, **kw):
    art = tmp_path / "artifact"
    MOD["export_config"](Path("."), art, "cake", "hoo")
    return art


def _persist(art, repo_dir, **kw):
    args = dict(app="cake", source="hoo", arch="arm64-v8a", source_repo="https://github.com/Owner/Patches.git")
    args.update(kw)
    return MOD["persist"](art, repo_dir, args["app"], args["source"], args["arch"], args["source_repo"])


def test_files_are_rebuilt_from_templates_not_copied(repo, tmp_path):
    build, repo_dir = repo
    _build_tree(build)
    art = _export(build, tmp_path)
    assert sorted(p.relative_to(art).as_posix() for p in art.rglob("*") if p.is_file()) == [
        "apps/apkpure/cake.json", "manual-updater-test-preparation.json"]   # nothing else leaves the build
    changed = _persist(art, repo_dir)
    assert json.loads((repo_dir / "sources/hoo.json").read_text()) == [
        {"name": "morphe-patches"},
        {"user": "MorpheApp", "repo": "morphe-cli", "tag": "latest", "role": "tool"},
        {"user": "Owner", "repo": "Patches", "tag": ""}]
    assert "evil" not in (repo_dir / "patches/cake-hoo.txt").read_text()
    assert json.loads((repo_dir / "apps/apkpure/cake.json").read_text()) == APP_CONFIG
    assert json.loads((repo_dir / "site/meta.json").read_text()) == {
        "existing": {"category": "A"}, "cake": {"category": "Другое"}}
    assert json.loads((repo_dir / "arch-config.json").read_text()) == [
        {"app_name": "cake", "source": "hoo", "arches": ["arm64-v8a"]}]
    assert set(changed) == {"sources/hoo.json", "apps/apkpure/cake.json", "patches/cake-hoo.txt",
                            "site/meta.json", "arch-config.json"}


def test_existing_files_are_never_overwritten(repo, tmp_path):
    build, repo_dir = repo
    _build_tree(build)
    (repo_dir / "sources").mkdir()
    (repo_dir / "sources/hoo.json").write_text("ORIGINAL")
    art = _export(build, tmp_path)
    _persist(art, repo_dir)
    assert (repo_dir / "sources/hoo.json").read_text() == "ORIGINAL"


@pytest.mark.parametrize("field,value", [
    ("source_config", "sources/other.json"),               # another source
    ("patch_selection", "patches/victim-hoo.txt"),          # another app
    ("app_config", "apps/apkpure/victim.json"),
    ("app_config", "apps/evil/cake.json"),
    ("app_config", "src/telegram.py"),
    ("source_config", ".github/workflows/patch.yml"),
    ("patch_selection", "../outside.txt"),
    ("site_meta_config", "scripts/notify_telegram.py"),
])
def test_anything_but_this_runs_paths_is_refused(repo, tmp_path, field, value):
    build, repo_dir = repo
    _build_tree(build, report=_report(**{field: value}))
    with pytest.raises(SystemExit):
        MOD["export_config"](Path("."), tmp_path / "a", "cake", "hoo")
    art = tmp_path / "b"; art.mkdir()
    (art / "manual-updater-test-preparation.json").write_text(json.dumps(_report(**{field: value})))
    with pytest.raises(SystemExit):
        _persist(art, repo_dir)
    assert not (repo_dir / ".github").exists() and not (repo_dir / "src").exists()


@pytest.mark.parametrize("config", [
    {"name": "x", "package": "a.b", "version": "", "extra": 1},
    {"name": "x", "package": "not a package", "version": ""},
    {"name": "../x", "package": "a.b", "version": ""},
    {"name": "x", "package": "a.b", "version": "1.0"},
    ["list"],
])
def test_app_config_content_is_validated(repo, tmp_path, config):
    build, repo_dir = repo
    _build_tree(build, app_config=config)
    art = _export(build, tmp_path)
    with pytest.raises(SystemExit):
        _persist(art, repo_dir)


def test_unvalidated_report_is_refused(repo, tmp_path):
    build, repo_dir = repo
    art = tmp_path / "artifact"; art.mkdir()
    (art / "manual-updater-test-preparation.json").write_text(json.dumps(_report(compatibility_validated=False)))
    with pytest.raises(SystemExit):
        _persist(art, repo_dir)


@pytest.mark.parametrize("kw", [{"app": "../cake"}, {"source": "a/b"}, {"arch": "x86"},
                                {"source_repo": "https://evil.example/o/r"}, {"source_repo": "justname"}])
def test_bad_inputs_are_refused(repo, tmp_path, kw):
    build, repo_dir = repo
    _build_tree(build)
    art = _export(build, tmp_path)
    with pytest.raises(SystemExit):
        _persist(art, repo_dir, **kw)
