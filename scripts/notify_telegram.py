#!/usr/bin/env python3
"""Post a freshly published build to the Telegram channel, with its APK(s).

Run after the release of one app/source is published and BEFORE the site feed
(docs/feed/<slug>.json) is refreshed: the feed still holds the previous
versions, the build records hold the new ones.

  python scripts/notify_telegram.py --app plus-messenger --source plusmessenger \
      --records-dir ./build_records --apks-dir ./release-apks [--dry-run]

Settings: telegram-notify.json ({"enabled": true, "chat": "@AutoBuildsAPK"}).
Secrets (environment): TG_BOT_TOKEN, TG_API_ID, TG_API_HASH. The bot sends
through MTProto (Telethon) because the Bot HTTP API stops at 50 MB files.

Never fails the workflow: every problem is a ::warning:: and exit code 0,
because the release itself is already published.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.channel import build_patch_version, slug_for  # noqa: E402
from src.extra_patches import updater_version  # noqa: E402
from src.telegram_notify import (  # noqa: E402
    KYIV, build_post, description_for, has_changes, load_config, split_caption,
)


def warn(message: str) -> None:
    print(f"::warning::Telegram: {message}")


def _records(records_dir: Path, app: str, source: str) -> list[dict]:
    out = []
    for path in sorted(records_dir.glob(f"{app}__{source}__*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if record.get("apk"):
            out.append(record)
    return out


def _before(feed_dir: Path, slug: str) -> dict:
    try:
        feed = json.loads((feed_dir / f"{slug}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        feed = {}
    return {"app": str(feed.get("app_version") or ""), "patch": str(feed.get("patch_version") or ""),
            "updater": str(feed.get("updater_version") or ""), "tool": str(feed.get("tool_version") or "")}


def _after(records: list[dict], app: str, source: str) -> dict:
    first = records[0]
    return {
        "app": str(first.get("resolved_version") or ""),
        "patch": build_patch_version(first["apk"], app, source),
        "updater": next((u for r in records if (u := updater_version(r.get("extra_patch_details")))), ""),
        "tool": next((str(r["tool"]) for r in records if r.get("tool")), ""),
    }


MAX_FLOOD_WAIT = 60  # seconds; a longer Telegram rate limit skips the post


def _with_flood_retry(call, flood_error, sleep):
    """Run one Telegram call; after a short FloodWait, retry that call only."""
    try:
        return call()
    except flood_error as error:
        if error.seconds > MAX_FLOOD_WAIT:
            raise
        sleep(error.seconds + 1)
        return call()


def _deliver(client, chat: str, text: str, files: list[Path], *, flood_error, sleep=time.sleep) -> None:
    """Caption on the file(s); a long post as a text message with the file(s) replying to it.
    Each call is retried on its own, so a retry never sends a part twice."""
    caption, separate = split_caption(text)
    file_arg = [str(f) for f in files] if len(files) > 1 else str(files[0])
    reply_to = None
    if caption is None:
        reply_to = _with_flood_retry(
            lambda: client.send_message(chat, separate, parse_mode="html", link_preview=False),
            flood_error, sleep).id
    _with_flood_retry(
        lambda: client.send_file(chat, file_arg, caption=caption, parse_mode="html",
                                 force_document=True, reply_to=reply_to),
        flood_error, sleep)


def _inside(directory: Path, name: str) -> Path:
    """directory/name, refusing a name that leaves the directory (the records
    come from a build job that runs third-party tools)."""
    path = (directory / name).resolve()
    if path.parent != directory.resolve():
        raise ValueError(f"APK name outside the APK folder: {name!r}")
    return path


def _send(chat: str, text: str, files: list[Path]) -> None:
    """Log in as the bot (MTProto: files up to 2 GB) and deliver the post."""
    from telethon.errors import FloodWaitError
    from telethon.sessions import StringSession
    from telethon.sync import TelegramClient

    client = TelegramClient(StringSession(), int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"],
                            flood_sleep_threshold=MAX_FLOOD_WAIT)
    client.start(bot_token=os.environ["TG_BOT_TOKEN"])
    try:
        _deliver(client, chat, text, files, flood_error=FloodWaitError)
    finally:
        client.disconnect()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--app", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--records-dir", required=True, type=Path)
    parser.add_argument("--apks-dir", required=True, type=Path)
    parser.add_argument("--feed-dir", type=Path, default=ROOT / "docs" / "feed")
    parser.add_argument("--config", type=Path, default=ROOT / "telegram-notify.json")
    parser.add_argument("--dry-run", action="store_true", help="print the post, send nothing")
    args = parser.parse_args(argv)
    app, source = args.app, args.source

    try:
        config = load_config(args.config)
        if config is None:
            print(f"Telegram posts are disabled ({args.config.name}); {app}/{source} not posted.")
            return 0
        records = _records(args.records_dir, app, source)
        if not records:
            warn(f"no build records for {app}/{source}; nothing posted")
            return 0
        slug = slug_for(app, source)
        before, after = _before(args.feed_dir, slug), _after(records, app, source)
        if not has_changes(before, after):
            print(f"Telegram: nothing changed for {app}/{source} since the last post; not posted.")
            return 0
        files = [_inside(args.apks_dir, r["apk"]) for r in records]
        missing = [f.name for f in files if not f.is_file()]
        if missing:
            warn(f"APK not found for {app}/{source}: {', '.join(missing)}; nothing posted")
            return 0
        text = build_post(app, source, slug, before, after, datetime.now(KYIV),
                          description_for(app, source))
        if args.dry_run:
            print(f"--- Telegram post to {config['chat']} ---\n{text}\n--- files: "
                  + ", ".join(f.name for f in files))
            return 0
        if not all(os.environ.get(k, "").strip() for k in ("TG_BOT_TOKEN", "TG_API_ID", "TG_API_HASH")):
            warn(f"TG_BOT_TOKEN / TG_API_ID / TG_API_HASH are not set; {app}/{source} not posted")
            return 0
        _send(config["chat"], text, files)
        print(f"Telegram: posted {app}/{source} to {config['chat']}.")
    except Exception as error:  # the release is published; never fail the run
        warn(f"posting {app}/{source} failed: {type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
