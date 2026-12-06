"""Journal of failed build attempts, for the site's "build errors" page.

Every attempt of the automatic build that did not produce an APK for a
reason worth showing (a patch that would not apply, no mirror had the app,
the release could not be published, ...) becomes one entry of
``build-failures.json`` (repository root), newest first, kept 60 days and at
most 200 entries. The site renders it in plain language.

- A build job writes its own entries to ``build_failures/<app>__<source>.json``
  (a JSON list); the publish job merges them (scripts/merge_build_failures.py),
  adds why the planner queued the app (``plan_reasons.json``) and commits.
- Only the automatic build writes the journal (``RELEASE_POLICY`` set); the
  manual workflow shows its failures in its own run.

Entry fields (all but app, source and at may be missing):
app, source, channel, app_version, patch_version,
kind ("patch" | "download" | "publish" | "other"), failed_patches (names),
error (short raw error line, at most 300 characters), at (ISO UTC),
run_number, run_url, trigger ("schedule" | "workflow_dispatch"),
force (bool), cli ("morphe-desktop 2.6.3"), remembered (bool: the pair is
stored in failed-pairs.json), reasons (why the planner queued the app).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.channel import channel_id

JOURNAL_FILE = Path("build-failures.json")
NEW_DIR = Path("build_failures")
MAX_AGE_DAYS = 60
MAX_ENTRIES = 200
KINDS = {"patch", "download", "publish", "other"}

_cli = ""

_PATCH_FAILED_RE = re.compile(r'Patch "([^"]+)" failed:\s*(.+)')
_FAILED_NAME_RE = re.compile(r"^(?:\S+:\s*)?Failed:\s*(.+?)\s*$")
_OBJECT_ID_RE = re.compile(r"@[0-9a-f]{6,}\b")
_QUALIFIED_RE = re.compile(r"\b(?:[a-z_][\w]*\.)+([A-Z]\w*)")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _active() -> bool:
    return bool((os.environ.get("RELEASE_POLICY") or "").strip())


def set_cli(tool_file: str) -> None:
    """Remember the build tool of this job ('morphe-desktop-2.6.3-all.jar')."""
    global _cli
    from src.release_floor import tool_file_version
    version = tool_file_version(tool_file)
    _cli = version.replace("@", " ") if version else Path(tool_file or "").name


def _clean_error(text: str) -> str:
    text = _OBJECT_ID_RE.sub("", text or "")
    text = _QUALIFIED_RE.sub(r"\1", text)
    return " ".join(text.split())[:300]


def parse_patch_output(output: str | None) -> tuple[list[str], str]:
    """(failed patch names, short error) from the patch tool's output."""
    names: list[str] = []
    error = ""
    for raw in (output or "").splitlines():
        line = raw.strip()
        match = _PATCH_FAILED_RE.search(line)
        if match:
            if match.group(1) not in names:
                names.append(match.group(1))
            if not error:
                error = _clean_error(match.group(2))
            continue
        match = _FAILED_NAME_RE.match(line)
        if match and match.group(1) not in names:
            names.append(match.group(1))
    if not error:
        for raw in (output or "").splitlines():
            low = raw.lower()
            if "exception" in low or "failed" in low or "error" in low:
                error = _clean_error(raw.strip())
                break
    return names, error


def _run_fields() -> dict:
    fields: dict = {}
    number = (os.environ.get("GITHUB_RUN_NUMBER") or "").strip()
    if number.isdigit():
        fields["run_number"] = int(number)
    run_id = (os.environ.get("GITHUB_RUN_ID") or "").strip()
    repo = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if run_id and repo:
        server = (os.environ.get("GITHUB_SERVER_URL") or "https://github.com").rstrip("/")
        fields["run_url"] = f"{server}/{repo}/actions/runs/{run_id}"
    event = (os.environ.get("GITHUB_EVENT_NAME") or "").strip()
    if event:
        fields["trigger"] = event
    fields["force"] = (os.environ.get("RELEASE_POLICY") or "").strip().lower() == "force"
    return fields


def record(app: str, source: str, kind: str, *, channel: str = "",
           app_version: str = "", patch_version: str = "",
           failed_patches: list[str] | None = None, error: str = "",
           remembered: bool = False, cli: str | None = None,
           out_dir: Path | None = None, force_write: bool = False) -> None:
    """Add one failed attempt of this job to its journal file."""
    if not (_active() or force_write) or not app or not source:
        return
    entry = {
        "app": app,
        "source": source,
        "channel": channel_id(channel or os.environ.get("CHANNEL") or "release"),
        "app_version": app_version or None,
        "patch_version": patch_version if patch_version and patch_version != "unknown" else None,
        "kind": kind if kind in KINDS else "other",
        "failed_patches": list(failed_patches or []),
        "error": _clean_error(error),
        "at": _now(),
        "cli": cli if cli is not None else (_cli or None),
        "remembered": bool(remembered),
        **_run_fields(),
    }
    out_dir = out_dir or NEW_DIR
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{app}__{source}.json"
        items = load(path)
        items.append(entry)
        path.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception as e:  # the journal must never break a build
        logging.warning(f"Could not write the build failure journal: {e}")


def has_entries(app: str, source: str, out_dir: Path | None = None) -> bool:
    return bool(load((out_dir or NEW_DIR) / f"{app}__{source}.json"))


def discard(app: str, source: str, out_dir: Path | None = None) -> None:
    """Forget this job's entries (it built an APK after all)."""
    ((out_dir or NEW_DIR) / f"{app}__{source}.json").unlink(missing_ok=True)


def load(path: Path = JOURNAL_FILE) -> list:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except FileNotFoundError:
        return []
    except Exception as e:
        logging.warning(f"Ignoring unreadable {path}: {e}")
        return []


def _identity(item: dict) -> tuple:
    return (item.get("app"), item.get("source"), item.get("channel"),
            item.get("app_version"), item.get("patch_version"), item.get("kind"),
            item.get("run_url") or item.get("at"))


def _new_key(key: str) -> str:
    """"<app>|<source>|<channel>" with the channel's new name."""
    parts = str(key).split("|")
    if len(parts) == 3:
        parts[2] = channel_id(parts[2])
    return "|".join(parts)


def merge(journal: list, new: list, reasons: dict | None = None,
          now: datetime | None = None, max_age_days: int = MAX_AGE_DAYS,
          max_entries: int = MAX_ENTRIES) -> list:
    """New entries (with the planner's reasons) on top; old and extra ones dropped."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max_age_days)
    reasons = {_new_key(k): v for k, v in (reasons or {}).items()}
    seen: set = set()
    result: list = []
    tagged = [(item, True) for item in new] + [(item, False) for item in journal]
    for item, is_new in tagged:
        if not isinstance(item, dict) or not item.get("app") or not item.get("at"):
            continue
        item = dict(item)
        item["channel"] = channel_id(item.get("channel") or "release")
        key = f"{item['app']}|{item.get('source', '')}|{item['channel']}"
        if is_new and "reasons" not in item and key in reasons:
            item["reasons"] = list(reasons[key])
        ident = _identity(item)
        if ident in seen:
            continue
        try:
            when = datetime.strptime(item["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        if when < cutoff:
            continue
        seen.add(ident)
        result.append(item)
    result.sort(key=lambda i: i["at"], reverse=True)
    return result[:max_entries]


def _cli_main(argv: list[str]) -> int:
    """`python -m src.build_failures publish ...`: note a failed publication."""
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=sorted(KINDS))
    parser.add_argument("--app", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--channel", default="release")
    parser.add_argument("--error", default="")
    parser.add_argument("--out-dir", default=str(NEW_DIR))
    args = parser.parse_args(argv)
    record(args.app, args.source, args.kind, channel=args.channel, error=args.error,
           cli="", out_dir=Path(args.out_dir), force_write=True)
    return 0


if __name__ == "__main__":
    sys.exit(_cli_main(sys.argv[1:]))
