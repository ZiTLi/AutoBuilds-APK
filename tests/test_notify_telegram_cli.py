"""scripts/notify_telegram.py: what it posts and when it stays silent (offline)."""
import json
import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

APK = "plus-messenger-v13.4.6.0-v2.7.0.apk"


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for k in ("TG_BOT_TOKEN", "TG_API_ID", "TG_API_HASH"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "records").mkdir()
    (tmp_path / "apks").mkdir()
    (tmp_path / "apks" / APK).write_bytes(b"apk")
    (tmp_path / "records" / "plus-messenger__plusmessenger__universal.json").write_text(json.dumps({
        "apk": APK, "app_name": "plus-messenger", "source": "plusmessenger", "arch": "universal",
        "resolved_version": "13.4.6.0", "tool": "morphe-desktop 2.6.4",
        "extra_patch_details": [{"source": "updater", "version": "1.7.1"}]}))
    (tmp_path / "records" / "other__x__universal.json").write_text(json.dumps({"apk": "other.apk"}))
    (tmp_path / "feed").mkdir()
    feed = {"app_version": "13.4.3.0", "patch_version": "2.4.0"}
    (tmp_path / "feed" / "plus-messenger.json").write_text(json.dumps(feed))
    (tmp_path / "notify.json").write_text('{"enabled": true, "chat": "@AutoBuildsAPK"}')
    module = runpy.run_path(str(ROOT / "scripts" / "notify_telegram.py"))

    def run(*extra, feed_data=None):
        if feed_data is not None:
            (tmp_path / "feed" / "plus-messenger.json").write_text(json.dumps(feed_data))
        argv = ["--app", "plus-messenger", "--source", "plusmessenger",
                "--records-dir", "records", "--apks-dir", "apks",
                "--feed-dir", "feed", "--config", "notify.json", *extra]
        return module["main"](argv)
    run.module = module
    run.tmp = tmp_path
    return run


def test_dry_run_prints_post(cli, capsys):
    assert cli("--dry-run") == 0
    out = capsys.readouterr().out
    assert "Plus Messenger: 13.4.3.0 → 13.4.6.0" in out
    assert "plusmessenger (патч): 2.4.0 → 2.7.0" in out
    assert "Updater: 1.7.1" in out and "Инструмент: morphe-desktop 2.6.4" in out
    assert APK in out and "other.apk" not in out


def test_nothing_changed_is_silent(cli, capsys):
    same = {"app_version": "13.4.6.0", "patch_version": "2.7.0",
            "updater_version": "1.7.1", "tool_version": "morphe-desktop 2.6.4"}
    assert cli("--dry-run", feed_data=same) == 0
    out = capsys.readouterr().out
    assert "nothing changed" in out and "<b>" not in out


def test_disabled_is_silent(cli, capsys):
    (cli.tmp / "notify.json").write_text('{"enabled": false, "chat": "@x"}')
    assert cli("--dry-run") == 0
    assert "disabled" in capsys.readouterr().out


def test_missing_token_warns_without_client(cli, capsys, monkeypatch):
    monkeypatch.setitem(cli.module["main"].__globals__, "_send",
                        lambda *a, **k: pytest.fail("client used"))
    assert cli() == 0
    assert "::warning::" in capsys.readouterr().out


def test_send_errors_never_fail(cli, capsys, monkeypatch):
    monkeypatch.setenv("TG_BOT_TOKEN", "1:x")
    monkeypatch.setenv("TG_API_ID", "1")
    monkeypatch.setenv("TG_API_HASH", "h")

    def boom(*a, **k):
        raise RuntimeError("network down")
    monkeypatch.setitem(cli.module["main"].__globals__, "_send", boom)
    assert cli() == 0
    out = capsys.readouterr().out
    assert "::warning::" in out and "1:x" not in out


def test_send_called_with_files_and_caption(cli, monkeypatch):
    monkeypatch.setenv("TG_BOT_TOKEN", "1:x")
    monkeypatch.setenv("TG_API_ID", "1")
    monkeypatch.setenv("TG_API_HASH", "h")
    sent = {}
    monkeypatch.setitem(cli.module["main"].__globals__, "_send",
                        lambda chat, text, files: sent.update(chat=chat, text=text, files=files))
    assert cli() == 0
    assert sent["chat"] == "@AutoBuildsAPK"
    assert [Path(f).name for f in sent["files"]] == [APK]
    assert sent["text"].startswith("<b>Plus Messenger</b>")


def test_no_records_warns(cli, capsys):
    for f in (cli.tmp / "records").glob("plus-messenger__*"):
        f.unlink()
    assert cli("--dry-run") == 0
    assert "::warning::" in capsys.readouterr().out


class Flood(Exception):
    def __init__(self, seconds):
        self.seconds = seconds


class FakeBot:
    def __init__(self, fail_file=0, wait=5):
        self.messages, self.files, self.fail_file, self.wait = [], [], fail_file, wait

    def send_message(self, chat, text, **kw):
        self.messages.append(text)
        return type("M", (), {"id": 42})()

    def send_file(self, chat, file, **kw):
        if self.fail_file:
            self.fail_file -= 1
            raise Flood(self.wait)
        self.files.append((file, kw.get("caption"), kw.get("reply_to")))


def _deliver():
    return runpy.run_path(str(ROOT / "scripts" / "notify_telegram.py"))["_deliver"]


def test_flood_wait_retries_only_the_failed_call():
    bot, slept = FakeBot(fail_file=1), []
    _deliver()(bot, "@c", "x" * 2000, [Path("a.apk")], flood_error=Flood, sleep=slept.append)
    assert len(bot.messages) == 1                      # the text is not sent twice
    assert bot.files == [("a.apk", None, 42)]          # the file still replies to it
    assert slept == [6]


def test_long_flood_wait_gives_up():
    bot = FakeBot(fail_file=1, wait=600)
    with pytest.raises(Flood):
        _deliver()(bot, "@c", "short", [Path("a.apk")], flood_error=Flood, sleep=lambda s: pytest.fail("slept"))


def test_several_apks_go_as_one_album():
    bot = FakeBot()
    _deliver()(bot, "@c", "short", [Path("a.apk"), Path("b.apk")], flood_error=Flood, sleep=lambda s: None)
    assert bot.files == [(["a.apk", "b.apk"], "short", None)] and bot.messages == []


def test_apk_path_must_stay_inside_apks_dir(cli, capsys):
    rec = cli.tmp / "records" / "plus-messenger__plusmessenger__universal.json"
    data = json.loads(rec.read_text())
    data["apk"] = "../secret.apk"
    rec.write_text(json.dumps(data))
    (cli.tmp / "secret.apk").write_bytes(b"x")
    assert cli("--dry-run") == 0
    out = capsys.readouterr().out
    assert "::warning::" in out and "<b>" not in out


def test_inside_helper(tmp_path):
    inside = runpy.run_path(str(ROOT / "scripts" / "notify_telegram.py"))["_inside"]
    (tmp_path / "apks").mkdir()
    assert inside(tmp_path / "apks", "a.apk") == (tmp_path / "apks" / "a.apk").resolve()
    for bad in ("../a.apk", "/etc/passwd", "sub/../../a.apk", "x/a.apk"):
        with pytest.raises(ValueError):
            inside(tmp_path / "apks", bad)
