#!/usr/bin/env python3
"""Generate evidence-based release notes for a dedicated APK release."""
import argparse
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")
UNAVAILABLE = "Информация об изменениях недоступна: источник не предоставляет changelog."


def kyiv(value):
    if not value:
        return "Не указана"
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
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
            body = (release.get("body") or "").strip()
            found.append({
                "repository": f"{user}/{repo}",
                "tag": release.get("tag_name") or "не указан",
                "url": release.get("html_url") or "",
                "published_at": release.get("published_at") or release.get("created_at") or "",
                "body": body,
            })
        except Exception as exc:
            found.append({"repository": f"{user}/{repo}", "error": str(exc), "body": ""})
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--history", type=Path, required=True)
    a = ap.parse_args()

    records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(a.records.glob("*.json"))]
    records = [r for r in records if r.get("app_name") == a.app and r.get("source") == a.source]
    if not records:
        raise RuntimeError(f"No build records for {a.app}/{a.source}")

    app_label = a.app.replace("-", " ").title()
    patch_sources = source_changelogs(a.source)
    build_times = sorted({r.get("built_at", "") for r in records if r.get("built_at")})
    arches = sorted({r.get("arch", "не указана") for r in records})
    app_change = UNAVAILABLE
    patch_sections = []
    history_sources = []
    for item in patch_sources:
        history_sources.append({k: item.get(k, "") for k in ("repository", "tag", "url", "published_at", "body", "error")})
        heading = f"**{item['repository']} — {item.get('tag', 'релиз')}**\\n\\nДата публикации источника: {kyiv(item.get('published_at'))} (Киев)"
        if item.get("body"):
            patch_sections.append(heading + "\n\n" + item["body"])
            if item.get("url"):
                patch_sections[-1] += f"\n\nИсточник: {item['url']}"
        else:
            patch_sections.append(heading + "\n\n" + UNAVAILABLE)

    patch_change = "\n\n".join(patch_sections) if patch_sections else UNAVAILABLE
    compiled = ", ".join(kyiv(x) for x in build_times) if build_times else "Не указана"
    now = datetime.now(KYIV).isoformat(timespec="seconds")

    note = f"""# {a.title}

## Изменения приложения
**Официальный changelog**

{app_change}

## Изменения патча
**Описание последнего релиза патчей**

{patch_change}

## Сборка
- Приложение: {app_label}
- Версия приложения: {records[0].get('resolved_version') or 'Не указана'}
- Источник патчей: {a.source}
- Архитектуры: {', '.join(arches)}
- Дата компиляции: {compiled} (Киев)
- Дата публикации релиза: {kyiv(now)} (Киев)
"""
    a.out.write_text(note.rstrip() + "\n", encoding="utf-8")

    entry = {
        "title": a.title, "app": a.app, "source": a.source,
        "app_version": records[0].get("resolved_version", ""),
        "architectures": arches, "compiled_at": build_times,
        "notes_generated_at": now, "timezone": "Europe/Kyiv",
        "application_changelog": app_change,
        "patch_changelog_sources": history_sources,
    }
    history = []
    if a.history.is_file():
        try:
            old = json.loads(a.history.read_text(encoding="utf-8"))
            history = old if isinstance(old, list) else old.get("releases", [])
        except (ValueError, OSError):
            raise RuntimeError("Existing release history is unreadable; refusing to overwrite it")
    identity = (entry["app"], entry["source"], entry["app_version"], tuple(arches))
    if not any((x.get("app"), x.get("source"), x.get("app_version"), tuple(x.get("architectures", []))) == identity for x in history):
        history.append(entry)
    a.history.write_text(json.dumps({"timezone": "Europe/Kyiv", "releases": history}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
