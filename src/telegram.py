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
In CI only scripts/fetch_telegram_apks.py gets them, in its own job; the
build reads the files it saved in telegram-prefetch/<app>/. Without the
secrets and without saved files the platform is skipped. The session gives full access to the
account: it is never printed, logged or written to disk here.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
from contextlib import contextmanager
from pathlib import Path

CONFIG_DIR = Path("apps") / "telegram"
DEFAULT_SCAN_LIMIT = 200
MAX_FILE_BYTES = 500 * 1024 * 1024  # larger channel files are ignored
_SECRET_NAMES = ("TG_SESSION", "TG_API_ID", "TG_API_HASH")
# Only the session is taken out of os.environ: TG_API_ID / TG_API_HASH are also
# needed by scripts that merely import this package (notify_telegram.py reads
# them after "import src"), and they are useless without a session.
_POPPED_NAMES = ("TG_SESSION",)

# The session is meant for the "fetch-telegram" workflow job only
# (scripts/fetch_telegram_apks.py, prefetch() below); the build jobs get no
# Telegram secrets and read the saved files (an artifact). Taking them out of os.environ is
# only an extra guard against passing them to child processes by accident: it
# does NOT hide them from /proc/<pid>/environ, so never give TG_SESSION to a
# job that runs third-party tools.
_SECRETS = {name: (os.environ.pop(name, "") if name in _POPPED_NAMES
                   else os.environ.get(name, "")).strip() for name in _SECRET_NAMES}


def _secret(name: str) -> str:
    return os.environ.get(name, "").strip() or _SECRETS.get(name, "")


def has_config(app_name: str) -> bool:
    """True when apps/telegram/<app>.json exists (only those apps use Telegram)."""
    return (CONFIG_DIR / f"{app_name}.json").is_file()


def version_from_name(file_name: str, pattern: str) -> str | None:
    if not file_name or not pattern:
        return None
    match = re.fullmatch(pattern, file_name)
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
        if version and (getattr(file, "size", 0) or 0) > MAX_FILE_BYTES:
            logging.warning(f"Telegram: ignoring {file.name}: larger than {MAX_FILE_BYTES // 2**20} MB")
            continue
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


def prefetch_dir() -> Path:
    return Path(os.environ.get("TELEGRAM_PREFETCH_DIR") or "telegram-prefetch")


def _index_path(app_name: str) -> Path:
    return prefetch_dir() / app_name / "index.json"


def _prefetched(app_name: str) -> list[tuple[str, dict]] | None:
    """[(version, {"file", "date"})] newest first, saved by prefetch(); None if absent."""
    try:
        data = json.loads(_index_path(app_name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return [(str(item["version"]), item) for item in data if item.get("version") and item.get("file")]


def prefetch(app_name: str, config: dict, max_versions: int = 3) -> list[str]:
    """Download the newest ``max_versions`` versions into prefetch_dir()/<app>/.

    Runs in its own workflow step, the only one that gets the session, so the
    build step (which runs third-party patch tools) never sees it. Returns the
    versions saved, newest first."""
    dest = prefetch_dir() / app_name
    saved: list[dict] = []
    try:
        with _connected() as client:
            if client is None:
                return []
            for version, message in _scan(client, config)[:max_versions]:
                dest.mkdir(parents=True, exist_ok=True)
                name = Path(message.file.name).name
                logging.info(f"Telegram: downloading {name} from @{config['channel']}")
                client.download_media(message, file=str(dest / name))
                if (dest / name).is_file():
                    date = getattr(message, "date", None)
                    saved.append({"version": version, "file": name,
                                  "date": date.isoformat() if date else None})
    except Exception as error:
        logging.warning(f"Telegram prefetch failed for {app_name}: {type(error).__name__}: {error}")
    if saved:
        _index_path(app_name).write_text(json.dumps(saved, indent=2), encoding="utf-8")
    return [item["version"] for item in saved]


def get_latest_version(app_name: str, config: dict) -> str | None:
    found = _prefetched(app_name)
    if found is None:
        found = find_messages(app_name, config)
    return found[0][0] if found else None


def get_version_published_at(version: str, app_name: str, config: dict) -> str | None:
    found = _prefetched(app_name)
    if found is not None:
        return next((item.get("date") for v, item in found if v == version), None)
    for found_version, message in find_messages(app_name, config):
        if found_version == version:
            date = getattr(message, "date", None)
            return date.isoformat() if date else None
    return None


def download(version: str, app_name: str, config: dict) -> Path | None:
    """The file of ``version`` in the current folder: copied from the prefetch
    folder when prefetch() ran (CI), else downloaded live (local runs)."""
    found = _prefetched(app_name)
    if found is not None:
        for found_version, item in found:
            if found_version == version:
                path = Path(item["file"])
                shutil.copyfile(prefetch_dir() / app_name / item["file"], path)
                return path
        return None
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
