"""Telegram post text and the rules for when to send it (src/telegram_notify.py)."""
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.telegram_notify import (  # noqa: E402
    build_post, description_for, has_changes, hashtags, load_config, split_caption,
)

KYIV = ZoneInfo("Europe/Kyiv")
NOW = datetime(2026, 12, 10, 12, tzinfo=KYIV)
BEFORE = {"app": "13.4.3.0", "patch": "2.4.0", "updater": "1.7.0", "tool": "morphe-desktop 2.6.3"}
AFTER = {"app": "13.4.6.0", "patch": "2.7.0", "updater": "1.7.1", "tool": "morphe-desktop 2.6.4"}

EXPECTED = """<b>Plus Messenger</b> · plusmessenger
Обновление от 10.12.26

Plus Messenger: 13.4.3.0 → 13.4.6.0
plusmessenger (патч): 2.4.0 → 2.7.0
Updater: 1.7.0 → 1.7.1
Инструмент: morphe-desktop 2.6.3 → 2.6.4

<a href="https://github.com/ZiTLi/AutoBuilds-APK">GitHub</a> | <a href="https://zitli.github.io/AutoBuilds-APK/">Сайт</a> | <a href="https://zitli.github.io/AutoBuilds-APK/feed/plus-messenger.html">Скачать с сайта</a>

Описание: Desc &amp; more

#PlusMessenger #plusmessenger"""


def _post(before=BEFORE, after=AFTER):
    return build_post("plus-messenger", "plusmessenger", "plus-messenger", before, after, NOW, "Desc & more")


def test_post_matches_spec_example():
    assert _post() == EXPECTED


def test_unchanged_and_unknown_lines_have_no_arrow():
    text = _post(before={"app": "13.4.6.0", "patch": "2.7.0", "updater": "", "tool": ""})
    assert "Plus Messenger: 13.4.6.0\n" in text
    assert "Updater: 1.7.1\n" in text and "Инструмент: morphe-desktop 2.6.4\n" in text
    assert "→" not in text


def test_no_updater_line_without_updater():
    assert "Updater" not in _post(after={**AFTER, "updater": ""})


def test_date_is_kyiv():
    late_utc = datetime(2026, 12, 10, 23, 30, tzinfo=ZoneInfo("UTC"))  # 11.12 in Kyiv
    text = build_post("plus-messenger", "plusmessenger", "plus-messenger", BEFORE, AFTER, late_utc, "d")
    assert "Обновление от 11.12.26" in text


def test_has_changes():
    same = {"app": "1", "patch": "2", "updater": "3", "tool": "t"}
    assert not has_changes(same, dict(same))
    assert has_changes(same, {**same, "tool": "t2"})
    assert has_changes({**same, "tool": ""}, same)  # old feed without tool_version
    assert not has_changes({**same, "updater": ""}, {**same, "updater": ""})


def test_config_disabled_missing_broken(tmp_path):
    assert load_config(tmp_path / "nope.json") is None
    (tmp_path / "a.json").write_text('{"enabled": false, "chat": "@x"}')
    assert load_config(tmp_path / "a.json") is None
    (tmp_path / "b.json").write_text("{oops")
    assert load_config(tmp_path / "b.json") is None
    (tmp_path / "d.json").write_text('{"enabled": true, "chat": ""}')
    assert load_config(tmp_path / "d.json") is None
    (tmp_path / "c.json").write_text('{"enabled": true, "chat": "@x"}')
    assert load_config(tmp_path / "c.json")["chat"] == "@x"


def test_repo_config_posts_to_autobuilds_channel():
    root = Path(__file__).resolve().parents[1]
    assert json.loads((root / "telegram-notify.json").read_text()) == {
        "enabled": True, "chat": "@AutoBuildsAPK"}


def test_split_caption():
    assert split_caption("a" * 1024) == ("a" * 1024, "")
    assert split_caption("a" * 1025) == (None, "a" * 1025)


def test_hashtags():
    assert hashtags("Plus Messenger", "plusmessenger") == "#PlusMessenger #plusmessenger"
    assert hashtags("YouTube Music", "morphe-patches") == "#YouTubeMusic #morphe_patches"


def test_description_for(tmp_path):
    meta = tmp_path / "meta.json"
    meta.write_text(json.dumps({"plus-messenger": {"description": "Клиент Telegram"}}), encoding="utf-8")
    assert description_for("plus-messenger", "plusmessenger", meta) == "Клиент Telegram"
    assert description_for("rar", "x", meta) == "Пропатченная сборка Rar с патчами x."
