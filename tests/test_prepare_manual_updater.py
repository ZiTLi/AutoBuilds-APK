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



def _repo_dir(tmp_path, monkeypatch, sources=None, apps=None, pairs=()):
    """An empty checkout with the given sources/<slug>.json, apps/apkmirror/<slug>.json
    and patch-config.json pairs; network access fails unless a test fakes it."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sources").mkdir()
    (tmp_path / "apps/apkmirror").mkdir(parents=True)
    for slug, repo in (sources or {}).items():
        owner, name = repo.split("/")
        (tmp_path / f"sources/{slug}.json").write_text(json.dumps([
            {"name": "morphe-patches"},
            {"user": "MorpheApp", "repo": "morphe-cli", "tag": "latest", "role": "tool"},
            {"user": owner, "repo": name, "tag": ""},
        ]))
    for slug, package in (apps or {}).items():
        (tmp_path / f"apps/apkmirror/{slug}.json").write_text(json.dumps({"name": slug, "package": package}))
    (tmp_path / "patch-config.json").write_text(json.dumps(
        {"patch_list": [{"app_name": a, "source": s} for a, s in pairs]}))

    def no_network(url, *args, **kwargs):
        raise AssertionError(f"unexpected network request: {url}")
    monkeypatch.setattr(prep, "github_request", no_network)


def _fake_github(monkeypatch, metadata=None, releases=None, json_asset=None):
    releases = releases if releases is not None else [
        {"tag_name": "v1.2.3", "assets": [{"name": "patches-1.2.3.mpp"}]}]
    calls = []

    def fake_request(url, accept="application/vnd.github+json", timeout=60, auth=True):
        calls.append(url)
        if "/contents/patches-list.json" in url:
            if metadata is None:
                raise prep.GitHubNotFound(url)
            assert accept == "application/vnd.github.raw+json"
            return json.dumps(metadata).encode()
        if "/contents/patches.json" in url:
            raise prep.GitHubNotFound(url)
        if url.endswith("/releases/latest"):
            if not releases:
                raise prep.GitHubNotFound(url)
            return json.dumps(releases[0]).encode()
        if "/releases?" in url:
            return json.dumps(releases).encode()
        if json_asset is not None and url == "https://example.invalid/patches-list.json":
            assert auth is False
            return json.dumps(json_asset).encode()
        raise AssertionError(url)
    monkeypatch.setattr(prep, "github_request", fake_request)
    return calls


OBSIDIAN = {"patches": [
    {"name": "Patch A", "compatiblePackages": [{"packageName": "md.obsidian", "name": "Obsidian"}]},
    {"name": "Patch B", "compatiblePackages": [{"packageName": "md.obsidian", "name": "Obsidian"}]},
]}


def test_resolve_repository_target_by_app_name_and_package_id(tmp_path, monkeypatch):
    _repo_dir(tmp_path, monkeypatch)
    _fake_github(monkeypatch, OBSIDIAN)
    by_name = prep.resolve_repository_target("Obsidian", "https://github.com/stivencop-lab/PatchLab")
    by_id = prep.resolve_repository_target("md.obsidian", "https://github.com/stivencop-lab/PatchLab")
    assert by_name["package_id"] == "md.obsidian"
    assert by_name["app"] == "obsidian"
    assert by_name["source"] == "patchlab"
    assert by_name["repository_url"] == "https://github.com/stivencop-lab/PatchLab"
    assert by_id["package_id"] == "md.obsidian"


def test_patch_list_over_one_megabyte_is_read_raw(tmp_path, monkeypatch):
    # The JSON contents answer has an empty "content" over 1 MB; the raw answer is the file.
    big = {"patches": OBSIDIAN["patches"] + [
        {"name": f"Filler {i}", "description": "x" * 200, "compatiblePackages": None} for i in range(6000)]}
    assert len(json.dumps(big)) > 1_000_000
    _repo_dir(tmp_path, monkeypatch)
    _fake_github(monkeypatch, big)
    assert prep.resolve_repository_target("Obsidian", "owner/patches")["package_id"] == "md.obsidian"


def test_known_app_and_source_need_no_patch_list(tmp_path, monkeypatch):
    # Viber + hxreborn/morphe-patches: the published slugs, not "morphe-patches".
    _repo_dir(tmp_path, monkeypatch, sources={"hxreborn": "hxreborn/morphe-patches",
                                               "morphe": "MorpheApp/morphe-patches"},
              apps={"viber": "com.viber.voip"}, pairs=[("viber", "hxreborn")])
    for repo in ("https://github.com/hxreborn/morphe-patches", "hxreborn/morphe-patches",
                 "hxreborn", "HXREBORN"):
        for app in ("viber", "Viber", "com.viber.voip"):
            target = prep.resolve_repository_target(app, repo)
            assert (target["app"], target["source"], target["package_id"]) == (
                "viber", "hxreborn", "com.viber.voip"), (app, repo)


def test_known_repo_name_shared_by_several_sources_is_ambiguous(tmp_path, monkeypatch):
    _repo_dir(tmp_path, monkeypatch, sources={"hxreborn": "hxreborn/morphe-patches",
                                               "morphe": "MorpheApp/morphe-patches"})
    try:
        prep.resolve_repository_target("viber", "morphe-patches")
    except ValueError as error:
        assert "several known sources" in str(error)
    else:
        raise AssertionError("A repository name shared by known sources must be rejected")


def test_known_app_new_to_a_known_source_keeps_both_slugs(tmp_path, monkeypatch):
    _repo_dir(tmp_path, monkeypatch, sources={"hxreborn": "hxreborn/morphe-patches"},
              apps={"youtube-music": "com.google.android.apps.youtube.music"})
    metadata = {"patches": [{"compatiblePackages": [
        {"packageName": "com.google.android.apps.youtube.music", "name": "YouTube Music"}]}]}
    _fake_github(monkeypatch, metadata)
    target = prep.resolve_repository_target("YouTube Music", "hxreborn/morphe-patches")
    assert (target["app"], target["source"]) == ("youtube-music", "hxreborn")


def test_new_source_does_not_take_an_existing_source_name(tmp_path, monkeypatch):
    _repo_dir(tmp_path, monkeypatch, sources={"morphe-patches": "MorpheApp/morphe-patches"})
    _fake_github(monkeypatch, OBSIDIAN)
    target = prep.resolve_repository_target("Obsidian", "https://github.com/someone/morphe-patches")
    assert target["source"] == "someone-morphe-patches"
    assert target["repository_url"] == "https://github.com/someone/morphe-patches"


def test_repo_inside_a_multi_repo_source_is_not_duplicated(tmp_path, monkeypatch):
    _repo_dir(tmp_path, monkeypatch)
    (tmp_path / "sources/combo.json").write_text(json.dumps([
        {"name": "combo"}, {"user": "MorpheApp", "repo": "morphe-cli", "role": "tool"},
        {"user": "a", "repo": "patches-one"}, {"user": "b", "repo": "patches-two"}]))
    _fake_github(monkeypatch, OBSIDIAN)
    try:
        prep.resolve_repository_target("Obsidian", "b/patches-two")
    except ValueError as error:
        assert "combo" in str(error)
    else:
        raise AssertionError("A repository already in a source must not become a new source")


def test_patch_list_attached_to_a_release_is_used(tmp_path, monkeypatch):
    _repo_dir(tmp_path, monkeypatch)
    releases = [{"tag_name": "v2", "assets": [
        {"name": "patches-2.mpp"},
        {"name": "patches-list.json", "browser_download_url": "https://example.invalid/patches-list.json"}]}]
    _fake_github(monkeypatch, None, releases, json_asset=OBSIDIAN)
    assert prep.resolve_repository_target("Obsidian", "owner/patches")["app"] == "obsidian"


def test_without_patch_list_a_package_id_is_accepted_but_a_name_is_not(tmp_path, monkeypatch):
    _repo_dir(tmp_path, monkeypatch)
    _fake_github(monkeypatch, None)
    target = prep.resolve_repository_target("com.example.app", "owner/patches")
    assert target["package_id"] == "com.example.app"
    assert prep.APP_RE.fullmatch(target["app"])
    try:
        prep.resolve_repository_target("Example", "owner/patches")
    except ValueError as error:
        assert "exact Android package ID" in str(error)
    else:
        raise AssertionError("An app name without a patch list must be rejected")


def test_resolve_repository_target_rejects_unknown_or_ambiguous_app(tmp_path, monkeypatch):
    _repo_dir(tmp_path, monkeypatch)
    _fake_github(monkeypatch, {"patches": [
        {"compatiblePackages": [{"packageName": "com.example.one", "name": "Example"}]},
        {"compatiblePackages": [{"packageName": "com.example.two", "name": "Example"}]},
    ]})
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


def test_resolve_repository_target_requires_mpp_release_asset(tmp_path, monkeypatch):
    _repo_dir(tmp_path, monkeypatch)
    _fake_github(monkeypatch, {"patches": [
        {"compatiblePackages": [{"packageName": "com.example.app", "name": "Example"}]}]},
        releases=[{"tag_name": "v1", "assets": [{"name": "source.zip"}]}])
    try:
        prep.resolve_repository_target("com.example.app", "owner/repo")
    except ValueError as error:
        assert "no release with an .mpp patch bundle" in str(error)
    else:
        raise AssertionError("Missing .mpp release asset must be rejected")


def test_prerelease_only_repository_is_accepted(tmp_path, monkeypatch):
    # /releases/latest ignores pre-releases; the release list still has the bundle.
    _repo_dir(tmp_path, monkeypatch)
    _fake_github(monkeypatch, OBSIDIAN, releases=[])
    monkeypatch.setattr(prep, "github_api_json", lambda url: (
        [{"tag_name": "v1-dev.1", "prerelease": True, "assets": [{"name": "p.mpp"}]}]
        if "/releases?" in url else (_ for _ in ()).throw(prep.GitHubNotFound(url))))
    assert prep.resolve_repository_target("Obsidian", "owner/repo")["source"] == "repo"


class _Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


def _http_error(code, headers=None):
    import urllib.error
    return urllib.error.HTTPError("https://api.github.com/x", code, "error", headers or {}, None)


def test_github_request_retries_transient_errors(monkeypatch):
    import urllib.error
    answers = [_http_error(503), urllib.error.URLError("reset"), _http_error(429, {"Retry-After": "3"}), b"ok"]
    waits = []

    def fake_urlopen(request, timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Response(answer)
    monkeypatch.setattr(prep.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(prep, "_sleep", waits.append)
    assert prep.github_request("https://api.github.com/x") == b"ok"
    assert waits == [2.0, 4.0, 3.0]


def test_github_request_does_not_retry_404_or_forbidden(monkeypatch):
    for error, expected in ((_http_error(404), prep.GitHubNotFound), (_http_error(403), RuntimeError)):
        calls = []

        def fake_urlopen(request, timeout, error=error):
            calls.append(1)
            raise error
        monkeypatch.setattr(prep.urllib.request, "urlopen", fake_urlopen)
        monkeypatch.setattr(prep, "_sleep", lambda s: None)
        try:
            prep.github_request("https://api.github.com/x")
        except expected:
            pass
        else:
            raise AssertionError(f"{expected.__name__} expected")
        assert calls == [1]


def test_github_request_waits_for_rate_limit_reset_but_not_too_long(monkeypatch):
    import time as _time
    now = _time.time()
    soon = _http_error(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(now + 20))})
    assert 15 <= prep._retry_wait(soon, 1) <= 22
    late = _http_error(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(now + 3600))})
    assert prep._retry_wait(late, 1) is None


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