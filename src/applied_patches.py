"""Names of the patches the patch CLI actually applied, read from its output.

The site marks a patch that is switched on but missing here as skipped
(«Пропущен»). The list travels build_meta.json -> build record -> a hidden
comment in the release notes (scripts/generate_release_notes.py), which
scripts/build_site.py reads back.
"""
from __future__ import annotations

import json
import re

# Morphe CLI: "INFO: Applied: Remove ads"; ReVanced CLI: 'INFO: "Remove ads" succeeded'.
_MORPHE = re.compile(r"^(?:.*?\b)?(?:INFO:\s*)?Applied:\s*(.+?)\s*$", re.M)
_REVANCED = re.compile(r'"([^"\n]+)"\s+succeeded\b')

COMMENT = "applied-patches"
_COMMENT_RE = re.compile(r"<!--\s*" + COMMENT + r":\s*(\[.*?\])\s*-->", re.S)


def parse(output: str | None) -> list[str] | None:
    """Applied patch names in CLI order, or None when the output names none
    (an unknown format must not turn every patch into "skipped")."""
    if not output:
        return None
    names: list[str] = []
    for regex in (_MORPHE, _REVANCED):
        for match in regex.finditer(output):
            name = match.group(1).strip()
            if name and name not in names:
                names.append(name)
    return names or None


def to_comment(names) -> str:
    """Hidden release-notes line; '' when the list is unknown."""
    if names is None:
        return ""
    return f"<!-- {COMMENT}: {json.dumps(sorted(set(names)), ensure_ascii=False)} -->"


def from_text(text: str | None) -> list[str] | None:
    match = _COMMENT_RE.search(text or "")
    if not match:
        return None
    try:
        names = json.loads(match.group(1))
    except ValueError:
        return None
    return [str(n) for n in names] if isinstance(names, list) else None


EXTRA_COMMENT = "extra-patches"
_EXTRA_RE = re.compile(r"<!--\s*" + EXTRA_COMMENT + r":\s*(\[.*?\])\s*-->", re.S)


def merge_extras(lists) -> list[dict]:
    """One {"source", "patches", "version"} per extra source over all arches."""
    out: dict[str, dict] = {}
    for details in lists:
        for d in details or []:
            if not isinstance(d, dict) or not d.get("source"):
                continue
            cur = out.setdefault(str(d["source"]), {"source": str(d["source"]), "patches": [], "version": ""})
            for name in d.get("patches") or []:
                if name not in cur["patches"]:
                    cur["patches"].append(str(name))
            cur["version"] = cur["version"] or str(d.get("version") or "")
    return list(out.values())


def extras_comment(extras: list[dict]) -> str:
    return f"<!-- {EXTRA_COMMENT}: {json.dumps(extras, ensure_ascii=False)} -->" if extras else ""


def extras_from_text(text: str | None) -> list[dict]:
    match = _EXTRA_RE.search(text or "")
    if not match:
        return []
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return []
    return [d for d in data if isinstance(d, dict) and d.get("source")] if isinstance(data, list) else []
