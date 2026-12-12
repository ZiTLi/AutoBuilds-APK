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
MAX_BUILDS_PER_VERSION = 2  # e.g. a beta and a stable file of the same version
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


def _vkey(version: str) -> tuple:
    return tuple(int(p) for p in re.findall(r"\d+", version))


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


def _save(client, message, path: Path) -> None:
    """Download the message's file with the largest block size Telegram allows
    (fewer requests than download_media's default; noticeably faster)."""
    with open(path, "wb") as out:
        client.download_file(message.document, out, part_size_kb=512,
                             file_size=getattr(message.file, "size", None))


def _scan(client, config: dict) -> list[tuple[str, object]]:
    """[(version, message)] newest message first; every build (file) of a
    version is kept (up to MAX_BUILDS_PER_VERSION), because the same version
    may be posted as a beta and as a stable file and either may patch."""
    pattern = str(config.get("file_pattern") or "")
    limit = int(config.get("scan_limit") or DEFAULT_SCAN_LIMIT)
    found: list[tuple[str, object]] = []
    names: dict[str, set[str]] = {}
    for message in client.iter_messages(config["channel"], limit=limit):
        file = getattr(message, "file", None)
        name = getattr(file, "name", "") or ""
        version = version_from_name(name, pattern) if file else None
        if not version:
            continue
        if (getattr(file, "size", 0) or 0) > MAX_FILE_BYTES:
            logging.warning(f"Telegram: ignoring {file.name}: larger than {MAX_FILE_BYTES // 2**20} MB")
            continue
        seen = names.setdefault(version, set())
        if name in seen or len(seen) >= MAX_BUILDS_PER_VERSION:
            continue
        seen.add(name)
        found.append((version, message))
    return found


def find_messages(app_name: str, config: dict) -> list[tuple[str, object]]:
    """[(version, message)] newest first; a version may appear once per build."""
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


def prefetch(app_name: str, config: dict, max_versions: int = 3,
             min_version: str = "") -> list[str]:
    """Download every build of the newest ``max_versions`` versions into
    prefetch_dir()/<app>/.

    Runs in its own workflow step, the only one that gets the session, so the
    build step (which runs third-party patch tools) never sees it. Returns the
    versions saved, newest first (a version once per saved build). Versions
    older than ``min_version`` (the one already published) are skipped."""
    dest = prefetch_dir() / app_name
    saved: list[dict] = []
    try:
        with _connected() as client:
            if client is None:
                return []
            scanned = _scan(client, config)
            wanted: list[str] = []
            for version, _ in scanned:
                if version not in wanted:
                    wanted.append(version)
            if min_version:
                floor = _vkey(min_version)
                wanted = [v for v in wanted if _vkey(v) >= floor]
            wanted = wanted[:max_versions]
            for version, message in scanned:
                if version not in wanted:
                    continue
                dest.mkdir(parents=True, exist_ok=True)
                name = Path(message.file.name).name
                logging.info(f"Telegram: downloading {name} from @{config['channel']}")
                _save(client, message, dest / name)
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
        served = _served.get((app_name, version))
        items = [item for v, item in found if v == version]
        item = next((i for i in items if i["file"] == served), items[0] if items else None)
        return item.get("date") if item else None
    for found_version, message in find_messages(app_name, config):
        if found_version == version and Path(message.file.name).name == (
                _served.get((app_name, version)) or Path(message.file.name).name):
            date = getattr(message, "date", None)
            return date.isoformat() if date else None
    return None


# Builds of one version that failed to patch, and the build served last:
# (app, version) -> file names. The pipeline tries the next build of the same
# version before it gives up on the version (see reject_served()).
_rejected: dict[tuple[str, str], set[str]] = {}
_served: dict[tuple[str, str], str] = {}


def build_signature(app_name: str, version: str) -> str:
    """The channel files known for this version (saved by prefetch()), joined;
    "" when there are none. Part of the failed-pairs memory: a build posted
    later changes it, so the version is tried again."""
    found = _prefetched(app_name) or []
    return ",".join(sorted(item["file"] for v, item in found if v == version))


def has_builds(app_name: str, version: str) -> bool:
    """True when prefetch() saved a file of this version."""
    return bool(build_signature(app_name, version))


def reject_served(app_name: str, version: str, config: dict | None = None) -> bool:
    """The build served last for this version did not work. Returns True when
    another (not yet rejected) build of the version is available."""
    key = (app_name, version)
    if key in _served:
        _rejected.setdefault(key, set()).add(_served[key])
    rejected = _rejected.get(key, set())
    found = _prefetched(app_name)
    if found is not None:
        return any(v == version and item["file"] not in rejected for v, item in found)
    config = config or json.loads((CONFIG_DIR / f"{app_name}.json").read_text(encoding="utf-8"))
    return any(v == version and Path(m.file.name).name not in rejected
               for v, m in find_messages(app_name, config))


def download(version: str, app_name: str, config: dict) -> Path | None:
    """The newest not rejected file of ``version`` in the current folder: copied
    from the prefetch folder when prefetch() ran (CI), else downloaded live."""
    key = (app_name, version)
    rejected = _rejected.get(key, set())
    found = _prefetched(app_name)
    if found is not None:
        for found_version, item in found:
            if found_version == version and item["file"] not in rejected:
                path = Path(item["file"])
                shutil.copyfile(prefetch_dir() / app_name / item["file"], path)
                _served[key] = item["file"]
                return path
        return None
    try:
        with _connected() as client:
            if client is None:
                return None
            for found_version, message in _scan(client, config):
                name = Path(message.file.name).name
                if found_version != version or name in rejected:
                    continue
                path = Path(name)
                logging.info(f"Telegram: downloading {path.name} from @{config['channel']}")
                _save(client, message, path)
                if path.is_file():
                    _served[key] = name
                    return path
                return None
    except Exception as error:
        logging.warning(f"Telegram download failed for {app_name} v{version}: "
                        f"{type(error).__name__}: {error}")
    return None


# download_platform() asks a platform for a link; Telegram has none.
def get_download_link(version: str, app_name: str, config: dict) -> str | None:
    return None
