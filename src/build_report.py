"""Per-app build report for the site: what is published, what is newest, and
why a release is behind the newest app, patch or tool versions.

``build-report.json`` (repository root) holds the current state of every app
the automatic build looked at, keyed ``<app>|<source>|<channel>``, and the
newest 300 app results in ``history`` (about two weeks of daily runs). Each run replaces the current entries
of the apps it built and keeps the others.

- A build job writes ``build_report/<app>__<source>.json`` (one entry); the
  publish job merges them (scripts/merge_build_report.py), turns an app whose
  release could not be published into ``failed``, adds the planner's reasons
  and commits.
- The automatic build and flagged manual builds write it (``RELEASE_POLICY``
  or ``BUILD_REPORT=1``).

Entry: app, source, channel, status ("published" | "skipped" | "failed"),
at, run_number, run_url, trigger, force, reasons (planner codes),
previous {app_version, patch_version, cli} (what was published before this
run), used {app_version, patch_version, cli}, newest {app_version, patch_version,
cli}, behind [{part ("app" | "patch" | "cli"), used, newest, code, detail,
failed_patches, error}].

``code`` is one of: patch-failed, download-failed, pair-remembered, floor,
other.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from src.channel import channel_id

REPORT_FILE = Path("build-report.json")
NEW_DIR = Path("build_report")
MAX_HISTORY_ENTRIES = 300

_newest: dict = {}
_used: dict = {}
_notes: list = []


def reset() -> None:
    _newest.clear()
    _used.clear()
    _notes.clear()


def _active() -> bool:
    # The autobuild (RELEASE_POLICY) and the manual build (BUILD_REPORT=1).
    return bool((os.environ.get("RELEASE_POLICY") or "").strip()
                or (os.environ.get("BUILD_REPORT") or "").strip() in {"1", "true"})


def _cli_text(tool: str) -> str:
    """'morphe-desktop@2.6.3' -> 'morphe-desktop 2.6.3' (morphe-cli is the same tool)."""
    from src.release_floor import canonical_tool

    return canonical_tool(tool).replace("@", " ") or ""


def _clean_version(version: str | None) -> str:
    v = str(version or "").strip()
    return v[1:] if v[:1] in ("v", "V") and v[1:2].isdigit() else v


def note_newest(app_version: str | None = None, patch_version: str | None = None,
                tool: str | None = None) -> None:
    """Remember the newest versions seen (the first call for each part wins)."""
    if app_version and "app_version" not in _newest:
        _newest["app_version"] = _clean_version(app_version)
    if patch_version and patch_version != "unknown" and "patch_version" not in _newest:
        _newest["patch_version"] = _clean_version(patch_version)
    if tool and "cli" not in _newest:
        _newest["cli"] = _cli_text(tool)


def note_used(app_version: str, patch_version: str, tool: str) -> None:
    _used.update({"app_version": _clean_version(app_version),
                  "patch_version": _clean_version(patch_version),
                  "cli": _cli_text(tool)})


def note(app_version: str, patch_version: str, code: str, *, detail: str = "",
         failed_patches: list[str] | None = None, error: str = "") -> None:
    """Why a pair was not used (a failure, a remembered failure, the floor...)."""
    _notes.append({
        "app_version": _clean_version(app_version),
        "patch_version": _clean_version(patch_version),
        "code": code,
        "detail": detail,
        "failed_patches": list(failed_patches or []),
        "error": error,
    })


def _why(match) -> dict:
    """The first note that explains a missing newer version, or 'other'."""
    for item in _notes:
        if match(item):
            return {k: item[k] for k in ("code", "detail", "failed_patches", "error")}
    return {"code": "other", "detail": "", "failed_patches": [], "error": ""}


def behind(used: dict, newest: dict) -> list:
    rows = []
    n_app, n_patch = newest.get("app_version"), newest.get("patch_version")
    u_app, u_patch = used.get("app_version"), used.get("patch_version")
    if n_app and u_app and n_app != u_app:
        why = _why(lambda i: i["app_version"] == n_app and i["patch_version"] == n_patch)
        if why["code"] == "other":
            why = _why(lambda i: i["app_version"] == n_app)
        rows.append({"part": "app", "used": u_app, "newest": n_app, **why})
    if n_patch and u_patch and n_patch != u_patch:
        why = _why(lambda i: i["patch_version"] == n_patch and i["app_version"] == u_app)
        if why["code"] == "other":
            why = _why(lambda i: i["patch_version"] == n_patch)
        rows.append({"part": "patch", "used": u_patch, "newest": n_patch, **why})
    n_cli, u_cli = newest.get("cli"), used.get("cli")
    if n_cli and u_cli and n_cli != u_cli:
        why = _why(lambda i: i["app_version"] == u_app and i["patch_version"] == u_patch)
        rows.append({"part": "cli", "used": u_cli, "newest": n_cli, **why})
    return rows


def _published_used() -> dict:
    """What the release has now (when this run did not publish)."""
    tool = (os.environ.get("PREVIOUS_TOOL_VERSION") or "").strip()
    used = {"app_version": (os.environ.get("PREVIOUS_BUILT_VERSION") or "").strip(),
            "patch_version": _clean_version(os.environ.get("PREVIOUS_PATCH_VERSION")),
            "cli": _cli_text(tool)}
    return {k: v for k, v in used.items() if v}


def finish(app: str, source: str, status: str, out_dir: Path | None = None) -> dict | None:
    """Write this job's entry; status is published, skipped or failed."""
    if not _active() or not app or not source:
        return None
    from src.build_failures import _run_fields  # same run details as the journal
    used = dict(_used) if status == "published" and _used else _published_used()
    newest = dict(_newest)
    entry = {
        "app": app,
        "source": source,
        "channel": channel_id(os.environ.get("CHANNEL") or "release"),
        "status": status,
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        **_run_fields(),
        "previous": _published_used(),
        "used": used,
        "newest": newest,
        "behind": behind(used, newest),
    }
    out_dir = out_dir or NEW_DIR
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{app}__{source}.json").write_text(
            json.dumps(entry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception as e:  # the report must never break a build
        logging.warning(f"Could not write the build report: {e}")
    return entry


def load(path: Path = REPORT_FILE) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        logging.warning(f"Ignoring unreadable {path}: {e}")
        return {}


def key_of(entry: dict) -> str:
    return f"{entry.get('app')}|{entry.get('source')}|{channel_id(entry.get('channel') or 'release')}"


def _new_key(key: str) -> str:
    """"<app>|<source>|<channel>" with the channel's new name."""
    parts = str(key).split("|")
    if len(parts) == 3:
        parts[2] = channel_id(parts[2])
    return "|".join(parts)


def merge(report: dict, new: list, reasons: dict | None = None,
          publish_failed: set | None = None, now: str | None = None) -> dict:
    """Replace current app entries and retain the newest build results."""
    # Entries written with the old channel names ("auto", "dev") get the new ones.
    apps = {}
    for old in ((report or {}).get("apps") or {}).values():
        if isinstance(old, dict):
            old = {**old, "channel": channel_id(old.get("channel") or "release")}
            apps[key_of(old)] = old
    history = []
    seen_history = set()
    stored_history = (report or {}).get("history") or []
    if not stored_history:
        stored_history = ((report or {}).get("apps") or {}).values()
    for old in stored_history:
        if not isinstance(old, dict) or not old.get("app") or not old.get("source"):
            continue
        old = {**old, "channel": channel_id(old.get("channel") or "release")}
        identity = (old.get("app"), old.get("source"), old["channel"],
                    old.get("run_url") or old.get("run_number"), old.get("at"))
        if identity not in seen_history:
            history.append(old)
            seen_history.add(identity)
    reasons = {_new_key(k): v for k, v in (reasons or {}).items()}
    publish_failed = {_new_key(k) for k in (publish_failed or set())}
    for entry in new:
        if not isinstance(entry, dict) or not entry.get("app") or not entry.get("source"):
            continue
        entry = dict(entry)
        entry["channel"] = channel_id(entry.get("channel") or "release")
        key = key_of(entry)
        if key in reasons:
            entry["reasons"] = list(reasons[key])
        if key in publish_failed and entry.get("status") == "published":
            entry["status"] = "failed"
            entry["behind"] = list(entry.get("behind") or []) + [{
                "part": "app", "used": "", "newest": (entry.get("used") or {}).get("app_version", ""),
                "code": "other", "detail": "the release could not be published",
                "failed_patches": [], "error": ""}]
        apps[key] = entry
        identity = (entry.get("app"), entry.get("source"), entry["channel"],
                    entry.get("run_url") or entry.get("run_number"), entry.get("at"))
        if identity in seen_history:
            for index, item in enumerate(history):
                if (item.get("app"), item.get("source"), item.get("channel"),
                    item.get("run_url") or item.get("run_number"), item.get("at")) == identity:
                    history[index] = entry
                    break
        else:
            history.append(entry)
            seen_history.add(identity)
    history.sort(key=lambda item: str(item.get("at") or ""), reverse=True)
    history = history[:MAX_HISTORY_ENTRIES]
    if apps == (report or {}).get("apps") and history == (report or {}).get("history", []):
        return report
    return {"updated_at": now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "apps": dict(sorted(apps.items())), "history": history}
