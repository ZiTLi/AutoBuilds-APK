"""Offline tests for the Telegram channel download source (src/telegram.py)."""
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import downloader, telegram  # noqa: E402

PAT = r"^(?:beta_)?plus-.*-(?P<version>\d+(?:\.\d+){3})-\d+\.apk$"
CFG = {"channel": "plusmsgrupdates", "file_pattern": PAT, "scan_limit": 50,
       "package": "org.telegram.plus", "arch": "universal", "version": ""}


def _msg(name, day, mid):
    file = SimpleNamespace(name=name) if name else None
    return SimpleNamespace(id=mid, file=file, document=object(), date=datetime(2026, 12, day, 10, tzinfo=timezone.utc))


MESSAGES = [  # newest first, like Telethon's iter_messages
    _msg(None, 10, 6),
    _msg("beta_plus-armHockey-13.4.6.0-22828.apk", 9, 5),
    _msg("foo.zip", 8, 4),
    _msg("beta_plus-armHockey-13.4.6.0-22800.apk", 7, 3),
    _msg("beta_plus-armHockey-13.4.3.0-22700.apk", 6, 2),
]


class FakeClient:
    def __init__(self):
        self.calls = []

    def connect(self):
        self.calls.append(("connect",))

    def is_user_authorized(self):
        return True

    def disconnect(self):
        self.calls.append(("disconnect",))

    def iter_messages(self, channel, limit=None):
        self.calls.append(("iter", channel, limit))
        return iter(MESSAGES)

    def download_file(self, location, out, part_size_kb=None, file_size=None):
        assert part_size_kb == 512
        out.write(b"PK fake apk")


@pytest.fixture
def fake_client(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(telegram, "_client", lambda: client)
    return client


def test_version_from_name():
    assert telegram.version_from_name("beta_plus-armHockey-13.4.6.0-22828.apk", PAT) == "13.4.6.0"
    assert telegram.version_from_name("plus-13.4.6.0.apk", PAT) is None
    assert telegram.version_from_name("", PAT) is None


def test_find_messages_newest_per_version_skips_non_matching(fake_client):
    found = telegram.find_messages("plus-messenger", CFG)
    assert [v for v, _ in found] == ["13.4.6.0", "13.4.6.0", "13.4.3.0"]
    assert found[0][1].file.name.endswith("22828.apk")
    assert fake_client.calls == [("connect",), ("iter", "plusmsgrupdates", 50), ("disconnect",)]


def test_latest_and_published_at(fake_client):
    assert telegram.get_latest_version("plus-messenger", CFG) == "13.4.6.0"
    assert telegram.get_version_published_at("13.4.3.0", "plus-messenger", CFG).startswith("2026-12-06")
    assert telegram.get_version_published_at("1.0.0.0", "plus-messenger", CFG) is None


def test_no_secrets_skips_without_network(monkeypatch):
    for k in ("TG_SESSION", "TG_API_ID", "TG_API_HASH"):
        monkeypatch.delenv(k, raising=False)
    assert telegram._client() is None
    assert telegram.find_messages("plus-messenger", CFG) == []
    assert telegram.download("13.4.6.0", "plus-messenger", CFG) is None


def test_download_telegram_skips_app_without_config(monkeypatch):
    called = []
    monkeypatch.setattr(telegram, "_client", lambda: called.append(1))
    assert downloader.download_telegram("youtube", "cli", "patches") == (None, None, [])
    assert called == []


def test_has_config():
    assert telegram.has_config("plus-messenger")
    assert not telegram.has_config("youtube")


def test_download_returns_file(fake_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    p = telegram.download("13.4.6.0", "plus-messenger", CFG)
    assert p.name == "beta_plus-armHockey-13.4.6.0-22828.apk" and p.is_file()
    assert telegram.download("9.9.9.9", "plus-messenger", CFG) is None


def test_download_platform_uses_module_download(fake_client, tmp_path, monkeypatch):
    """download_platform takes the file from telegram.download (no HTTP links)."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "apps" / "telegram").mkdir(parents=True)
    (tmp_path / "apps" / "telegram" / "plus-messenger.json").write_text(
        __import__("json").dumps(CFG), encoding="utf-8")
    monkeypatch.setattr(downloader.utils, "ensure_usable_apk", lambda p, *a: p)
    monkeypatch.setattr(downloader.utils, "has_required_abis", lambda p, arch: (True, set()))
    path, version, cands = downloader.download_platform(
        "plus-messenger", "telegram", "cli", "patches", override_version="13.4.6.0")
    assert version == "13.4.6.0" and path.name.endswith("22828.apk")
    assert downloader.get_apk_metadata()["source"] == "telegram"


def test_candidate_versions_never_use_telegram_without_config(monkeypatch, tmp_path):
    """Version-agnostic apps without apps/telegram/<app>.json must not touch Telegram."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "apps" / "apkmirror").mkdir(parents=True)
    (tmp_path / "apps" / "apkmirror" / "someapp.json").write_text('{"package": "x.y"}')
    monkeypatch.setattr(telegram, "_client", lambda: pytest.fail("Telegram used"))
    monkeypatch.setattr(downloader.utils, "get_supported_versions", lambda *a: [])
    monkeypatch.setattr(downloader.apkmirror, "get_latest_version", lambda *a: "1.2.3")
    versions, mode = downloader.get_candidate_versions(
        "someapp", "cli", "patches", ["telegram", "apkmirror"])
    assert (versions, mode) == (["1.2.3"], "latest")


def test_secrets_are_removed_from_environment_for_child_processes():
    """Patch CLIs and bundles from third-party repos run as child processes of
    the build; they must not inherit the owner's Telegram session."""
    import subprocess
    root = Path(__file__).resolve().parents[1]
    code = ("import os, subprocess, sys; from src import telegram; "
            "child = subprocess.run([sys.executable, '-c', "
            "'import os; print(os.environ.get(\"TG_SESSION\", \"-\"))'], "
            "capture_output=True, text=True).stdout.strip(); "
            "print(child, 'TG_SESSION' in os.environ, telegram._secret('TG_SESSION'))")
    env = {**__import__("os").environ, "TG_SESSION": "s3cret", "TG_API_ID": "1", "TG_API_HASH": "h",
           "PYTHONPATH": str(root)}
    out = subprocess.run([sys.executable, "-c", code], cwd=root, env=env,
                         capture_output=True, text=True).stdout.strip().splitlines()[-1]
    assert out == "- False s3cret"


def test_prefetch_then_build_without_session(fake_client, tmp_path, monkeypatch):
    """The session is used only in a separate step that saves the files; the
    build (which runs third-party patch tools) reads them with no session."""
    monkeypatch.chdir(tmp_path)
    saved = telegram.prefetch("plus-messenger", CFG, max_versions=1)
    assert saved == ["13.4.6.0", "13.4.6.0"]
    monkeypatch.setattr(telegram, "_client", lambda: pytest.fail("session used in the build"))
    assert telegram.get_latest_version("plus-messenger", CFG) == "13.4.6.0"
    assert telegram.get_version_published_at("13.4.6.0", "plus-messenger", CFG).startswith("2026-12-09")
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    monkeypatch.setenv("TELEGRAM_PREFETCH_DIR", str(tmp_path / "telegram-prefetch"))
    p = telegram.download("13.4.6.0", "plus-messenger", CFG)
    assert p.name == "beta_plus-armHockey-13.4.6.0-22828.apk" and p.is_file()
    assert telegram.download("13.4.3.0", "plus-messenger", CFG) is None  # not prefetched


def test_prefetch_keeps_newest_versions(fake_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert telegram.prefetch("plus-messenger", CFG, max_versions=3) == ["13.4.6.0", "13.4.6.0", "13.4.3.0"]


def test_fetch_script(fake_client, tmp_path, monkeypatch, capsys):
    import runpy
    root = Path(__file__).resolve().parents[1]
    main = runpy.run_path(str(root / "scripts" / "fetch_telegram_apks.py"))["main"]
    monkeypatch.chdir(tmp_path)
    assert main(["--app", "youtube"]) == 0
    assert "nothing to fetch" in capsys.readouterr().out
    (tmp_path / "apps" / "telegram").mkdir(parents=True)
    (tmp_path / "apps" / "telegram" / "plus-messenger.json").write_text(__import__("json").dumps(CFG))
    assert main(["--app", "plus-messenger", "--versions", "1"]) == 0
    assert (tmp_path / "telegram-prefetch" / "plus-messenger" / "beta_plus-armHockey-13.4.6.0-22828.apk").is_file()


def test_fetch_script_resolves_identifier(tmp_path, monkeypatch):
    import runpy
    root = Path(__file__).resolve().parents[1]
    resolve = runpy.run_path(str(root / "scripts" / "fetch_telegram_apks.py"))["resolve_app"]
    monkeypatch.chdir(tmp_path)
    (tmp_path / "apps" / "telegram").mkdir(parents=True)
    (tmp_path / "apps" / "telegram" / "plus-messenger.json").write_text(__import__("json").dumps(CFG))
    for ident in ("plus-messenger", "Plus Messenger", "org.telegram.plus", " PLUS-MESSENGER "):
        assert resolve(ident) == "plus-messenger", ident
    assert resolve("youtube") is None


def test_matrix_and_resolve_helpers(tmp_path, monkeypatch, capsys):
    import runpy
    root = Path(__file__).resolve().parents[1]
    main = runpy.run_path(str(root / "scripts" / "fetch_telegram_apks.py"))["main"]
    monkeypatch.chdir(tmp_path)
    (tmp_path / "apps" / "telegram").mkdir(parents=True)
    (tmp_path / "apps" / "telegram" / "plus-messenger.json").write_text(__import__("json").dumps(CFG))
    matrix = __import__("json").dumps([{"app_name": "youtube"}, {"app_name": "plus-messenger"},
                                       {"app_name": "plus-messenger"}, "junk"])
    assert main(["--list-apps", matrix]) == 0
    assert capsys.readouterr().out.strip() == "plus-messenger"
    assert main(["--list-apps", "not json"]) == 0 and capsys.readouterr().out.strip() == ""
    assert main(["--resolve", "Plus Messenger"]) == 0 and capsys.readouterr().out.strip() == "plus-messenger"
    assert main(["--resolve", "youtube"]) == 0 and capsys.readouterr().out.strip() == ""


def test_version_pattern_must_match_the_whole_name():
    # re.match would accept trailing junk; the whole file name must match.
    loose = r"beta_plus-.*-(?P<version>\d+(?:\.\d+){3})-\d+\.apk"
    assert telegram.version_from_name("beta_plus-a-1.2.3.4-5.apk", loose) == "1.2.3.4"
    assert telegram.version_from_name("beta_plus-a-1.2.3.4-5.apk.exe", loose) is None


def test_oversized_files_are_skipped(fake_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    big = _msg("beta_plus-armHockey-13.5.0.0-23000.apk", 11, 7)
    big.file.size = telegram.MAX_FILE_BYTES + 1
    MESSAGES.insert(0, big)
    try:
        assert "13.5.0.0" not in [v for v, _ in telegram.find_messages("plus-messenger", CFG)]
        assert telegram.prefetch("plus-messenger", CFG, max_versions=3) == ["13.4.6.0", "13.4.6.0", "13.4.3.0"]
    finally:
        MESSAGES.remove(big)


def test_resolve_and_list_apps_need_only_the_standard_library(tmp_path):
    """telegram-check runs before pip install: no third-party import may happen."""
    import subprocess
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "apps" / "telegram").mkdir(parents=True)
    (tmp_path / "apps" / "telegram" / "plus-messenger.json").write_text(__import__("json").dumps(CFG))
    blocker = ("import sys\n"
               "class B:\n"
               "    def find_spec(self, name, path=None, target=None):\n"
               "        if name.split('.')[0] in ('curl_cffi', 'github', 'telethon', 'requests', 'src'):\n"
               "            raise ImportError('blocked ' + name)\n"
               "sys.meta_path.insert(0, B())\n"
               "import runpy\n"
               f"sys.argv = ['x', '--resolve', 'Plus Messenger']\n"
               f"runpy.run_path({str(root / 'scripts' / 'fetch_telegram_apks.py')!r}, run_name='__main__')\n")
    done = subprocess.run([sys.executable, "-c", blocker], cwd=tmp_path, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "plus-messenger"


def test_config_pattern_accepts_beta_and_stable_names():
    import json
    pat = json.load(open("apps/telegram/plus-messenger.json"))["file_pattern"]
    assert telegram.version_from_name("beta_plus-armHockey-13.4.6.0-22848.apk", pat) == "13.4.6.0"
    assert telegram.version_from_name("plus-armStandalone-13.4.6.0-22841.apk", pat) == "13.4.6.0"
    assert telegram.version_from_name("plus-armStandalone-13.4.6.0-22841.apk.zip", pat) is None
    assert telegram.version_from_name("notes.txt", pat) is None


def test_next_build_of_same_version_after_rejection(fake_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(telegram, "_rejected", {})
    monkeypatch.setattr(telegram, "_served", {})
    telegram.prefetch("plus-messenger", CFG, max_versions=1)
    first = telegram.download("13.4.6.0", "plus-messenger", CFG)
    assert first.name == "beta_plus-armHockey-13.4.6.0-22828.apk"  # newest message
    assert telegram.reject_served("plus-messenger", "13.4.6.0") is True
    second = telegram.download("13.4.6.0", "plus-messenger", CFG)
    assert second.name == "beta_plus-armHockey-13.4.6.0-22800.apk"
    assert telegram.reject_served("plus-messenger", "13.4.6.0") is False
    assert telegram.download("13.4.6.0", "plus-messenger", CFG) is None


def test_build_signature_changes_with_new_build(fake_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    telegram.prefetch("plus-messenger", CFG, max_versions=1)
    sig = telegram.build_signature("plus-messenger", "13.4.6.0")
    assert "22828" in sig and "22800" in sig
    assert telegram.build_signature("plus-messenger", "9.9.9.9") == ""


def test_prefetch_skips_versions_older_than_published(fake_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert telegram.prefetch("plus-messenger", CFG, max_versions=3, min_version="13.4.6.0") == [
        "13.4.6.0", "13.4.6.0"]
    assert telegram.has_builds("plus-messenger", "13.4.6.0")
    assert not telegram.has_builds("plus-messenger", "13.4.3.0")
