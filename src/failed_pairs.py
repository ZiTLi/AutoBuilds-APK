"""Memory of (app version, patch version) pairs that failed to patch.

The automatic build (RELEASE_POLICY=auto, see src/release_floor.py) does not
try a pair again once the patches failed on it: a fingerprint mismatch or
"0 patches applied" does not go away by itself. A new app version, a new
patch release or a newer build tool (morphe-cli / morphe-desktop / revanced-cli,
which carry the patcher) is a new attempt and is tried as usual. Download failures are not
remembered (the mirrors may have the file tomorrow), and a forced run
(RELEASE_POLICY=force) ignores the memory and tries everything again.

- ``failed-pairs.json`` (repository root): the memory, read by the builder.
  Keys are ``<app>|<source>|<channel>``; values are lists of
  ``{"app_version", "patch_version", "tool", "reason", "failed_at"}``;
  ``tool`` is ``name@version`` (an entry without it blocks the pair for any tool).
- ``failed_pairs/<app>__<source>.json``: what one build job adds; the publish
  job merges these into failed-pairs.json and commits it
  (scripts/merge_failed_pairs.py).
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.channel import channel_id

MEMORY_FILE = Path("failed-pairs.json")
NEW_DIR = Path("failed_pairs")
MAX_AGE_DAYS = 60

_memory: dict | None = None


def _key(app: str, source: str, channel: str) -> str:
    return f"{app.lower()}|{source.lower()}|{channel_id(channel)}"


def _normalize_keys(data: dict) -> dict:
    """Keys written with the old channel names ("auto", "dev") use the new ones."""
    result: dict = {}
    for key, items in data.items():
        parts = str(key).split("|")
        if len(parts) == 3:
            key = _key(*parts)
        result.setdefault(key, []).extend(items if isinstance(items, list) else [])
    return result


def _active() -> bool:
    return (os.environ.get("RELEASE_POLICY") or "").strip().lower() == "auto"


def is_active() -> bool:
    """Whether this build reads and writes the memory (automatic builds only)."""
    return _active()


def load(path: Path = MEMORY_FILE) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return _normalize_keys(data) if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        logging.warning(f"Ignoring unreadable {path}: {e}")
        return {}


def _same_tool(item: dict, tool: str) -> bool:
    known = str(item.get("tool") or "")
    return not known or not tool or known == tool


def _same_builds(item: dict, builds: str) -> bool:
    """Entries made with a build signature (the APK files the Telegram channel
    had for the version) only block the pair while the channel has the same
    files: a newly posted build is a new attempt. Entries without one block as before."""
    known = str(item.get("builds") or "")
    return not known or known == builds


def is_failed(app: str, source: str, channel: str, app_version: str, patch_version: str,
              tool: str = "", builds: str = "") -> bool:
    """True when this pair already failed to patch with this build tool
    (automatic builds only)."""
    global _memory
    if not _active():
        return False
    if _memory is None:
        _memory = load()
    else:
        _memory = _normalize_keys(_memory)
    for item in _memory.get(_key(app, source, channel), []):
        if (str(item.get("app_version")) == app_version
                and str(item.get("patch_version")) == patch_version
                and _same_tool(item, tool) and _same_builds(item, builds)):
            return True
    return False


def record(app: str, source: str, channel: str, app_version: str,
           patch_version: str, reason: str, out_dir: Path = NEW_DIR, tool: str = "",
           builds: str = "") -> None:
    """Remember a pair whose patching failed (automatic builds only)."""
    if not _active() or not app_version or not patch_version or patch_version == "unknown":
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{app}__{source}.json"
    data = load(path)
    items = data.setdefault(_key(app, source, channel), [])
    if any(i.get("app_version") == app_version and i.get("patch_version") == patch_version
           and str(i.get("tool") or "") == tool and str(i.get("builds") or "") == builds
           for i in items):
        return
    items.append({
        "app_version": app_version,
        "patch_version": patch_version,
        "tool": tool,
        "reason": reason[:300],
        **({"builds": builds} if builds else {}),
        "failed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    logging.info(f"Remembered failed pair {app} v{app_version} + patches v{patch_version}"
                 + (f" ({tool})" if tool else ""))


def merge(memory: dict, new: dict, now: datetime | None = None,
          max_age_days: int = MAX_AGE_DAYS) -> dict:
    """Add new failures to the memory and drop entries older than max_age_days."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max_age_days)
    result: dict = {}
    for source in (memory, new):
        for key, items in source.items():
            bucket = result.setdefault(key, [])
            for item in items or []:
                pair = (item.get("app_version"), item.get("patch_version"), item.get("tool") or "",
                        item.get("builds") or "")
                if any((i.get("app_version"), i.get("patch_version"), i.get("tool") or "",
                        i.get("builds") or "") == pair
                       for i in bucket):
                    continue
                try:
                    when = datetime.strptime(item.get("failed_at", ""), "%Y-%m-%dT%H:%M:%SZ")
                    when = when.replace(tzinfo=timezone.utc)
                except ValueError:
                    when = now
                if when >= cutoff:
                    bucket.append(item)
    return {k: v for k, v in sorted(result.items()) if v}
