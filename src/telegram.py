"""APKs posted as files in a public Telegram channel.

Some apps publish builds (e.g. Plus Messenger betas) only in their Telegram
channel. This platform reads the channel with the owner's own account
(MTProto, Telethon) and downloads the file of the requested version.

Configuration: apps/telegram/<app>.json
  channel       channel username without "@", e.g. "plusmsgrupdates"
  file_pattern  regex for the file name with a named group "version"
  scan_limit    how many recent messages to look through (default 200)
  package, arch, version   as for the other platforms

Secrets (environment): TG_API_ID, TG_API_HASH, TG_SESSION (a Telethon
StringSession of the owner's account, made with scripts/telegram_login.py).
Without them the platform is skipped. The session gives full access to the
account: it is never printed, logged or written to disk here.
"""
from __future__ import annotations

import logging
import os
import re
from contextlib import contextmanager
from pathlib import Path

CONFIG_DIR = Path("apps") / "telegram"
DEFAULT_SCAN_LIMIT = 200
_SECRET_NAMES = ("TG_SESSION", "TG_API_ID", "TG_API_HASH")

# Take the secrets out of the environment as soon as the build imports this
# module (src.downloader does, before any tool runs): patch CLIs and bundles
# from third-party repositories run as child processes of the build and must
# not inherit the owner's Telegram session.
_SECRETS = {name: os.environ.pop(name, "").strip() for name in _SECRET_NAMES}


def _secret(name: str) -> str:
    return os.environ.get(name, "").strip() or _SECRETS.get(name, "")


def has_config(app_name: str) -> bool:
    """True when apps/telegram/<app>.json exists (only those apps use Telegram)."""
    return (CONFIG_DIR / f"{app_name}.json").is_file()


def version_from_name(file_name: str, pattern: str) -> str | None:
    if not file_name or not pattern:
        return None
    match = re.match(pattern, file_name)
    if not match:
        return None
    try:
        return match.group("version") or None
    except IndexError:
        return None


def _client():
    """A Telethon client for the owner's session, or None without the secrets."""
    session, api_id, api_hash = (_secret(name) for name in _SECRET_NAMES)
    if not (session and api_id and api_hash):
        return None
    try:
        from telethon.sessions import StringSession
        from telethon.sync import TelegramClient
    except ImportError:
        logging.warning("Telegram source skipped: telethon is not installed")
        return None
    try:
        return TelegramClient(StringSession(session), int(api_id), api_hash,
                              device_model="AutoBuilds CI")
    except Exception as error:
        # Never include the session in the message.
        logging.warning(f"Telegram source skipped: cannot create client ({type(error).__name__})")
        return None


@contextmanager
def _connected():
    client = _client()
    if client is None:
        logging.warning("Telegram source skipped: TG_SESSION / TG_API_ID / TG_API_HASH are not set")
        yield None
        return
    try:
        client.connect()
        if not client.is_user_authorized():
            logging.warning("Telegram source skipped: the session is not authorized "
                            "(revoked? make a new one with scripts/telegram_login.py)")
            yield None
        else:
            yield client
    finally:
        try:
            client.disconnect()
        except Exception:
            pass


def _scan(client, config: dict) -> list[tuple[str, object]]:
    pattern = str(config.get("file_pattern") or "")
    limit = int(config.get("scan_limit") or DEFAULT_SCAN_LIMIT)
    found: dict[str, object] = {}
    for message in client.iter_messages(config["channel"], limit=limit):
        file = getattr(message, "file", None)
        version = version_from_name(getattr(file, "name", "") or "", pattern) if file else None
        if version and version not in found:
            found[version] = message  # newest first: keep the first (newest) one
    return list(found.items())


def find_messages(app_name: str, config: dict) -> list[tuple[str, object]]:
    """[(version, message)] newest first, one (the newest) message per version."""
    try:
        with _connected() as client:
            if client is None:
                return []
            return _scan(client, config)
    except Exception as error:
        logging.warning(f"Telegram source failed for {app_name}: {type(error).__name__}: {error}")
        return []


def get_latest_version(app_name: str, config: dict) -> str | None:
    found = find_messages(app_name, config)
    return found[0][0] if found else None


def get_version_published_at(version: str, app_name: str, config: dict) -> str | None:
    for found_version, message in find_messages(app_name, config):
        if found_version == version:
            date = getattr(message, "date", None)
            return date.isoformat() if date else None
    return None


def download(version: str, app_name: str, config: dict) -> Path | None:
    """Download the newest file of ``version`` into the current folder."""
    try:
        with _connected() as client:
            if client is None:
                return None
            for found_version, message in _scan(client, config):
                if found_version != version:
                    continue
                path = Path(Path(message.file.name).name)
                logging.info(f"Telegram: downloading {path.name} from @{config['channel']}")
                client.download_media(message, file=str(path))
                return path if path.is_file() else None
    except Exception as error:
        logging.warning(f"Telegram download failed for {app_name} v{version}: "
                        f"{type(error).__name__}: {error}")
    return None


# download_platform() asks a platform for a link; Telegram has none.
def get_download_link(version: str, app_name: str, config: dict) -> str | None:
    return None
