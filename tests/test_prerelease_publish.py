"""publish_app_release.py against an in-memory GitHub: Pre-release is a flag.

Covers a first Pre-release, moving the same pair between Release and
Pre-release (same tag, only the flag flips), a newer version in the other
channel, an old "dev-" release next to new ones, and a Package ID change.
"""
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import publish_app_release as pub  # noqa: E402
from src.channel import find_channel_release  # noqa: E402

PKG = "com.rarlab.rar"


class FakeGitHub:
    def __init__(self):
        self.releases = {}   # tag -> release dict
        self.files = {}      # (tag, name) -> bytes
        self.calls = []
        self.clock = 0

    def _tick(self):
        self.clock += 1
        return f"2026-12-06T10:{self.clock:02d}:00Z"

    def add(self, tag, prerelease, files):
        self.releases[tag] = {"tag_name": tag, "name": tag, "prerelease": prerelease, "draft": False,
                              "published_at": self._tick(), "assets": []}
        for name, data in files.items():
            self.files[(tag, name)] = data
            self.releases[tag]["assets"].append({"name": name})

    def gh(self, args):
        self.calls.append(list(args))
        if args[:2] == ["api", "--paginate"]:
            return json.dumps([list(self.releases.values())])
        cmd, tag = args[1], args[2] if len(args) > 2 else ""
        opts = args[3:]
        if cmd == "create":
            assert tag not in self.releases, "tag exists"
            self.add(tag, "--prerelease" in opts, {})
            self.releases[tag]["name"] = opts[opts.index("--title") + 1]
            return ""
        if cmd == "edit":
            rel = self.releases[tag]
            rel["name"] = opts[opts.index("--title") + 1]
            for o in opts:
                if o.startswith("--prerelease="):
                    rel["prerelease"] = o.endswith("true")
            return ""
        if cmd == "upload":
            for path in [o for o in opts if o.startswith("/")]:
                name = Path(path).name
                self.files[(tag, name)] = Path(path).read_bytes()
                if name not in {a["name"] for a in self.releases[tag]["assets"]}:
                    self.releases[tag]["assets"].append({"name": name})
            return ""
        if cmd == "download":
            pattern = opts[opts.index("--pattern") + 1]
            out = Path(opts[opts.index("--dir") + 1])
            (out / pattern).write_bytes(self.files[(tag, pattern)])
            return ""
        if cmd == "view":
            rel = self.releases[tag]
            return json.dumps({"publishedAt": rel["published_at"], "assets": rel["assets"],
                               "name": rel["name"], "tagName": tag, "isPrerelease": rel["prerelease"]})
        if cmd == "delete-asset":
            return ""
        raise AssertionError(args)


@pytest.fixture
def github(monkeypatch, tmp_path):
    fake = FakeGitHub()
    monkeypatch.setattr(pub, "gh", fake.gh)
    real_run = subprocess.run

    def run(cmd, *a, **k):
        if cmd[:3] == ["gh", "release", "view"]:
            return types.SimpleNamespace(returncode=0 if cmd[3] in fake.releases else 1, stdout="", stderr="")
        if "generate_release_notes.py" in " ".join(map(str, cmd)):
            channel = cmd[cmd.index("--channel") + 1]
            fake.calls.append(["notes", channel])
            return types.SimpleNamespace(returncode=0, stdout=f"- Канал: {channel}\n", stderr="")
        return real_run(cmd, *a, **k)

    monkeypatch.setattr(pub.subprocess, "run", run)
    monkeypatch.setenv("GITHUB_REPOSITORY", "ZiTLi/AutoBuilds-APK")
    monkeypatch.setenv("GH_TOKEN", "x")
    monkeypatch.chdir(tmp_path)
    fake.tmp = tmp_path
    fake.package = PKG
    monkeypatch.setattr(pub, "extract_package_id", lambda apk: fake.package)
    monkeypatch.setattr(pub, "extract_version_code", lambda apk: 346013387)
    return fake


def publish(github, channel, app_ver, patch_ver, package=PKG):
    github.package = package
    run_dir = github.tmp / f"run{github.clock}{channel}"
    apks, records = run_dir / "apks", run_dir / "records"
    apks.mkdir(parents=True)
    records.mkdir()
    apk = f"rar-v{app_ver}-v{patch_ver}.apk"
    (apks / apk).write_bytes(b"apk")
    (records / "r.json").write_text(json.dumps({
        "app_name": "rar", "source": "rushiranpise", "key": "rar|rushiranpise|universal",
        "arch": "universal", "apk": apk, "package_id": package, "resolved_version": app_ver}))
    planner = run_dir / "plan.json"
    planner.write_text(json.dumps({"entries": {"rar|rushiranpise|universal": {
        "app_name": "rar", "source": "rushiranpise", "arch": "universal", "source_sig": "sig"}}}))
    argv = ["publish_app_release.py", "--app", "rar", "--source", "rushiranpise", "--channel", channel,
            "--apks-dir", str(apks), "--records-dir", str(records), "--planner-manifest", str(planner)]
    old = sys.argv
    sys.argv = argv
    try:
        pub.main()
    finally:
        sys.argv = old


def manifest(github, tag):
    return json.loads(github.files[(tag, "manifest-rar.json")])


def test_first_prerelease_uses_release_names_and_the_github_flag(github):
    publish(github, "prerelease", "7.23.build134", "1.23.1")
    rel = github.releases["rar-v7.23.build134-v1.23.1"]
    assert rel["prerelease"] is True
    assert rel["name"].endswith(" 7.23.build134 v1.23.1") and "DEV" not in rel["name"]
    assert {a["name"] for a in rel["assets"]} == {"rar-v7.23.build134-v1.23.1.apk", "manifest-rar.json"}
    m = manifest(github, "rar-v7.23.build134-v1.23.1")
    assert m["channel"] == "prerelease" and m["entries"]["rar|rushiranpise|universal"]["patch_version"] == "1.23.1"
    assert ["notes", "prerelease"] in github.calls


def test_release_to_prerelease_and_back_moves_the_same_release(github):
    publish(github, "release", "7.23", "1.23.1")
    tag = "rar-v7.23-v1.23.1"
    assert github.releases[tag]["prerelease"] is False
    publish(github, "prerelease", "7.23", "1.23.1")          # switched to Pre-release, same versions
    assert list(github.releases) == [tag]              # no second release
    assert github.releases[tag]["prerelease"] is True
    assert manifest(github, tag)["channel"] == "prerelease"
    releases = list(github.releases.values())
    assert find_channel_release(releases, "rar", "rushiranpise", "prerelease")[0]["tag_name"] == tag
    assert find_channel_release(releases, "rar", "rushiranpise", "release")[0] is None
    publish(github, "release", "7.23", "1.23.1")          # and back
    assert github.releases[tag]["prerelease"] is False
    assert manifest(github, tag)["channel"] == "release"


def test_newer_version_in_the_other_channel_keeps_the_old_release(github):
    publish(github, "release", "7.22", "1.23.0")
    publish(github, "prerelease", "7.23", "1.23.1")
    releases = list(github.releases.values())
    assert find_channel_release(releases, "rar", "rushiranpise", "release")[0]["tag_name"] == "rar-v7.22-v1.23.0"
    assert find_channel_release(releases, "rar", "rushiranpise", "prerelease")[0]["tag_name"] == "rar-v7.23-v1.23.1"


def test_old_dev_release_counts_as_prerelease_and_guards_the_package(github):
    old = json.dumps({"app_name": "rar", "source": "rushiranpise", "channel": "dev",
                      "entries": {"k": {"package_id": PKG}}}).encode()
    github.add("dev-rar-v7.23.build134-v1.23.1", False,
               {"manifest-dev-rar.json": old, "rar-v7.23.build134-v1.23.1-dev.apk": b"apk"})
    publish(github, "release", "7.24", "1.24.0")          # verified against the old Pre-release
    assert any(c[:2] == ["release", "download"] and "manifest-dev-rar.json" in c for c in github.calls)
    with pytest.raises(RuntimeError, match="Package ID continuity"):
        publish(github, "release", "7.25", "1.24.0", package="com.other")


def test_moving_a_release_with_another_package_is_refused(github):
    publish(github, "release", "7.23", "1.23.1")
    with pytest.raises(RuntimeError, match="Package ID continuity"):
        publish(github, "prerelease", "7.23", "1.23.1", package="com.other")
    assert github.releases["rar-v7.23-v1.23.1"]["prerelease"] is False   # untouched
