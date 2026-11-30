#!/usr/bin/env python3
"""Generate evidence-based release notes for a dedicated APK release."""
import argparse
import html
import json
import os
import re
import subprocess
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")
UNAVAILABLE = "Информация об изменениях недоступна: источник не предоставляет version-specific changelog."


def kyiv(value, naive_timezone=KYIV):
    """Format timestamps. Naive build-record timestamps are already Kyiv local time."""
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


def source_changelogs(source):
    path = Path("sources") / f"{source}.json"
    if not path.is_file():
        return []
    config = json.loads(path.read_text(encoding="utf-8"))
    found = []
    for item in config:
        user, repo = item.get("user"), item.get("repo")
        if not user or not repo:
            continue
        tag = str(item.get("tag") or "").strip()
        try:
            if tag == "latest":
                release = gh_json(f"repos/{user}/{repo}/releases/latest")
            elif tag:
                release = gh_json(f"repos/{user}/{repo}/releases/tags/{tag}")
            else:
                releases = gh_json(f"repos/{user}/{repo}/releases?per_page=10")
                release = next((x for x in releases if not x.get("draft")), None)
                if release is None:
                    continue
            found.append({
                "repository": f"{user}/{repo}",
                "tag": release.get("tag_name") or "не указан",
                "url": release.get("html_url") or "",
                "published_at": release.get("published_at") or release.get("created_at") or "",
                "body": (release.get("body") or "").strip(),
            })
        except Exception as exc:
            found.append({"repository": f"{user}/{repo}", "error": str(exc), "body": ""})
    return found


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        value = " ".join(data.split())
        if value:
            self.parts.append(value)


def official_app_changelog(app):
    """Check the official Google Play listing; never invent version notes."""
    package_ids = {
        "youtube": "com.google.android.youtube",
        "youtube-music": "com.google.android.apps.youtube.music",
        "google-photos": "com.google.android.apps.photos",
        "tiktok": "com.zhiliaoapp.musically",
        "wps-office": "cn.wps.moffice_eng",
    }
    package = package_ids.get(app)
    if not package:
        return UNAVAILABLE, ""
    url = f"https://play.google.com/store/apps/details?id={package}&hl=en&gl=US"
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urlopen(request, timeout=20) as response:
            page = response.read().decode("utf-8", errors="replace")
        # Google Play embeds recentChanges as a JSON string on many listing pages.
        match = re.search(r'"recentChanges"\s*:\s*("(?:\\.|[^"\\])*")', page)
        if match:
            change = json.loads(match.group(1)).strip()
            if change and not re.search(
                r"for new features, look for in.product education", change, re.I
            ):
                return change, url
        parser = VisibleText()
        parser.feed(html.unescape(page))
        visible = " ".join(parser.parts)
        generic = "For new features, look for in-product education"
        if generic.lower() in visible.lower():
            return (
                "Google Play проверен. В официальном разделе «What's new» "
                "указан только общий текст Google, без списка изменений этой версии.",
                url,
            )
        return (
            "Страница Google Play доступна, но извлечь отдельный version-specific changelog не удалось. "
            "Изменения версии не перечисляются, чтобы не придумывать их.",
            url,
        )
    except Exception as exc:
        return (
            f"Не удалось проверить официальный Google Play ({type(exc).__name__}: {exc}). "
            "Конкретные изменения приложения не подтверждены.",
            url,
        )


def filter_foreign_app_sections(body, app):
    """Remove only explicitly labelled sections for a different companion app."""
    if not body:
        return body
    if app != "youtube":
        return body
    lines = body.splitlines()
    result = []
    skip = False
    for line in lines:
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*$", line)
        if heading:
            title = heading.group(1).lower()
            skip = "youtube music" in title or "yt music" in title
        if skip:
            continue
        # Drop individual bullets explicitly describing YouTube Music only.
        if re.match(r"^\s*[-*]\s+.*(?:youtube music|yt music)", line, re.I):
            continue
        result.append(line)
    return "\n".join(result).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--history", type=Path, required=True)
    ap.add_argument("--published-at", default="")
    a = ap.parse_args()

    records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(a.records.glob("*.json"))]
    records = [r for r in records if r.get("app_name") == a.app and r.get("source") == a.source]
    if not records:
        raise RuntimeError(f"No build records for {a.app}/{a.source}")

    app_label = a.app.replace("-", " ").title()
    all_sources = source_changelogs(a.source)
    patch_sources = [x for x in all_sources if x.get("repository") == "lavinhoque33/revanced-patches"]
    tool_sources = [x for x in all_sources if x.get("repository") != "lavinhoque33/revanced-patches"]
    app_change, app_url = official_app_changelog(a.app)

    build_times = sorted({r.get("built_at", "") for r in records if r.get("built_at")})
    arches = sorted({r.get("arch", "не указана") for r in records})
    history_sources = []
    patch_sections = []
    for item in patch_sources:
        history_sources.append({k: item.get(k, "") for k in ("repository", "tag", "url", "published_at", "body", "error")})
        heading = f"**{item['repository']} — {item.get('tag', 'релиз')}**\n\nДата публикации источника: {kyiv(item.get('published_at'))} (Киев)"
        body = filter_foreign_app_sections(item.get("body", ""), a.app)
        if body:
            section = heading + "\n\n" + body
            if item.get("url"):
                section += f"\n\nИсточник: {item['url']}"
            patch_sections.append(section)
        else:
            patch_sections.append(heading + "\n\n" + UNAVAILABLE)

    patch_change = "\n\n".join(patch_sections) if patch_sections else (
        "Не найден отдельный релиз репозитория патчей для этого источника."
    )

    tool_sections = []
    for item in tool_sources:
        body = item.get("body") or ""
        heading = f"**{item['repository']} — {item.get('tag', 'релиз')}**"
        if body:
            tool_sections.append(heading + "\n\n" + body + (f"\n\nИсточник: {item['url']}" if item.get("url") else ""))
        elif item.get("error"):
            tool_sections.append(heading + "\n\nНе удалось получить changelog инструмента: " + item["error"])
    tool_change = "\n\n".join(tool_sections)

    compiled = ", ".join(kyiv(x) for x in build_times) if build_times else "Не указана"
    generated_at = datetime.now(KYIV).isoformat(timespec="seconds")
    published_at = a.published_at or os.environ.get("RELEASE_PUBLISHED_AT", "")
    published_display = kyiv(published_at) if published_at else "Будет уточнена после публикации"

    note = f"""# {a.title}

## Изменения приложения
**Официальный changelog Google Play**

{app_change}
{("Источник: " + app_url) if app_url else ""}

## Изменения патча
**Релиз репозитория патчей**

{patch_change}
"""
    if tool_change:
        note += f"""
## Изменения инструмента сборки
**Отдельно от патчей приложения**

{tool_change}
"""
    note += f"""
## Сборка
- Приложение: {app_label}
- Версия приложения: {records[0].get('resolved_version') or 'Не указана'}
- Версия патчей: {a.title.rsplit('v', 1)[-1]}
- Источник патчей: {a.source}
- Архитектуры: {', '.join(arches)}
- Дата компиляции: {compiled} (Киев)
- Дата публикации релиза: {published_display}{" (Киев)" if published_at else ""}
"""
    a.out.write_text(note.rstrip() + "\n", encoding="utf-8")

    patch_version_match = re.search(r"\\bv(.+)$", a.title)
    patch_version = patch_version_match.group(1).strip() if patch_version_match else ""
    entry = {
        "title": a.title, "app": a.app, "source": a.source,
        "app_version": records[0].get("resolved_version", ""),
        "patch_version": patch_version,
        "architectures": arches, "compiled_at": build_times,
        "published_at": published_at, "notes_generated_at": generated_at,
        "timezone": "Europe/Kyiv", "application_changelog": app_change,
        "application_changelog_url": app_url,
        "patch_changelog_sources": history_sources,
        "build_tool_changelog_sources": [
            {k: item.get(k, "") for k in ("repository", "tag", "url", "published_at", "body", "error")}
            for item in tool_sources
        ],
    }
    history = []
    if a.history.is_file():
        try:
            old = json.loads(a.history.read_text(encoding="utf-8"))
            history = old if isinstance(old, list) else old.get("releases", [])
        except (ValueError, OSError):
            raise RuntimeError("Existing release history is unreadable; refusing to overwrite it")
    identity = (entry["app"], entry["source"], entry["app_version"], entry["patch_version"], tuple(arches))
    match_index = next((i for i, x in enumerate(history) if
        (x.get("app"), x.get("source"), x.get("app_version"), x.get("patch_version", ""), tuple(x.get("architectures", []))) == identity), None)
    if match_index is None:
        history.append(entry)
    else:
        # Refresh metadata for this exact release without changing its position.
        history[match_index] = {**history[match_index], **entry}
    a.history.write_text(json.dumps({"timezone": "Europe/Kyiv", "releases": history}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
