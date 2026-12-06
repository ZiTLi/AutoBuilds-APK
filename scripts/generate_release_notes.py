#!/usr/bin/env python3
"""Generate app-specific release notes from configured patch changelog sources."""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import utils
from src.channel import channel_label

KYIV = ZoneInfo("Europe/Kyiv")
UNAVAILABLE = "Изменения этой версии не опубликованы источником."


def kyiv(value, naive_timezone=KYIV):
    if not value:
        return "Не указана"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=naive_timezone)
        return dt.astimezone(KYIV).strftime("%d.%m.%Y %H:%M:%S")
    except (TypeError, ValueError):
        return str(value)


def gh_json(endpoint):
    env = os.environ.copy()
    env["GH_TOKEN"] = env.get("GH_TOKEN") or env.get("GITHUB_TOKEN", "")
    p = subprocess.run(["gh", "api", endpoint], text=True, capture_output=True, env=env)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip())
    return json.loads(p.stdout)


TOOL_REPO = re.compile(r"(^|-)(cli|desktop|manager)$", re.IGNORECASE)


def _provider(item):
    return str(item.get("provider") or "github").lower().strip()


def _repo_id(item):
    """owner/repo for GitHub and Codeberg, group/project for GitLab."""
    if _provider(item) == "gitlab":
        return str(item.get("project") or "").strip()
    if item.get("user") and item.get("repo"):
        return f"{item['user']}/{item['repo']}"
    return ""


def changelog_items(config):
    """Repositories whose release notes describe the patches of a source.

    "role": "patch_changelog" picks them explicitly. Without it, every
    repository of the source (GitHub, Codeberg or GitLab) that is not a tool
    (role "tool", or a *-cli, *-desktop, *-manager repo such as
    MorpheApp/morphe-cli) is used, so every source gets a changelog by default.
    """
    items = [i for i in config if isinstance(i, dict)
             and _provider(i) in ("github", "codeberg", "gitlab") and _repo_id(i)]
    explicit = [i for i in items if i.get("role") == "patch_changelog"]
    if explicit:
        return explicit
    return [i for i in items if i.get("role") != "tool"
            and not TOOL_REPO.search(_repo_id(i).rsplit("/", 1)[-1])]


def _newest(releases):
    return next((x for x in releases or [] if isinstance(x, dict) and not x.get("draft")), None)


def fetch_release(item):
    """Release for a source entry, as {tag, url, published_at, body}, or None.

    tag "latest" = latest stable release; "", "dev", "prerelease" = newest
    release including pre-releases (as in src/utils.py); anything else = that tag.
    """
    provider, rid = _provider(item), _repo_id(item)
    tag = str(item.get("tag") or "").strip()
    newest = tag in ("", "dev", "prerelease")
    if provider == "github":
        if tag == "latest":
            r = gh_json(f"repos/{rid}/releases/latest")
        elif newest:
            r = _newest(gh_json(f"repos/{rid}/releases?per_page=10"))
        else:
            r = gh_json(f"repos/{rid}/releases/tags/{tag}")
        return r and {"tag": r.get("tag_name"), "url": r.get("html_url"),
                      "published_at": r.get("published_at"), "body": r.get("body")}
    if provider == "codeberg":
        base = f"https://codeberg.org/api/v1/repos/{rid}/releases"
        if tag == "latest":
            r = utils.fetch_json(f"{base}/latest")
        elif newest:
            r = _newest(utils.fetch_json(f"{base}?limit=10"))
        else:
            r = utils.fetch_json(f"{base}/tags/{quote(tag, safe='')}")
        return r and {"tag": r.get("tag_name"), "url": r.get("html_url"),
                      "published_at": r.get("published_at"), "body": r.get("body")}
    if provider == "gitlab":
        base = f"https://gitlab.com/api/v4/projects/{quote(rid, safe='')}/releases"
        if tag == "latest":
            r = utils.fetch_json(f"{base}/permalink/latest")
        elif newest:
            r = _newest(utils.fetch_json(f"{base}?per_page=10"))
        else:
            r = utils.fetch_json(f"{base}/{quote(tag, safe='')}")
        return r and {"tag": r.get("tag_name"), "url": (r.get("_links") or {}).get("self"),
                      "published_at": r.get("released_at"), "body": r.get("description")}
    return None


def source_changelogs(source):
    path = utils.find_config_file(Path("sources"), source)
    if path is None:
        return []
    config = json.loads(path.read_text(encoding="utf-8"))
    found = []
    for item in changelog_items(config):
        rid = _repo_id(item)
        try:
            release = fetch_release(item)
            if not release:
                continue
            found.append({
                "repository": rid,
                "tag": release.get("tag") or "не указан",
                "url": release.get("url") or "",
                "published_at": release.get("published_at") or "",
                "body": (release.get("body") or "").strip(),
            })
        except Exception as exc:
            found.append({"repository": rid, "error": str(exc), "body": ""})
    return found


APP_ALIASES = {
    "youtube": ("youtube", "yt"),
    "youtube-music": ("youtube music", "yt music", "ytmusic"),
    "google-photos": ("google photos", "google photo", "photos"),
    "wps-office": ("wps office", "wps"),
    "tiktok": ("tiktok", "tik tok"),
    "reddit": ("reddit",),
}
COMMON_SECTION_NAMES = {
    "both apps", "all apps", "shared", "shared changes", "common",
    "common changes", "all applications", "общие изменения", "для всех приложений",
}
NO_APP_SECTION = "Для этого приложения отдельный раздел в Release не найден."


def _normal_heading(value):
    value = re.sub(r"[*_`~]", "", value).strip().lower()
    return re.sub(r"[^a-zа-яё0-9]+", " ", value).strip()


def _heading_kind(title, app):
    normalized = _normal_heading(title)
    aliases = APP_ALIASES.get(app, (app.replace("-", " "),))
    if normalized in {_normal_heading(x) for x in aliases}:
        return "app"
    if normalized in {_normal_heading(x) for x in COMMON_SECTION_NAMES}:
        return "common"
    return ""


def _entry_belongs_to_app(prefix, app):
    """Recognize app labels at the start of a changelog bullet, not in prose."""
    known = {}
    for app_name, aliases in APP_ALIASES.items():
        for alias in aliases:
            known[_normal_heading(alias)] = app_name

    # Keep the dash until after extracting the app name: it separates the
    # app label from a patch title (e.g. 'Reddit - Copy text').
    parts = re.split(r"\s+(?:/|&|and)\s+", prefix.strip().rstrip(":"))
    mentioned = set()
    for part in parts:
        app_label = re.split(r"\s+-\s+", part, maxsplit=1)[0].strip()
        normalized_label = _normal_heading(app_label)
        if normalized_label in known:
            mentioned.add(known[normalized_label])
    if not mentioned:
        return None  # Generic/common entry: retain it for every app.
    return app in mentioned

def _filter_app_entries(lines, app):
    output = []
    keep_continuation = True
    changed = False
    for line in lines:
        bullet = re.match(r"^\s*(?:[-*+] |\d+[.)] )\*\*([^*]+)\*\*\s*:?", line)
        if not bullet:
            # Also support plain-text app prefixes in bullets.
            bullet = re.match(r"^\s*(?:[-*+] |\d+[.)] )(Reddit|YouTube(?: Music)?|Google Photos|WPS Office|TikTok)\s*:", line, re.I)
        if bullet:
            decision = _entry_belongs_to_app(bullet.group(1), app)
            keep_continuation = decision is not False
            if decision is False:
                changed = True
                continue
        elif not line.strip() or re.match(r"^\s*#{1,6}\s", line):
            keep_continuation = True
        if keep_continuation:
            output.append(line)
        else:
            changed = True
    return output, changed


def clean_source_body(body, app):
    """Keep the selected app's sections and filter app-labelled changelog entries."""
    if not body:
        return ""
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    if not body.strip():
        return ""
    lines = body.splitlines()
    headings = []
    for index, line in enumerate(lines):
        match = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if match:
            headings.append((index, len(match.group(1)), match.group(2).strip()))

    known_app_headings = {
        _normal_heading(alias)
        for aliases in APP_ALIASES.values()
        for alias in aliases
    }
    has_app_split = any(_normal_heading(title) in known_app_headings
                        for _, _, title in headings)
    if has_app_split:
        selected_sections = [
            (i, level) for i, level, title in headings
            if _heading_kind(title, app) in {"app", "common"}
        ]
        app_sections = [(i, level) for i, level, title in headings
                        if _heading_kind(title, app) == "app"]
        if not app_sections:
            return NO_APP_SECTION
        selected = []
        for start, level in selected_sections:
            stop = len(lines)
            for next_index, next_level, _ in headings:
                if next_index > start and next_level <= level:
                    stop = next_index
                    break
            selected.append((start, stop))
        selected.sort()
        chosen = []
        last_end = -1
        for start, stop in selected:
            if start < last_end:
                continue
            chosen.extend(lines[start:stop])
            last_end = stop
        lines = chosen

    filtered, changed = _filter_app_entries(lines, app)
    result = "\n".join(filtered).strip()
    result = re.sub(r"\n{3,}", "\n\n", result)
    if not result:
        return NO_APP_SECTION if has_app_split or changed else ""
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--title", required=True)
    # release or prerelease; defaults to $CHANNEL. Old titles ending in
    # " DEV" still mean Pre-release when neither is given.
    ap.add_argument("--channel", default=os.environ.get("CHANNEL", ""))
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--published-at", default="")
    a = ap.parse_args()

    records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(a.records.glob("*.json"))]
    records = [r for r in records if r.get("app_name") == a.app and r.get("source") == a.source]
    if not records:
        raise RuntimeError(f"No build records for {a.app}/{a.source}")

    labels = {"youtube": "YouTube", "youtube-music": "YouTube Music",
              "google-photos": "Google Photos", "wps-office": "WPS Office",
              "tiktok": "TikTok", "reddit": "Reddit"}
    app_label = labels.get(a.app, a.app.replace("-", " ").title())
    patch_sources = source_changelogs(a.source)
    build_times = sorted({r.get("built_at", "") for r in records if r.get("built_at")})
    arches = sorted({r.get("arch", "не указана") for r in records})
    app_release_date = next((
        r.get("dates", {}).get("apk", {}).get("published_at")
        for r in records
        if isinstance(r.get("dates"), dict)
        and isinstance(r.get("dates", {}).get("apk"), dict)
        and r.get("dates", {}).get("apk", {}).get("published_at")
    ), "")
    published_at = a.published_at or os.environ.get("RELEASE_PUBLISHED_AT", "")

    patch_sections = []
    patch_release_date = ""
    for item in patch_sources:
        if item.get("published_at") and not patch_release_date:
            patch_release_date = item["published_at"]
        body = clean_source_body(item.get("body", ""), a.app)
        if body:
            patch_sections.append(f"**{item['repository']} · {item.get('tag', 'релиз')}**\n\n{body}")
        elif item.get("error"):
            patch_sections.append(f"**{item['repository']}**\n\nНе удалось получить changelog источника.")
        else:
            patch_sections.append(f"**{item['repository']}**\n\n{UNAVAILABLE}")
    patch_change = "\n\n".join(patch_sections) if patch_sections else "Релиз патчей не найден."

    patch_version_match = re.search(r"\bv(.+?)(?:\s+DEV)?$", a.title)
    patch_version = patch_version_match.group(1).strip() if patch_version_match else "Не указана"
    compiled = ", ".join(kyiv(x) for x in build_times) if build_times else "Не указана"
    if app_release_date:
        app_release_is_date_only = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(app_release_date)))
        app_release_display = str(app_release_date) if app_release_is_date_only else kyiv(app_release_date) + " (Киев)"
    else:
        app_release_display = "Не указана"
    build_lines = [
        "## Сборка",
        f"- Приложение: {app_label}",
        f"- Версия приложения: {records[0].get('resolved_version') or 'Не указана'}",
        f"- Релиз приложения: {app_release_display}",
        f"- Версия патчей: {patch_version}",
        f"- Источник: {a.source}",
        f"- Канал: {channel_label(a.channel or ('prerelease' if a.title.endswith(' DEV') else 'release'))}",
        f"- Архитектуры: {', '.join(arches)}",
        f"- Компиляция: {compiled} (Киев)",
        f"- Публикация релиза сборки: {kyiv(published_at)} (Киев)" if published_at else "- Публикация релиза сборки: Не указана",
        f"- Релиз патчей: {kyiv(patch_release_date)} (Киев)" if patch_release_date else "- Релиз патчей: Не указана",
    ]
    from src import applied_patches
    applied = [r["applied_patches"] for r in records if isinstance(r.get("applied_patches"), list)]
    comment = applied_patches.to_comment([n for names in applied for n in names] if applied else None)
    if comment:
        build_lines.append(comment)
    # Our own patches applied on top (src/extra_patches.py), e.g. the updater.
    extras = applied_patches.merge_extras(r.get("extra_patch_details") for r in records)
    if extras:
        shown = ", ".join(
            f"{', '.join(e['patches']) or e['source']}" + (f" {e['version']}" if e["version"] else "")
            for e in extras)
        build_lines.insert(build_lines.index(f"- Источник: {a.source}") + 1, f"- Дополнительные патчи: {shown}")
        build_lines.append(applied_patches.extras_comment(extras))
    note = "\n".join(build_lines) + f"\n\n## Изменения патчей\n{patch_change}"
    print(note.rstrip() + "\n", end="")


if __name__ == "__main__":
    main()
