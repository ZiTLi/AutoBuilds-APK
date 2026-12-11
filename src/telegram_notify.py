"""Text of the Telegram post about a published build, and when to send it.

Pure functions, no network: scripts/notify_telegram.py does the sending.
Settings: telegram-notify.json in the repository root:
  {"enabled": true, "chat": "@AutoBuildsAPK"}
"enabled": false (or a missing/broken file) turns the posts off.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.app_naming import get_app_label

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "telegram-notify.json"
SITE_META = ROOT / "site" / "meta.json"
REPO_URL = "https://github.com/ZiTLi/AutoBuilds-APK"
SITE_URL = "https://zitli.github.io/AutoBuilds-APK/"
KYIV = ZoneInfo("Europe/Kyiv")
CAPTION_LIMIT = 1024  # Telegram limit for a file caption
KEYS = ("app", "patch", "updater", "tool")


def load_config(path: Path = CONFIG_PATH) -> dict | None:
    """The settings when posting is on, else None."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("enabled") is not True:
        return None
    chat = str(data.get("chat") or "").strip()
    if not chat:
        return None
    return {**data, "chat": chat}


def has_changes(before: dict, after: dict) -> bool:
    """True when any of the four versions changed or its previous value is unknown."""
    for key in KEYS:
        old, new = str(before.get(key) or ""), str(after.get(key) or "")
        if new and old != new:
            return True
    return False


def _line(label: str, old: str, new: str) -> str:
    old, new = str(old or ""), str(new or "")
    if not old or old == new:
        return f"{html.escape(label)}: {html.escape(new)}"
    # "morphe-desktop 2.6.3" -> "morphe-desktop 2.6.4": name once, then old -> new.
    old_name, _, old_ver = old.rpartition(" ")
    new_name, _, new_ver = new.rpartition(" ")
    if old_name and old_name == new_name:
        value = f"{html.escape(new_name)} {html.escape(old_ver)} → {html.escape(new_ver)}"
    else:
        value = f"{html.escape(old)} → {html.escape(new)}"
    return f"{html.escape(label)}: {value}"


def _tag(text: str) -> str:
    return "#" + re.sub(r"[^\w]", "", text.replace("-", "_"))


def hashtags(label: str, source: str) -> str:
    return f"{_tag(label.replace('-', ''))} {_tag(source)}"


def description_for(app: str, source: str, meta_path: Path = SITE_META) -> str:
    """Description from site/meta.json (as the site shows it), else a default line."""
    try:
        meta = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    merged = {}
    merged.update(meta.get(app) or {})
    merged.update(meta.get(f"{app}-{source}") or {})
    desc = str(merged.get("description") or "").strip()
    return desc or f"Пропатченная сборка {get_app_label(app)} с патчами {source}."


def build_post(app: str, source: str, slug: str, before: dict, after: dict,
               now: datetime, description: str) -> str:
    label = get_app_label(app)
    lines = [
        f"<b>{html.escape(label)}</b> · {html.escape(source)}",
        f"Обновление от {now.astimezone(KYIV).strftime('%d.%m.%y')}",
        "",
        _line(label, before.get("app"), after.get("app")),
        _line(f"{source} (патч)", before.get("patch"), after.get("patch")),
    ]
    if after.get("updater"):
        lines.append(_line("Updater", before.get("updater"), after.get("updater")))
    if after.get("tool"):
        lines.append(_line("Инструмент", before.get("tool"), after.get("tool")))
    lines += [
        "",
        f'<a href="{REPO_URL}">GitHub</a> | <a href="{SITE_URL}">Сайт</a> | '
        f'<a href="{SITE_URL}feed/{html.escape(slug)}.html">Скачать с сайта</a>',
        "",
        f"Описание: {html.escape(description)}",
        "",
        hashtags(label, source),
    ]
    return "\n".join(lines)


def split_caption(text: str, limit: int = CAPTION_LIMIT) -> tuple[str | None, str]:
    """(caption for the file, separate message text): long posts go as a message."""
    return (text, "") if len(text) <= limit else (None, text)
