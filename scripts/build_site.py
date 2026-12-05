#!/usr/bin/env python3
"""Build the static AutoBuilds site from the data the pipeline already has.

Writes, under docs/ (the GitHub Pages root):
  index.html                    catalog with search, filters and bulk import
  feed/<app>-<source>.html      full app page (this is ALSO the Obtainium source URL)

The app page replaces the minimal feed page written by update_obtainium.py and
must keep Obtainium import working. Obtainium's HTML source (lib/app_sources/
html.dart) downloads the page without running scripts, collects every <a href>
whose path ends in .apk, filters them with the app's apkFilterRegEx, sorts them
and takes the last one. So every app page:
  * keeps its URL (already saved in users' Obtainium),
  * carries the current APK link(s) as static <a href>,
  * carries no other .apk link at all (older versions link to release pages).
check_obtainium_links() enforces this before a page is written; a page that
fails keeps the minimal page from update_obtainium.py.

Inputs: obtainium-apps.json, obtainium-status.json, docs/feed/<app>-<source>.json,
patches/<app>-<source>.txt, sources/<source>.json, site/meta.json and the GitHub
Releases API (GITHUB_TOKEN/GH_TOKEN if set). --releases-json reads releases from
a file instead (offline tests).

Usage: python scripts/build_site.py [--releases-json FILE] [--out DIR]
"""
import argparse
import colorsys
import hashlib
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_app_naming():
    # Load src/app_naming.py by path: importing the src package pulls in the
    # whole build pipeline (curl_cffi, PyGithub), which the Pages job lacks.
    import importlib.util
    spec = importlib.util.spec_from_file_location("app_naming", ROOT / "src" / "app_naming.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.get_app_label


get_app_label = _load_app_naming()

REPO = "ZiTLi/AutoBuilds-APK"
REPO_URL = f"https://github.com/{REPO}"
SITE_URL = "https://zitli.github.io/AutoBuilds-APK/"
OBTAINIUM_URL = "https://github.com/ImranR98/Obtainium"
REDIRECT = "https://apps.obtainium.imranr.dev/redirect?r="
KYIV = timezone(timedelta(hours=2))
ASSET_VERSION = "4"

esc = html.escape


# ---------------------------------------------------------------- data loading

def load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def fetch_releases():
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    out = []
    for page in range(1, 11):
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/releases?per_page=100&page={page}",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "autobuilds-site",
                     **({"Authorization": f"Bearer {token}"} if token else {})},
        )
        with urllib.request.urlopen(req, timeout=30) as res:
            batch = json.loads(res.read().decode("utf-8"))
        out.extend(batch)
        if len(batch) < 100:
            break
    return out


def read_patches(app, source):
    """patches/<app>-<source>.txt: '+ Name' enabled, '- Name' disabled."""
    path = ROOT / "patches" / f"{app}-{source}.txt"
    if not path.is_file():
        for candidate in (ROOT / "patches").glob("*.txt"):
            if candidate.name.lower() == path.name.lower():
                path = candidate
                break
        else:
            return [], []
    on, off = [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("+"):
            # "+ Name {key=value}" carries patch options: show the name only.
            on.append(line[1:].split("{", 1)[0].strip())
        elif line.startswith("-"):
            off.append(line[1:].strip())
    return on, off


PATCH_LIST_FILES = ("patches-list.json", "patches.json")
TOOL_REPO = re.compile(r"(^|-)(cli|desktop|manager)$", re.I)


def patch_source_repo(source):
    """(provider, repo id) of the patch repository of a source, any provider."""
    path = ROOT / "sources" / f"{source}.json"
    try:
        entries = load_json(path) if path.is_file() else []
    except ValueError:
        return None
    repos = []
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict):
            continue
        provider = str(e.get("provider") or "github").lower()
        rid = str(e.get("project") or "") if provider == "gitlab" else (
            f"{e['user']}/{e['repo']}" if e.get("user") and e.get("repo") else "")
        if rid and provider in ("github", "codeberg", "gitlab"):
            repos.append((e, provider, rid))
    for e, provider, rid in repos:
        if e.get("role") == "patch_changelog":
            return provider, rid
    repos = [(e, p, r) for e, p, r in repos
             if e.get("role") != "tool" and not TOOL_REPO.search(r.rsplit("/", 1)[-1])]
    return (repos[-1][1], repos[-1][2]) if repos else None


def _raw_urls(provider, rid, version, name):
    """Raw file URLs to try: the tag of the published patch version, then the default branch."""
    tags = [f"v{version}", version] if version else []
    if provider == "github":
        return [f"https://raw.githubusercontent.com/{rid}/{t}/{name}" for t in tags + ["HEAD"]]
    if provider == "codeberg":
        return ([f"https://codeberg.org/{rid}/raw/tag/{t}/{name}" for t in tags]
                + [f"https://codeberg.org/{rid}/raw/branch/{b}/{name}" for b in ("main", "master")])
    if provider == "gitlab":
        return [f"https://gitlab.com/{rid}/-/raw/{t}/{name}" for t in tags + ["main", "master"]]
    return []


_patch_list_cache = {}


def fetch_patch_list(source, version):
    """Parsed patches-list.json / patches.json of the source's patch repo at the
    published patch version (or its default branch), or None. Cached per run."""
    repo = patch_source_repo(source)
    if not repo:
        return None
    key = (repo, version)
    if key not in _patch_list_cache:
        _patch_list_cache[key] = None
        for name in PATCH_LIST_FILES:
            for url in _raw_urls(*repo, version, name):
                try:
                    data = json.loads(_get(url, timeout=30))
                except Exception:
                    continue
                if isinstance(data, (list, dict)):
                    _patch_list_cache[key] = data
                    break
            if _patch_list_cache[key] is not None:
                break
    return _patch_list_cache[key]


def _compatible(patch, pkg):
    """True / False for a package, None for a universal patch (no package list)."""
    cp = patch.get("compatiblePackages")
    if not cp:
        return None
    if isinstance(cp, dict):
        return pkg in cp
    return any((c.get("packageName") or c.get("name")) == pkg if isinstance(c, dict) else c == pkg for c in cp)


def patch_details(data, pkg, on_names, off_names):
    """[{name, description, on}] for an app from a patch list: patches made for
    its package (on by default unless "use"/"default" is false) plus universal
    patches switched on in patches/<app>-<source>.txt; "+" and "-" lines win."""
    patches = data.get("patches") if isinstance(data, dict) else data
    on_set, off_set = {n.lower() for n in on_names}, {n.lower() for n in off_names}
    out, seen = [], set()
    for p in patches if isinstance(patches, list) else []:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        name = str(p["name"])
        low = name.lower()
        compat = _compatible(p, pkg)
        if compat is False or (compat is None and low not in on_set) or low in seen:
            continue
        default = p.get("use", p.get("default", True)) is not False
        out.append({"name": name, "description": str(p.get("description") or "").strip(),
                    "on": low in on_set or (default and low not in off_set)})
        seen.add(low)
    for n in on_names:
        if n.lower() not in seen:
            out.append({"name": n, "description": "", "on": True})
    return sorted(out, key=lambda x: x["name"].lower())


def patch_repo(source):
    """GitHub repo of the patches for a source (sources/<source>.json)."""
    path = ROOT / "sources" / f"{source}.json"
    if not path.is_file():
        return None
    try:
        entries = load_json(path)
    except ValueError:
        return None
    repos = [e for e in entries if isinstance(e, dict) and e.get("user") and e.get("repo")
             and str(e.get("provider") or "github").lower() == "github"]
    for e in repos:
        if e.get("role") == "patch_changelog":
            return f"{e['user']}/{e['repo']}"
    repos = [e for e in repos if e.get("role") != "tool"
             and not re.search(r"(^|-)(cli|desktop|manager)$", str(e["repo"]), re.I)]
    return f"{repos[-1]['user']}/{repos[-1]['repo']}" if repos else None


def meta_for(meta, app, source):
    out = {}
    out.update(meta.get(app) or {})
    out.update(meta.get(f"{app}-{source}") or {})
    return out


# ------------------------------------------------------------------- helpers

def human_size(n):
    if not n:
        return ""
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return (f"{n:.0f} {unit}" if unit in ("Б", "КБ") else f"{n:.1f} {unit}").replace(".", ",")
        n /= 1024


def fmt_date(iso):
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(KYIV)
    except ValueError:
        return ""
    return dt.strftime("%d.%m.%Y")


def icon_src(app, depth):
    """Icon URL for a page at the given depth: meta icon, else the downloaded Play icon."""
    icon = app["meta"].get("icon") or app.get("icon_file")
    if icon and not re.match(r"https?://", icon):
        icon = "../" * depth + icon
    return icon


def original_package(app_name):
    """Package of the unpatched app, from apps/<platform>/<app>.json."""
    for path in sorted((ROOT / "apps").glob(f"*/{app_name}.json")):
        try:
            pkg = str(load_json(path).get("package") or "").strip()
        except ValueError:
            continue
        if pkg:
            return pkg
    return None


UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36",
      "Accept-Language": "en"}


def _get(url, timeout=20, headers=None):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return res.read()


def _is_image(data):
    return bool(data) and (data[:4] == b"\x89PNG" or data[:3] == b"\xff\xd8\xff"
                           or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"))


def icon_from_play(pkg):
    page = _get(f"https://play.google.com/store/apps/details?id={urllib.parse.quote(pkg)}&hl=en").decode("utf-8", "replace")
    m = re.search(r'<meta property="og:image" content="(https://play-lh\.googleusercontent\.com/[^"=]+)', page)
    return _get(m.group(1) + "=s128") if m else None


def fetch_icons(apps, out_dir):
    """Original icon for each app from its Google Play page (by the unpatched
    package from apps/*/<app>.json) into assets/icons/<app>.<ext>. Best effort:
    an app without one keeps its coloured letter; site/meta.json "icon" wins.
    APKPure blocks GitHub runners (403) and icons inside the APK are mostly
    obfuscated, so neither is tried (measured 2026-12-04)."""
    icons_dir = Path(out_dir) / "assets" / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)
    done = {}
    for app in apps:
        if app["meta"].get("icon"):
            continue
        name = app["app"]
        if name not in done:
            done[name] = None
            pkg = original_package(name)
            if pkg:
                try:
                    data = icon_from_play(pkg)
                    if _is_image(data):
                        ext = "webp" if data[:4] == b"RIFF" else "jpg" if data[:3] == b"\xff\xd8\xff" else "png"
                        (icons_dir / f"{name}.{ext}").write_bytes(data)
                        done[name] = f"assets/icons/{name}.{ext}"
                except Exception as e:  # network, 404 (not on Play), parse
                    print(f"icon {name} ({pkg}): {e}", file=sys.stderr)
        app["icon_file"] = done[name]
    print(f"Icons: {sum(1 for v in done.values() if v)} of {len(done)} from Google Play")


def avatar(title, icon=None):
    if icon:
        return f'<img class="avatar" src="{esc(icon)}" alt="" loading="lazy" width="56" height="56">'
    hue = int(hashlib.md5(title.encode("utf-8")).hexdigest()[:4], 16) % 360
    r, g, b = colorsys.hls_to_rgb(hue / 360, 0.42, 0.55)
    color = f"#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}"
    letter = esc(title.strip()[:1].upper() or "?")
    return f'<span class="avatar" style="background:{color}" aria-hidden="true">{letter}</span>'


def import_link(entry):
    deep = "obtainium://app/" + urllib.parse.quote(
        json.dumps(entry, ensure_ascii=False, separators=(",", ":")), safe="-_.!~*'()")
    return REDIRECT + urllib.parse.quote(deep, safe="-_.!~*'()")


def inline_md(text):
    text = esc(text, quote=False)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)

    def link(m):
        label, url = m.group(1), html.unescape(m.group(2))
        if not re.match(r"https?://", url) or url.lower().split("?")[0].endswith(".apk"):
            return label
        return f'<a href="{esc(url)}" rel="noopener">{label}</a>'
    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, text)


def render_markdown(md):
    """Small, safe Markdown subset for release notes: headings, nested lists,
    paragraphs, bold, code, links. Everything is HTML-escaped first."""
    out, stack, para = [], [], []

    def close_para():
        if para:
            out.append("<p>" + inline_md(" ".join(para)) + "</p>")
            para.clear()

    def close_lists(level=0):
        while len(stack) > level:
            stack.pop()
            out.append("</li></ul>")

    for raw in md.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        m = re.match(r"^(\s*)[-*]\s+(.*)$", line)
        if m:
            close_para()
            level = len(m.group(1)) // 2 + 1
            if level > len(stack):
                while len(stack) < level:
                    out.append("<ul><li>")
                    stack.append(1)
            else:
                close_lists(level)
                out.append("</li><li>")
            out.append(inline_md(m.group(2)))
            continue
        h = re.match(r"^(#{1,6})\s+(.*)$", line)
        if h:
            close_para(); close_lists()
            out.append(f"<h4>{inline_md(h.group(2))}</h4>")
            continue
        if not line.strip():
            close_para(); close_lists()
            continue
        if stack and raw.startswith(" "):
            out.append(" " + inline_md(line.strip()))
            continue
        close_lists()
        para.append(line.strip())
    close_para(); close_lists()
    return "\n".join(out).replace("<ul><li></li><li>", "<ul><li>")


def parse_release_body(body):
    """Split the pipeline's release notes into build facts and patch changes."""
    body = body or ""
    facts, changes = {}, ""
    parts = re.split(r"^##\s+Изменения патчей\s*$", body, maxsplit=1, flags=re.M)
    build = parts[0]
    if len(parts) > 1:
        changes = parts[1].strip()
    for m in re.finditer(r"^-\s+([^:\n]+):\s*(.+)$", build, flags=re.M):
        facts[m.group(1).strip()] = m.group(2).strip()
    if changes.startswith("Релиз патчей не найден"):
        changes = ""
    return facts, changes


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.hrefs.append(href)


def apk_hrefs(page_html, base):
    """All <a href> that Obtainium would treat as APK links."""
    p = _Links()
    p.feed(page_html)
    out = []
    for href in p.hrefs:
        url = urllib.parse.urljoin(base, href.strip())
        path = urllib.parse.unquote(urllib.parse.urlparse(url).path).lower()
        if path.endswith((".apk", ".xapk", ".apks", ".apkm", ".zip")):
            out.append(url)
    return out


def check_obtainium_links(page_html, page_url, feed_apks, settings):
    """Raise ValueError unless the page offers Obtainium exactly the feed's APKs."""
    found = apk_hrefs(page_html, page_url)
    expected = sorted(a["url"] for a in feed_apks)
    if sorted(set(found)) != expected:
        raise ValueError(f"APK links {sorted(set(found))} != feed {expected}")
    rx = settings.get("apkFilterRegEx")
    if rx:
        reg = re.compile(rx)
        for url in found:
            if not reg.search(urllib.parse.unquote(url)):
                raise ValueError(f"APK link {url} does not match apkFilterRegEx {rx}")
    vrx = settings.get("versionExtractionRegEx")
    if vrx:
        for url in found:
            if not re.search(vrx, urllib.parse.unquote(url)):
                raise ValueError(f"APK link {url} does not match versionExtractionRegEx")


# ------------------------------------------------------------------ templates

def head(title, description, depth):
    prefix = "../" * depth
    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark light">
<meta name="theme-color" content="#0d1117">
<meta name="description" content="{esc(description)}">
<title>{esc(title)}</title>
<link rel="stylesheet" href="{prefix}assets/site.css?v={ASSET_VERSION}">
<script>
(function(d){{var h=d.documentElement,t;h.classList.add(/Android/i.test(navigator.userAgent)?'is-android':'is-desktop');
try{{t=localStorage.getItem('theme')}}catch(e){{}}if(t==='light'||t==='dark')h.dataset.theme=t;
d.addEventListener('click',function(e){{if(!e.target.closest('#theme-toggle'))return;
var cur=h.dataset.theme||(matchMedia('(prefers-color-scheme: light)').matches?'light':'dark'),next=cur==='light'?'dark':'light';
h.dataset.theme=next;try{{localStorage.setItem('theme',next)}}catch(e){{}}}});}})(document);
</script>
</head>
"""


def topbar(depth, back=False):
    prefix = "../" * depth
    left = (f'<a class="back" href="{prefix}">← Все приложения</a>' if back
            else f'<a class="brand" href="{prefix}">AutoBuilds</a>')
    return f"""<header class="topbar"><div class="wrap">
 {left}
 <nav><a href="{prefix}#help">Как установить</a><a href="{REPO_URL}" rel="noopener">GitHub</a>
  <button type="button" class="theme-toggle" id="theme-toggle" title="Светлая или тёмная тема" aria-label="Переключить тему">
   <svg class="icon-sun" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4.5"/><path d="M12 1.5v3M12 19.5v3M1.5 12h3M19.5 12h3M4.6 4.6l2.1 2.1M17.3 17.3l2.1 2.1M4.6 19.4l2.1-2.1M17.3 6.7l2.1-2.1"/></svg>
   <svg class="icon-moon" viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11z"/></svg>
  </button></nav>
</div></header>
"""


def footer(depth):
    prefix = "../" * depth
    return f"""<footer class="footer"><div class="wrap">
 Сборки собираются автоматически из <a href="{REPO_URL}" rel="noopener">ZiTLi/AutoBuilds-APK</a>.
 <a href="https://raw.githubusercontent.com/{REPO}/main/obtainium-apps.json" rel="noopener">JSON для Obtainium</a>
</div></footer>
"""


HELP_HTML = f"""<details class="help" id="help">
 <summary><h2>Как установить и получать обновления</h2></summary>
 <ol>
  <li><strong>Через Obtainium (рекомендуется).</strong> Установите <a href="{OBTAINIUM_URL}/releases/latest" rel="noopener">Obtainium</a>, откройте этот сайт на телефоне и нажмите «Импорт» у нужного приложения или «Импортировать все». Obtainium сам будет проверять и ставить новые сборки.</li>
  <li><strong>Вручную.</strong> Нажмите «Скачать», откройте APK и разрешите установку из этого источника. Новые версии придётся скачивать так же.</li>
  <li><strong>Вход через Google.</strong> Приложениям Google (YouTube, YouTube Music, Google Фото) для входа в аккаунт нужен <a href="https://github.com/MorpheApp/MicroG-RE/releases/latest" rel="noopener">MicroG RE</a>.</li>
  <li><strong>Если установка не идёт.</strong> Удалите оригинальное приложение с тем же именем пакета или прошлую сборку с другой подписью, затем установите снова.</li>
 </ol>
</details>
"""


def app_page(app):
    title = app["title"]
    m = app["meta"]
    desc = m.get("description") or f"Пропатченная сборка {app['label']} с патчами {app['source']}."
    channel_badge = ('<span class="badge dev">DEV</span>' if app["channel"] == "dev"
                     else '<span class="badge">Основная</span>')
    dl_links = "\n".join(
        f'  <a class="btn btn-download dl" href="{esc(a["url"])}">Скачать APK'
        f'{" (" + esc(a["arch"]) + ")" if len(app["apks"]) > 1 and a["arch"] != "universal" else ""}'
        f'{"<span class=" + chr(34) + "btn-note" + chr(34) + "> · " + esc(a["size"]) + "</span>" if a.get("size") else ""}</a>'
        for a in app["apks"])
    facts = [("Версия приложения", app["app_version"]), ("Версия патчей", app["patch_version"]),
             ("Пакет", f'<code>{esc(app["package_id"])}</code>'),
             ("Патчи", (f'<a href="https://github.com/{esc(app["patch_repo"])}" rel="noopener">{esc(app["patch_repo"])}</a>'
                        if app["patch_repo"] else esc(app["source"]))),
             ("Архитектура", ", ".join(esc(a["arch"]) for a in app["apks"])),
             ("Размер", " / ".join(esc(a["size"]) for a in app["apks"] if a.get("size"))),
             ("Опубликовано", esc(app["date"])),
             ("Канал", "DEV (тестовая)" if app["channel"] == "dev" else "Основная"),
             ("Релиз", f'<a href="{esc(app["release_url"])}" rel="noopener">{esc(app["release_tag"])}</a>')]
    facts_html = "\n".join(f"  <dt>{k}</dt><dd>{v if k in ('Пакет', 'Патчи', 'Релиз') else esc(str(v))}</dd>"
                           for k, v in facts if v)
    changes = (f'<section class="card"><h2>Что нового</h2><div class="md">{render_markdown(app["changes"])}</div></section>'
               if app["changes"] else "")
    patches = ""
    details = app.get("patch_details")
    if details:
        def item(p):
            desc = f'<span class="muted">{esc(p["description"])}</span>' if p["description"] else ""
            return f'<li><b>{esc(p["name"])}</b>{desc}</li>'
        on = [p for p in details if p["on"]]
        off = [p for p in details if not p["on"]]
        patches = (f'<section class="card"><details{" open" if len(details) <= 40 else ""}><summary><h2>Патчи</h2><span class="muted">включено {len(on)}'
                   f'{", выключено " + str(len(off)) if off else ""}</span></summary>'
                   f'<ul class="patches on detailed">{"".join(item(p) for p in on)}</ul>'
                   + (f'<h3>Выключены</h3><ul class="patches off detailed">{"".join(item(p) for p in off)}</ul>' if off else "")
                   + '</details></section>')
    elif app["patches_on"] or app["patches_off"]:
        on = "".join(f"<li>{esc(p)}</li>" for p in app["patches_on"])
        off = "".join(f"<li>{esc(p)}</li>" for p in app["patches_off"])
        patches = (f'<section class="card"><details><summary><h2>Патчи</h2><span class="muted">включено {len(app["patches_on"])}'
                   f'{", выключено " + str(len(app["patches_off"])) if app["patches_off"] else ""}</span></summary>'
                   f'<ul class="patches on">{on}</ul>'
                   f'{"<h3>Выключены</h3><ul class=" + chr(34) + "patches off" + chr(34) + ">" + off + "</ul>" if off else ""}'
                   f'</details></section>')
    history = ""
    if app["history"]:
        rows = "".join(
            f'<li><a href="{esc(h["url"])}" rel="noopener">{esc(h["name"])}</a>'
            f'<span class="muted">{esc(h["date"])}{" · DEV" if h["dev"] else ""}</span></li>'
            for h in app["history"])
        history = f'<section class="card"><h2>Предыдущие версии</h2><ul class="history">{rows}</ul></section>'
    return (head(f"{title} — AutoBuilds", desc, 1) + "<body>\n" + topbar(1, back=True) + f"""<main class="wrap app-page">
<section class="hero">
 {avatar(app['label'], icon_src(app, 1))}
 <div class="hero-text">
  <h1>{esc(app['label'])} <span class="source">{esc(app['source'])}</span></h1>
  <p class="meta">{channel_badge} APK {esc(app['app_version'])} · Патч {esc(app['patch_version'])}{' · ' + esc(app['date']) if app['date'] else ''}</p>
 </div>
</section>
<div class="actions">
{dl_links}
  <a class="btn btn-import" href="{esc(app['import_url'])}">Импорт в Obtainium</a>
</div>
<p class="hint only-desktop">Импорт открывает Obtainium, поэтому нажмите его на телефоне. На компьютере удобнее скачать APK.</p>
<section class="card"><h2>Описание</h2><p>{esc(desc)}</p></section>
<section class="card"><h2>Подробности</h2><dl class="facts">
{facts_html}
</dl></section>
{changes}
{patches}
{history}
</main>
""" + footer(1) + "</body>\n</html>\n")


def index_page(apps, categories):
    sources = sorted({a["source"] for a in apps})
    cats = [c for c in categories if any(a["category"] == c for a in apps)]
    cats += sorted({a["category"] for a in apps} - set(cats))
    cards = []
    for a in apps:
        apk = a["apks"][0] if len(a["apks"]) == 1 else None
        dl_href = apk["url"] if apk else f"feed/{a['slug']}.html"
        size = apk.get("size") if apk else ""
        cards.append(f"""<article class="app-card" data-name="{esc((a['label'] + ' ' + a['source'] + ' ' + a['package_id']).lower())}"
  data-channel="{a['channel']}" data-source="{esc(a['source'])}" data-category="{esc(a['category'])}" data-date="{esc(a['published_at'])}" data-id="{esc(a['package_id'])}">
 <label class="pick" title="Выбрать для импорта"><input type="checkbox" value="{esc(a['package_id'])}" aria-label="Выбрать {esc(a['label'])}"></label>
 <a class="card-main" href="feed/{esc(a['slug'])}.html">
  {avatar(a['label'], icon_src(a, 0))}
  <span class="card-text">
   <span class="card-title"><span class="name">{esc(a['label'])}</span> <span class="src">{esc(a['source'])}</span>{' <span class="badge dev">DEV</span>' if a['channel'] == 'dev' else ''}</span>
   <span class="card-meta">APK {esc(a['app_version'])} · патч {esc(a['patch_version'])}</span>
   <span class="card-meta">{esc(a['date'])}{(' · ' + esc(size)) if size else ''}</span>
   <span class="card-desc">{esc(a['meta'].get('description') or a['category'])}</span>
  </span>
 </a>
 <div class="card-actions">
  <a class="btn btn-sm btn-download" href="{esc(dl_href)}">Скачать</a>
  <a class="btn btn-sm btn-import" href="{esc(a['import_url'])}">Импорт</a>
 </div>
</article>""")
    entries = json.dumps([a["entry"] for a in apps], ensure_ascii=False).replace("</", "<\\/")
    src_opts = "".join(f'<option value="{esc(s)}">{esc(s)}</option>' for s in sources)
    cat_chips = "".join(f'<button type="button" class="chip" data-category="{esc(c)}">{esc(c)}</button>' for c in cats)
    return (head("AutoBuilds — пропатченные приложения для Android",
                 "Каталог пропатченных APK: скачивание и импорт в Obtainium.", 0)
            + "<body>\n" + topbar(0) + f"""<main class="wrap">
<section class="intro">
 <h1>Пропатченные приложения</h1>
 <p>Свежие сборки на патчах Morphe и ReVanced, новые сверху. Скачайте APK или импортируйте в <a href="{OBTAINIUM_URL}" rel="noopener">Obtainium</a>, чтобы обновления приходили сами.</p>
</section>
<section class="toolbar" aria-label="Поиск и фильтры">
 <input type="search" id="q" placeholder="Поиск по названию, источнику или пакету" aria-label="Поиск">
 <div class="filters">
  <div class="seg" role="group" aria-label="Канал">
   <button type="button" class="seg-btn active" data-channel="">Все</button>
   <button type="button" class="seg-btn" data-channel="auto">Основные</button>
   <button type="button" class="seg-btn" data-channel="dev">DEV</button>
  </div>
  <select id="source" aria-label="Источник патчей"><option value="">Все источники</option>{src_opts}</select>
  <select id="sort" aria-label="Сортировка"><option value="date">Сначала новые</option><option value="name">По названию</option></select>
 </div>
 <div class="chips" role="group" aria-label="Категория"><button type="button" class="chip active" data-category="">Все категории</button>{cat_chips}</div>
</section>
<section class="bulk">
 <span id="count" class="muted">Приложений: {len(apps)}</span>
 <span class="bulk-actions">
  <button type="button" class="btn btn-sm" id="select-toggle" aria-pressed="false">Выбрать</button>
  <a class="btn btn-sm btn-import" id="bulk-import" href="#">Импортировать все</a>
 </span>
</section>
<section class="grid" id="grid">
{chr(10).join(cards)}
</section>
<p class="empty" id="empty" hidden>Ничего не найдено. Измените поиск или фильтры.</p>
{HELP_HTML}
</main>
<script type="application/json" id="apps-data">{entries}</script>
<script src="assets/site.js?v={ASSET_VERSION}" defer></script>
""" + footer(0) + "</body>\n</html>\n")


# ----------------------------------------------------------------------- main

def collect(releases):
    entries = load_json(ROOT / "obtainium-apps.json")
    status = {s["id"]: s for s in load_json(ROOT / "obtainium-status.json", [])}
    meta = {k: v for k, v in load_json(ROOT / "site" / "meta.json", {}).items() if not k.startswith("_")}
    by_tag = {r.get("tag_name"): r for r in releases}
    apps = []
    for entry in entries:
        st = status.get(entry["id"])
        page_url = entry["url"]
        slug = page_url.rsplit("/", 1)[-1].removesuffix(".html")
        feed_path = ROOT / "docs" / "feed" / f"{slug}.json"
        if not st or not feed_path.is_file():
            print(f"skip {entry['id']}: no status or feed JSON", file=sys.stderr)
            continue
        feed = load_json(feed_path)
        app, source = st["app_name"], st["source"]
        rel = by_tag.get(feed.get("release_tag")) or {}
        sizes = {a.get("name"): a.get("size") for a in rel.get("assets", [])}
        facts, changes = parse_release_body(rel.get("body"))
        manifests = {f"manifest-{app}-{source}.json", f"manifest-dev-{app}-{source}.json"}
        history = []
        for r in sorted(releases, key=lambda r: r.get("published_at") or "", reverse=True):
            if r.get("draft") or r.get("tag_name") == feed.get("release_tag"):
                continue
            if any(str(a.get("name", "")).lower() in manifests for a in r.get("assets", [])):
                history.append({"name": r.get("name") or r.get("tag_name"), "url": r.get("html_url") or f"{REPO_URL}/releases/tag/{r.get('tag_name')}",
                                "date": fmt_date(r.get("published_at")), "dev": str(r.get("tag_name", "")).startswith("dev-")})
        on, off = read_patches(app, source)
        m = meta_for(meta, app, source)
        label = get_app_label(app)
        apps.append({
            "slug": slug, "page_url": page_url, "entry": entry, "app": app, "source": source,
            "label": label, "title": f"{label} ({source})", "meta": m,
            "category": m.get("category") or "Другое",
            "channel": feed.get("channel") or st.get("channel") or "auto",
            "package_id": feed.get("package_id") or entry["id"],
            "app_version": feed.get("app_version", ""), "patch_version": feed.get("patch_version", ""),
            "release_tag": feed.get("release_tag", ""), "release_url": feed.get("release_url", ""),
            "published_at": rel.get("published_at") or "", "date": fmt_date(rel.get("published_at")),
            "apks": [{**a, "size": human_size(sizes.get(a["name"]))} for a in feed.get("apks", [])],
            "feed_apks": feed.get("apks", []),
            "settings": json.loads(entry.get("additionalSettings") or "{}"),
            "import_url": import_link(entry), "facts": facts, "changes": changes,
            "patches_on": on, "patches_off": off, "patch_repo": patch_repo(source), "history": history[:10],
        })
    apps.sort(key=lambda a: a["published_at"], reverse=True)
    return apps


def fetch_patch_details(apps):
    """Names and descriptions of the patches in each build, from the patch
    repo's patches-list.json / patches.json (GitHub, Codeberg or GitLab).
    Best effort: without a list the page keeps patches/<app>-<source>.txt."""
    found = 0
    for app in apps:
        try:
            data = fetch_patch_list(app["source"], app["patch_version"])
            pkg = original_package(app["app"]) or app["package_id"]
            app["patch_details"] = patch_details(data, pkg, app["patches_on"], app["patches_off"]) if data else []
        except Exception as e:
            print(f"patch list {app['slug']}: {e}", file=sys.stderr)
            app["patch_details"] = []
        found += bool(app["patch_details"])
    print(f"Patch descriptions: {found} of {len(apps)} apps")


def build(out_dir, releases, icons=False):
    out_dir = Path(out_dir)
    categories = load_json(ROOT / "site" / "meta.json", {}).get("_categories", [])
    apps = collect(releases)
    if icons:
        fetch_icons(apps, out_dir)
        fetch_patch_details(apps)
    written, kept = 0, 0
    (out_dir / "feed").mkdir(parents=True, exist_ok=True)
    for app in apps:
        page = app_page(app)
        try:
            check_obtainium_links(page, app["page_url"], app["feed_apks"], app["settings"])
        except ValueError as e:
            print(f"KEEP minimal page for {app['slug']}: {e}", file=sys.stderr)
            kept += 1
            continue
        (out_dir / "feed" / f"{app['slug']}.html").write_text(page, encoding="utf-8")
        written += 1
    (out_dir / "index.html").write_text(index_page(apps, categories), encoding="utf-8")
    print(f"Site: {len(apps)} apps in catalog, {written} app pages written, {kept} kept minimal")
    return apps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--releases-json")
    ap.add_argument("--out", default=str(ROOT / "docs"))
    ap.add_argument("--no-icons", action="store_true", help="skip downloading icons")
    args = ap.parse_args()
    releases = load_json(args.releases_json) if args.releases_json else fetch_releases()
    build(args.out, releases, icons=not args.no_icons)


if __name__ == "__main__":
    main()
