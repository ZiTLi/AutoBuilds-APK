import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import prepare_manual_updater as prep


def test_parse_github_repo_accepts_owner_repo_and_url():
    assert prep.parse_github_repo("MorpheApp/example-patches") == ("MorpheApp", "example-patches")
    assert prep.parse_github_repo("https://github.com/MorpheApp/example-patches") == (
        "MorpheApp", "example-patches"
    )


def test_parse_github_repo_rejects_non_github_and_bad_paths():
    for value in ("https://gitlab.com/a/b", "owner", "owner/repo/extra"):
        try:
            prep.parse_github_repo(value)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected invalid repository to be rejected: {value}")


def test_prepare_new_target_creates_only_missing_configs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sources").mkdir()
    (tmp_path / "apps").mkdir()
    (tmp_path / "patches").mkdir()
    result = prep.prepare_target(
        "sample-app", "sample-source", "com.example.sample",
        "MorpheApp/sample-patches", "sample-app-store",
    )
    assert result["package_id"] == "com.example.sample"
    assert json.loads((tmp_path / "sources/sample-source.json").read_text())[2] == {
        "user": "MorpheApp", "repo": "sample-patches", "tag": ""
    }
    assert json.loads((tmp_path / "apps/apkpure/sample-app.json").read_text()) == {
        "name": "sample-app-store", "package": "com.example.sample", "version": ""
    }
    assert "default patch selection" in (tmp_path / "patches/sample-app-sample-source.txt").read_text()


def test_existing_configs_are_preserved_and_package_checked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sources").mkdir()
    (tmp_path / "apps/apkmirror").mkdir(parents=True)
    (tmp_path / "patches").mkdir()
    source = [
        {"name": "sample-app"},
        {"user": "MorpheApp", "repo": "morphe-cli", "tag": "latest", "role": "tool"},
        {"user": "MorpheApp", "repo": "sample-patches", "tag": ""},
    ]
    (tmp_path / "sources/sample-source.json").write_text(json.dumps(source))
    app_cfg = {"org": "example", "name": "sample", "type": "apk", "arch": "universal",
               "dpi": "nodpi", "package": "com.example.sample", "version": ""}
    (tmp_path / "apps/apkmirror/sample-app.json").write_text(json.dumps(app_cfg))
    result = prep.prepare_target(
        "sample-app", "sample-source", "com.example.sample",
        "MorpheApp/sample-patches",
    )
    assert result["created"] == [str(Path("patches/sample-app-sample-source.txt"))]
    assert json.loads((tmp_path / "apps/apkmirror/sample-app.json").read_text()) == app_cfg
    try:
        prep.prepare_target("sample-app", "sample-source", "com.other.package",
                            "MorpheApp/sample-patches")
    except ValueError as error:
        assert "Package ID mismatch" in str(error)
    else:
        raise AssertionError("Package ID mismatch must fail without overwriting the config")


def test_missing_source_requires_repository_and_package(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sources").mkdir()
    (tmp_path / "apps").mkdir()
    try:
        prep.prepare_target("sample-app", "sample-source", "", "")
    except ValueError as error:
        assert "package_id is required" in str(error)
    else:
        raise AssertionError("Missing package ID must be rejected")
