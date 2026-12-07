import base64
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
    (tmp_path / "site").mkdir()
    (tmp_path / "site/meta.json").write_text(json.dumps({"_categories": ["Другое"]}))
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
    assert json.loads((tmp_path / "site/meta.json").read_text())["sample-app"]["category"] == "Другое"


def test_existing_configs_are_preserved_and_package_checked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sources").mkdir()
    (tmp_path / "apps/apkmirror").mkdir(parents=True)
    (tmp_path / "patches").mkdir()
    (tmp_path / "site").mkdir()
    (tmp_path / "site/meta.json").write_text(json.dumps({"_categories": ["Другое"], "sample-app": {"category": "Обучение"}}))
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



def test_resolve_repository_target_by_app_name_and_package_id(monkeypatch):
    metadata = {
        "patches": [
            {"name": "Patch A", "compatiblePackages": [
                {"packageName": "md.obsidian", "name": "Obsidian"}
            ]},
            {"name": "Patch B", "compatiblePackages": [
                {"packageName": "md.obsidian", "name": "Obsidian"}
            ]},
        ]
    }
    encoded = base64.b64encode(json.dumps(metadata).encode()).decode()

    def fake_api(url):
        if url.endswith("/contents/patches-list.json"):
            return {"content": encoded}
        if url.endswith("/releases/latest"):
            return {"tag_name": "v1.2.3", "assets": [{"name": "patches-1.2.3.mpp"}]}
        raise AssertionError(url)

    monkeypatch.setattr(prep, "github_api_json", fake_api)
    by_name = prep.resolve_repository_target("Obsidian", "https://github.com/stivencop-lab/PatchLab")
    by_id = prep.resolve_repository_target("md.obsidian", "https://github.com/stivencop-lab/PatchLab")
    assert by_name["package_id"] == "md.obsidian"
    assert by_name["app"] == "obsidian"
    assert by_name["source"] == "patchlab"
    assert by_name["repository_url"] == "https://github.com/stivencop-lab/PatchLab"
    assert by_id["package_id"] == "md.obsidian"


def test_resolve_repository_target_rejects_unknown_or_ambiguous_app(monkeypatch):
    metadata = {"patches": [
        {"compatiblePackages": [{"packageName": "com.example.one", "name": "Example"}]},
        {"compatiblePackages": [{"packageName": "com.example.two", "name": "Example"}]},
    ]}
    encoded = base64.b64encode(json.dumps(metadata).encode()).decode()
    monkeypatch.setattr(prep, "github_api_json", lambda url: (
        {"content": encoded} if url.endswith("/contents/patches-list.json")
        else {"tag_name": "v1", "assets": [{"name": "patches.mpp"}]}
    ))
    try:
        prep.resolve_repository_target("MissingApp", "owner/repo")
    except ValueError as error:
        assert "was not found" in str(error)
    else:
        raise AssertionError("Unknown app must be rejected")
    try:
        prep.resolve_repository_target("Example", "owner/repo")
    except ValueError as error:
        assert "multiple package IDs" in str(error)
    else:
        raise AssertionError("Ambiguous app name must be rejected")


def test_resolve_repository_target_requires_mpp_release_asset(monkeypatch):
    metadata = {"patches": [
        {"compatiblePackages": [{"packageName": "com.example.app", "name": "Example"}]}
    ]}
    encoded = base64.b64encode(json.dumps(metadata).encode()).decode()
    monkeypatch.setattr(prep, "github_api_json", lambda url: (
        {"content": encoded} if url.endswith("/contents/patches-list.json")
        else {"tag_name": "v1", "assets": [{"name": "source.zip"}]}
    ))
    try:
        prep.resolve_repository_target("com.example.app", "owner/repo")
    except ValueError as error:
        assert "no .mpp patch bundle" in str(error)
    else:
        raise AssertionError("Missing .mpp release asset must be rejected")


def test_resolve_repo_name_accepts_only_unique_exact_name(monkeypatch):
    monkeypatch.setattr(prep, "github_api_json", lambda url: {
        "items": [{"name": "PatchLab", "full_name": "stivencop-lab/PatchLab"}]
    })
    assert prep.resolve_repo_name("PatchLab") == "stivencop-lab/PatchLab"


def test_resolve_repo_name_rejects_ambiguous_name(monkeypatch):
    monkeypatch.setattr(prep, "github_api_json", lambda url: {
        "items": [
            {"name": "PatchLab", "full_name": "owner-one/PatchLab"},
            {"name": "PatchLab", "full_name": "owner-two/PatchLab"},
        ]
    })
    try:
        prep.resolve_repo_name("PatchLab")
    except ValueError as error:
        assert "ambiguous" in str(error)
    else:
        raise AssertionError("Ambiguous repository name must be rejected")