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

Inputs: obtainium-apps.json, obtainium-status.json, build-report.json,
docs/feed/<app>-<source>.json,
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
import shutil
import sys
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo
from datetime import datetime, timezone, timedelta
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from site_i18n import Translator, lang_of  # noqa: E402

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


def _load_applied_patches():
    # By path for the same reason as app_naming above.
    import importlib.util
    spec = importlib.util.spec_from_file_location("applied_patches", ROOT / "src" / "applied_patches.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


applied_patches = _load_applied_patches()


def _load_channel():
    # By path for the same reason as app_naming above.
    import importlib.util
    spec = importlib.util.spec_from_file_location("channel", ROOT / "src" / "channel.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_channel = _load_channel()
release_channel = _channel.release_channel
# Stored channel names; older data says "auto" / "dev".
channel_id = _channel.channel_id

REPO = "ZiTLi/AutoBuilds-APK"
REPO_URL = f"https://github.com/{REPO}"
SITE_URL = "https://zitli.github.io/AutoBuilds-APK/"
OBTAINIUM_URL = "https://github.com/ImranR98/Obtainium"
REDIRECT = "https://apps.obtainium.imranr.dev/redirect?r="
KYIV = ZoneInfo("Europe/Kyiv")  # +2 in winter, +3 in summer
ASSET_VERSION = "20"
ICON_CACHE_DAYS = 7

esc = html.escape


# The site is bilingual in one set of pages: both languages are in the HTML and
# CSS shows the one in <html data-lang> (ru without scripts). Keeping one page
# per app keeps the Obtainium URLs and their single APK link as they are.

def L(ru, en=None):
    """Inline text in both languages; arguments are HTML already."""
    if en is None or en == ru:
        return ru
    return f'<span class="l-ru" lang="ru">{ru}</span><span class="l-en" lang="en">{en}</span>'


def T(ru, en=None):
    """Plain text in both languages (escaped)."""
    return L(esc(ru), None if en is None else esc(en))


def LB(ru, en, tag="div", cls=""):
    """Block of HTML in both languages."""
    if en is None or en == ru:
        return f'<{tag} class="{cls}">{ru}</{tag}>'
    return f'<{tag} class="{cls} l-ru" lang="ru">{ru}</{tag}><{tag} class="{cls} l-en" lang="en">{en}</{tag}>'


def I18N(**attrs):
    """data-i18n attribute: {"placeholder": ["ru", "en"], "text": [...]} applied by the head script."""
    return f"data-i18n='{esc(json.dumps(attrs, ensure_ascii=False), quote=False).replace(chr(39), '&#x27;')}'"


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


def source_file(source):
    """sources/<source>.json, letter case ignored: the feed lowercases the source
    while a file may keep capitals (sources/Hoo.json)."""
    path = ROOT / "sources" / f"{source}.json"
    if not path.is_file():
        for candidate in (ROOT / "sources").glob("*.json"):
            if candidate.stem.lower() == str(source).lower():
                return candidate
    return path


def patch_source_repo(source):
    """(provider, repo id) of the patch repository of a source, any provider."""
    path = source_file(source)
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


def extra_patch_items(extras):
    """[{name, version, source, description_ru, description_en}] of the extra
    patches a release carries; descriptions from sources/<extra>.json."""
    items = []
    for e in extras or []:
        try:
            header = load_json(source_file(e["source"]), [])
            header = header[0] if isinstance(header, list) and header and isinstance(header[0], dict) else {}
        except (OSError, ValueError):
            header = {}
        descriptions = header.get("descriptions") or {}
        site = header.get("site") or {}
        for name in e.get("patches") or [e["source"]]:
            ru, en = (list(descriptions.get(name) or []) + ["", ""])[:2]
            items.append({"name": str(name), "version": str(e.get("version") or ""), "source": e["source"],
                          "description_ru": ru, "description_en": en or ru,
                          "repo_label": str(site.get("label") or e["source"]), "repo_url": str(site.get("url") or "")})
    return items


def extra_values(app, field):
    """One value per extra patch source of the app (not per patch): its bundle
    version, or its repo as a link ("site" in sources/<extra>.json)."""
    out, seen = [], set()
    for x in app.get("extras") or []:
        if x["source"] in seen:
            continue
        seen.add(x["source"])
        if field == "version" and x["version"]:
            out.append(x["version"])
        elif field == "repo" and x.get("repo_label"):
            out.append(f'<a href="{esc(x["repo_url"])}" rel="noopener">{esc(x["repo_label"])}</a>'
                       if x.get("repo_url") else esc(x["repo_label"]))
    return out


def patch_details(data, pkg, on_names, off_names, applied=None):
    """[{name, description, on, skipped}] for an app from a patch list: patches
    made for its package and universal patches (any package), on by default
    unless "use"/"default" is false; "+" and "-" lines of
    patches/<app>-<source>.txt win. With the names the build applied
    (src/applied_patches.py), a patch that is on but was not applied is skipped."""
    patches = data.get("patches") if isinstance(data, dict) else data
    on_set, off_set = {n.lower() for n in on_names}, {n.lower() for n in off_names}
    out, seen = [], set()
    for p in patches if isinstance(patches, list) else []:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        name = str(p["name"])
        low = name.lower()
        compat = _compatible(p, pkg)
        if compat is False or low in seen:
            continue
        # A universal patch is opt-in: on only when the patch file enables it.
        default = compat is not None and p.get("use", p.get("default", True)) is not False
        out.append({"name": name, "description": str(p.get("description") or "").strip(),
                    "on": low in on_set or (default and low not in off_set)})
        seen.add(low)
    for n in on_names:
        if n.lower() not in seen:
            out.append({"name": n, "description": "", "on": True})
    done = None if applied is None else {n.lower() for n in applied}
    for p in out:
        if done is not None and p["name"].lower() in done:
            p["on"] = True  # the build applied it, whatever the defaults say
        p["skipped"] = bool(done is not None and p["on"] and p["name"].lower() not in done)
    return sorted(out, key=lambda x: x["name"].lower())


def patch_repo(source):
    """GitHub repo of the patches for a source (sources/<source>.json)."""
    path = source_file(source)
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

def human_size(n, en=False):
    if not n:
        return ""
    units = ("B", "KB", "MB", "GB") if en else ("Б", "КБ", "МБ", "ГБ")
    for i, unit in enumerate(units):
        if n < 1024 or i == 3:
            out = f"{n:.0f} {unit}" if i < 2 else f"{n:.1f} {unit}"
            return out if en else out.replace(".", ",")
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
    # Icons from earlier deploys (actions/cache): Play is asked again only
    # for a missing icon or one older than ICON_CACHE_DAYS.
    cache_dir = Path(os.path.expanduser(os.environ.get("SITE_ICON_CACHE", ""))) if os.environ.get("SITE_ICON_CACHE") else None
    if cache_dir:
        cache_dir.mkdir(parents=True, exist_ok=True)
    fresh_after = time.time() - ICON_CACHE_DAYS * 86400
    done = {}
    for app in apps:
        if app["meta"].get("icon"):
            continue
        name = app["app"]
        if name not in done:
            done[name] = None
            cached = None
            if cache_dir:
                cached = next((f for f in cache_dir.glob(f"{name}.*")
                               if f.stat().st_mtime > fresh_after and _is_image(f.read_bytes())), None)
            if cached:
                shutil.copyfile(cached, icons_dir / cached.name)
                done[name] = f"assets/icons/{cached.name}"
            pkg = None if cached else original_package(name)
            if pkg:
                try:
                    data = icon_from_play(pkg)
                    if _is_image(data):
                        ext = "webp" if data[:4] == b"RIFF" else "jpg" if data[:3] == b"\xff\xd8\xff" else "png"
                        (icons_dir / f"{name}.{ext}").write_bytes(data)
                        done[name] = f"assets/icons/{name}.{ext}"
                        if cache_dir:
                            for old in cache_dir.glob(f"{name}.*"):
                                old.unlink()
                            (cache_dir / f"{name}.{ext}").write_bytes(data)
                except Exception as e:  # network, 404 (not on Play), parse
                    print(f"icon {name} ({pkg}): {e}", file=sys.stderr)
        app["icon_file"] = done[name]
    print(f"Icons: {sum(1 for v in done.values() if v)} of {len(done)} (Google Play or cache)")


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
            # Obtainium filters the page link, then the key "<hash>-<file name>".
            key = "123456789-" + urllib.parse.unquote(url).rsplit("/", 1)[-1]
            if not reg.search(urllib.parse.unquote(url)) or not reg.search(key):
                raise ValueError(f"APK link {url} does not match apkFilterRegEx {rx}")
    vrx = settings.get("versionExtractionRegEx")
    if vrx:
        for url in found:
            if not re.search(vrx, urllib.parse.unquote(url)):
                raise ValueError(f"APK link {url} does not match versionExtractionRegEx")


# ------------------------------------------------------------------ templates

def head(title, description, depth, title_en=None, description_en=None, canonical_url=None):
    prefix = "../" * depth
    canonical = canonical_url or SITE_URL
    return f"""<!doctype html>
<html lang="ru" data-title-ru="{esc(title)}" data-title-en="{esc(title_en or title)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark light">
<meta name="theme-color" content="#0d1117">
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{esc(canonical)}">
<meta property="og:type" content="website">
<meta property="og:url" content="{esc(canonical)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta name="twitter:card" content="summary">
<link rel="icon" href="{prefix}favicon.svg" type="image/svg+xml">
<link rel="manifest" href="{prefix}manifest.webmanifest">
<title>{esc(title)}</title>
<link rel="stylesheet" href="{prefix}assets/site.css?v={ASSET_VERSION}">
<script>
(function(d){{var h=d.documentElement,t,l;h.classList.add(/Android/i.test(navigator.userAgent)?'is-android':'is-desktop');
try{{t=localStorage.getItem('theme');l=localStorage.getItem('lang')}}catch(e){{}}if(t==='light'||t==='dark')h.dataset.theme=t;
if(l!=='ru'&&l!=='en')l=/^(ru|uk|be|kk)/i.test(navigator.language||'')?'ru':'en';
function lang(v){{h.dataset.lang=v;h.lang=v;d.title=h.getAttribute('data-title-'+v)||d.title;
d.querySelectorAll('[data-i18n]').forEach(function(e){{var m=JSON.parse(e.getAttribute('data-i18n')),k;
for(k in m){{var s=m[k][v==='en'?1:0];if(k==='text')e.textContent=s;else e.setAttribute(k,s)}}}});
d.dispatchEvent(new CustomEvent('langchange'))}}
lang(l);d.addEventListener('DOMContentLoaded',function(){{lang(h.dataset.lang)}});
d.addEventListener('click',function(e){{var a=e.target.closest('a[data-apk]');if(a){{a.href=a.getAttribute('data-apk')+'.apk';return}}
if(e.target.closest('#lang-toggle')){{var n=h.dataset.lang==='en'?'ru':'en';
lang(n);try{{localStorage.setItem('lang',n)}}catch(x){{}}return}}if(!e.target.closest('#theme-toggle'))return;
var cur=h.dataset.theme||(matchMedia('(prefers-color-scheme: light)').matches?'light':'dark'),next=cur==='light'?'dark':'light';
h.dataset.theme=next;try{{localStorage.setItem('theme',next)}}catch(x){{}}}});}})(document);
</script>
</head>
"""


def topbar(depth, back=False, status_html=""):
    prefix = "../" * depth or "./"
    left = (f'<a class="back" href="{prefix}">← {T("Все приложения", "All apps")}</a>' if back
            else f'<a class="brand" href="{prefix}">AutoBuilds</a>')
    return f"""<header class="topbar"><div class="wrap">
 {left}
 <nav><a href="{prefix}#help">{T("Как установить", "How to install")}</a>{status_html}<a class="github-link" href="{REPO_URL}" target="_blank" rel="noopener noreferrer" aria-label="GitHub" title="GitHub"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 .9a11.1 11.1 0 0 0-3.51 21.63c.55.1.76-.24.76-.53v-2.08c-3.1.67-3.76-1.32-3.76-1.32-.5-1.29-1.24-1.63-1.24-1.63-1.01-.69.08-.68.08-.68 1.12.08 1.71 1.15 1.71 1.15 1 .1.77 2.09 3.19 1.58.1-.72.39-1.21.7-1.49-2.47-.28-5.07-1.24-5.07-5.51 0-1.22.44-2.22 1.15-3-.12-.28-.5-1.42.11-2.96 0 0 .94-.3 3.05 1.15a10.6 10.6 0 0 1 5.55 0c2.11-1.45 3.05-1.15 3.05-1.15.61 1.54.23 2.68.11 2.96.72.78 1.15 1.78 1.15 3 0 4.28-2.6 5.23-5.08 5.5.4.35.75 1.02.75 2.06V22c0 .29.2.63.76.52A11.1 11.1 0 0 0 12 .9Z"/></svg></a>
  <button type="button" class="lang-toggle" id="lang-toggle" {I18N(title=["English", "Русский"], **{"aria-label": ["Switch to English", "Переключить на русский"]})}>{T("EN", "РУ")}</button>
  <button type="button" class="theme-toggle" id="theme-toggle" {I18N(title=["Светлая или тёмная тема", "Light or dark theme"], **{"aria-label": ["Переключить тему", "Toggle theme"]})}>
   <svg class="icon-sun" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4.5"/><path d="M12 1.5v3M12 19.5v3M1.5 12h3M19.5 12h3M4.6 4.6l2.1 2.1M17.3 17.3l2.1 2.1M4.6 19.4l2.1-2.1M17.3 6.7l2.1-2.1"/></svg>
   <svg class="icon-moon" viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11z"/></svg>
  </button></nav>
</div></header>
"""


def footer(depth):
    repo = f'<a href="{REPO_URL}" rel="noopener">ZiTLi/AutoBuilds-APK</a>'
    return f"""<footer class="footer"><div class="wrap">
 {L("Сборки собираются автоматически из " + repo + ".", "Builds are made automatically by " + repo + ".")}
 <a href="https://raw.githubusercontent.com/{REPO}/main/obtainium-apps.json" rel="noopener">{T("JSON для Obtainium", "JSON for Obtainium")}</a>
</div></footer>
"""


_OBT = f'<a href="{OBTAINIUM_URL}/releases/latest" rel="noopener">Obtainium</a>'
_MICROG = '<a href="https://github.com/MorpheApp/MicroG-RE/releases/latest" rel="noopener">MicroG RE</a>'
_HELP_RU = f"""<li><strong>Через Obtainium (рекомендуется).</strong> Установите {_OBT}, откройте этот сайт на телефоне и нажмите «Импорт» у нужного приложения или «Импортировать все». Obtainium сам будет проверять и ставить новые сборки.</li>
  <li><strong>Вручную.</strong> Нажмите «Скачать», откройте APK и разрешите установку из этого источника. Новые версии придётся скачивать так же.</li>
  <li><strong>Вход через Google.</strong> Приложениям Google (YouTube, YouTube Music, Google Фото) для входа в аккаунт нужен {_MICROG}.</li>
  <li><strong>Если установка не идёт.</strong> Удалите оригинальное приложение с тем же именем пакета или прошлую сборку с другой подписью, затем установите снова.</li>"""
_HELP_EN = f"""<li><strong>With Obtainium (recommended).</strong> Install {_OBT}, open this site on your phone and tap “Import” next to an app or “Import all”. Obtainium will check for and install new builds by itself.</li>
  <li><strong>Manually.</strong> Tap “Download”, open the APK and allow installs from this source. New versions have to be downloaded the same way.</li>
  <li><strong>Google sign-in.</strong> Google apps (YouTube, YouTube Music, Google Photos) need {_MICROG} to sign in to your account.</li>
  <li><strong>If the install fails.</strong> Uninstall the original app with the same package name, or an earlier build with a different signature, then install again.</li>"""
_HELP_TITLE = T("Как установить и получать обновления", "How to install and get updates")
HELP_HTML = f"""<details class="help" id="help">
 <summary><h2>{_HELP_TITLE}</h2></summary>
 {LB(_HELP_RU, _HELP_EN, tag="ol")}
</details>
"""


ARCHES = ("arm64-v8a", "armeabi-v7a", "x86_64", "x86", "universal")


def history_apk_link(url, several, release_url):
    """Download button for an older APK. Obtainium takes every <a href> ending
    in .apk from the raw page, so the href points to the release page and the
    APK address sits in data-apk without its ".apk"; the head script completes
    it on click. Without scripts the button opens the release page."""
    base = url[:-4] if url.lower().endswith(".apk") else url
    arch = next((a for a in ARCHES if a in url.rsplit("/", 1)[-1]), "") if several else ""
    return (f'<a class="btn btn-sm btn-download" data-apk="{esc(base)}" href="{esc(release_url)}" rel="noopener">'
            f'{T("Скачать APK", "Download APK")}{" (" + esc(arch) + ")" if arch else ""}</a>')


def repeat_note(same_patches, older):
    """Text in place of a changelog that repeats the one of the older version."""
    ver = esc(older["name"])
    if same_patches:
        return (f'<p class="muted">{T("Без изменений в патчах: обновилось только приложение.", "No patch changes: only the app was updated.")}</p>')
    return (f'<p class="muted">{L("Без изменений: описание совпадает с версией " + ver + ".", "No changes: the notes are the same as in " + ver + ".")}</p>')


def channel_badge(channel: str) -> str:
    """Badge of a publication channel: "Release" or "Pre"."""
    if channel_id(channel) == "prerelease":
        return '<span class="badge prerelease">Pre</span>'
    return '<span class="badge release">Release</span>'


def prerelease_badge(channel: str) -> str:
    """" Pre" badge after a name; nothing for the Release channel."""
    return " " + channel_badge("prerelease") if channel_id(channel) == "prerelease" else ""


def app_page(app, status_html=""):
    title = app["title"]
    desc_ru, desc_en = app["desc_ru"], app["desc_en"]
    badge = channel_badge(app["channel"])
    dl_links = "\n".join(
        f'  <a class="btn btn-download dl" href="{esc(a["url"])}">{T("Скачать APK", "Download APK")}'
        f'{" (" + esc(a["arch"]) + ")" if len(app["apks"]) > 1 and a["arch"] != "universal" else ""}'
        f'{"<span class=" + chr(34) + "btn-note" + chr(34) + "> · " + T(a["size"], a.get("size_en")) + "</span>" if a.get("size") else ""}</a>'
        for a in app["apks"])
    facts = [(("Версия приложения", "App version"), esc(app["app_version"])),
             # Our patches applied on top (the updater) follow the source's on a line of their own.
             (("Версия патчей", "Patch version"), "<br>".join(
                 [esc(app["patch_version"])] + [esc(v) for v in extra_values(app, "version")])),
             (("Пакет", "Package"), f'<code>{esc(app["package_id"])}</code>'),
             (("Патчи", "Patches"), "<br>".join(
                 [f'<a href="https://github.com/{esc(app["patch_repo"])}" rel="noopener">{esc(app["patch_repo"])}</a>'
                  if app["patch_repo"] else esc(app["source"])] + extra_values(app, "repo"))),

             (("Архитектура", "Architecture"), ", ".join(esc(a["arch"]) for a in app["apks"])),
             (("Размер", "Size"), " / ".join(T(a["size"], a.get("size_en")) for a in app["apks"] if a.get("size"))),
             (("Опубликовано", "Published"), esc(app["date"])),
             (("Канал", "Channel"), badge),
             (("Релиз", "Release"), f'<a href="{esc(app["release_url"])}" rel="noopener">{esc(app["release_tag"])}</a>'),
             (("Предыдущая версия", "Previous version"),
              (f'<a href="{esc(app["history"][0]["url"])}" rel="noopener">{esc(app["history"][0]["name"])}</a>'
               f'{" · " + esc(app["history"][0]["date"]) if app["history"][0]["date"] else ""}') if app["history"] else "")]
    facts_html = "\n".join(f"  <dt>{T(*k)}</dt><dd>{v}</dd>" for k, v in facts if v)
    changes = ""
    if app["changes"]:
        body = (repeat_note(app["changes_same_patches"], app["history"][0]) if app.get("changes_repeat")
                else LB(render_markdown(app["changes_ru"]), render_markdown(app["changes_en"]), cls="md"))
        changes = (f'<section class="card"><details><summary><h2>{T("Что нового", "What’s new")}</h2>'
                   f'<span class="muted">{T("патчи", "patches")} {esc(app["patch_version"])}</span></summary>'
                   f'{body}</details></section>')
    patches = ""
    details = app.get("patch_details")
    extras = app.get("extras") or []

    def extra_item(x, detailed=True):
        """Our patch (the updater): first in the list of enabled patches."""
        desc = (f'<span class="muted">{T(x["description_ru"], x["description_en"])}</span>'
                if detailed and x["description_ru"] else "")
        ver = f' <span class="muted-inline">{esc(x["version"])}</span>' if x["version"] else ""
        name = f'<b>{esc(x["name"])}</b>' if detailed else esc(x["name"])
        return f'<li class="ours">{name}{ver} <span class="badge ours">AutoBuilds</span>{desc}</li>'
    extras_html = "".join(extra_item(x) for x in extras)
    if details:
        def item(p):
            d_ru, d_en = p.get("description_ru") or p["description"], p.get("description_en") or p["description"]
            desc = f'<span class="muted">{T(d_ru, d_en)}</span>' if p["description"] else ""
            return f'<li><b>{esc(p["name"])}</b>{desc}</li>'
        on = [p for p in details if p["on"] and not p.get("skipped")]
        skipped = [p for p in details if p.get("skipped")]
        off = [p for p in details if not p["on"]]
        count = L(f"включено {len(on) + len(extras)}" + (f", пропущено {len(skipped)}" if skipped else "")
                  + (f", выключено {len(off)}" if off else ""),
                  f"{len(on) + len(extras)} on" + (f", {len(skipped)} skipped" if skipped else "")
                  + (f", {len(off)} off" if off else ""))
        skipped_html = ""
        if skipped:
            note = T("Включены, но в эту сборку не попали: не подошли к версии приложения или не применились.",
                     "On, but not in this build: they did not fit this app version or failed to apply.")
            skipped_html = (f'<h3>{T("Пропущены", "Skipped")}</h3><p class="muted patches-note">{note}</p>'
                            f'<ul class="patches skipped detailed">{"".join(item(p) for p in skipped)}</ul>')
        patches = (f'<section class="card"><details{" open" if len(details) <= 40 else ""}><summary><h2>{T("Патчи", "Patches")}</h2>'
                   f'<span class="muted">{count}</span></summary>'
                   f'<ul class="patches on detailed">{extras_html}{"".join(item(p) for p in on)}</ul>'
                   + skipped_html
                   + (f'<h3>{T("Выключены", "Off")}</h3><ul class="patches off detailed">{"".join(item(p) for p in off)}</ul>' if off else "")
                   + '</details></section>')
    elif app["patches_on"] or app["patches_off"] or extras:
        on = "".join(f"<li>{esc(p)}</li>" for p in app["patches_on"])
        off = "".join(f"<li>{esc(p)}</li>" for p in app["patches_off"])
        n_on, n_off = len(app["patches_on"]) + len(extras), len(app["patches_off"])
        count = L(f"включено {n_on}" + (f", выключено {n_off}" if n_off else ""),
                  f"{n_on} on" + (f", {n_off} off" if n_off else ""))
        patches = (f'<section class="card"><details><summary><h2>{T("Патчи", "Patches")}</h2><span class="muted">{count}</span></summary>'
                   f'<ul class="patches on">{"".join(extra_item(x, False) for x in extras)}{on}</ul>'
                   + (f'<h3>{T("Выключены", "Off")}</h3><ul class="patches off">{off}</ul>' if off else "")
                   + '</details></section>')
    history = ""
    if app["history"]:
        rows = []
        for i, h in enumerate(app["history"]):
            older = app["history"][i + 1] if i + 1 < len(app["history"]) else None
            if h.get("repeat") and older:
                note = repeat_note(h.get("same_patches"), older)
            elif h["changes"]:
                note = LB(render_markdown(h["changes_ru"]), render_markdown(h["changes_en"]), cls="md")
            else:
                note = f'<p class="muted">{T("Описания изменений нет.", "No changelog.")}</p>'
            rows.append(
                f'<li><details><summary><span class="h-name">{esc(h["name"])}</span>'
                f'<span class="muted">{esc(h["date"])}</span>{prerelease_badge(h["channel"])}</summary>'
                f'{note}<p class="h-link">{"".join(history_apk_link(u, len(h.get("apks") or []) > 1, h["url"]) for u in h.get("apks") or [])}'
                f'<a class="btn btn-sm" href="{esc(h["url"])}" rel="noopener">{T("Страница релиза", "Release page")}</a></p>'
                f'</details></li>')
        history = (f'<section class="card"><details><summary><h2>{T("История версий", "Version history")}</h2>'
                   f'<span class="muted">{len(app["history"])}</span></summary>'
                   f'<ul class="history">{"".join(rows)}</ul></details></section>')
    return (head(f"{title} — AutoBuilds", desc_ru, 1, description_en=desc_en,
                 canonical_url=app["page_url"]) + "<body>\n" + topbar(1, back=True, status_html=status_html) + f"""<main class="wrap app-page">
<section class="hero">
 {avatar(app['label'], icon_src(app, 1))}
 <div class="hero-text">
  <h1>{esc(app['label'])} <span class="source">{esc(app['source'])}</span></h1>
  <p class="meta">{badge} APK {esc(app['app_version'])} · {T("Патч", "Patch")} {esc(app['patch_version'])}{' · ' + esc(app['date']) if app['date'] else ''}</p>
 </div>
</section>
<div class="actions">
{dl_links}
  <a class="btn btn-import" href="{esc(app['import_url'])}">{T("Импорт в Obtainium", "Import to Obtainium")}</a>
</div>
<p class="hint only-desktop">{T("Импорт открывает Obtainium, поэтому нажмите его на телефоне. На компьютере удобнее скачать APK.",
                              "Import opens Obtainium, so tap it on your phone. On a computer, download the APK instead.")}</p>
<section class="card"><h2>{T("Описание", "Description")}</h2>{LB(esc(desc_ru), esc(desc_en), tag="p")}</section>
<section class="card"><div class="card-head"><h2>{T("Подробности", "Details")}</h2>{report_link(app)}</div><dl class="facts">
{facts_html}
</dl></section>
{changes}
{patches}
{history}
</main>
""" + footer(1) + "</body>\n</html>\n")


def index_page(apps, categories, categories_en=None, failures=None, status_html=""):
    categories_en = categories_en or {}
    sources = sorted({a["source"] for a in apps})
    cats = [c for c in categories if any(a["category"] == c for a in apps)]
    cats += sorted({a["category"] for a in apps} - set(cats))
    cards = []
    for a in apps:
        apk = a["apks"][0] if len(a["apks"]) == 1 else None
        dl_href = apk["url"] if apk else f"feed/{a['slug']}.html"
        size = T(apk["size"], apk.get("size_en")) if apk and apk.get("size") else ""
        cards.append(f"""<article class="app-card" data-name="{esc((a['label'] + ' ' + a['source'] + ' ' + a['package_id']).lower())}"
  data-channel="{a['channel']}" data-source="{esc(a['source'])}" data-category="{esc(a['category'])}" data-date="{esc(a['published_at'])}" data-id="{esc(a['package_id'])}">
 <label class="pick" {I18N(title=["Выбрать для импорта", "Select for import"])}><input type="checkbox" value="{esc(a['package_id'])}" {I18N(**{"aria-label": ["Выбрать " + a['label'], "Select " + a['label']]})}></label>
 <a class="card-main" href="feed/{esc(a['slug'])}.html">
  {avatar(a['label'], icon_src(a, 0))}
  <span class="card-text">
   <span class="card-title"><span class="name">{esc(a['label'])}</span> <span class="src">{esc(a['source'])}</span>{prerelease_badge(a['channel'])}</span>
   <span class="card-meta">APK {esc(a['app_version'])} · {T("патч", "patch")} {esc(a['patch_version'])}</span>
   <span class="card-meta">{esc(a['date'])}{(' · ' + size) if size else ''}</span>
   <span class="card-desc">{T(a['desc_ru'] if a['meta'].get('description') else a['category'], a['desc_en'] if a['meta'].get('description') else a['category_en'])}</span>
  </span>
 </a>
 <div class="card-actions">
  <a class="btn btn-sm btn-download" href="{esc(dl_href)}">{T("Скачать", "Download")}</a>
  <a class="btn btn-sm btn-import" href="{esc(a['import_url'])}">{T("Импорт", "Import")}</a>
 </div>
</article>""")
    entries = json.dumps([a["entry"] for a in apps], ensure_ascii=False).replace("</", "<\\/")
    src_opts = "".join(f'<option value="{esc(s)}">{esc(s)}</option>' for s in sources)
    cat_chips = "".join(f'<button type="button" class="chip" data-category="{esc(c)}" aria-pressed="false">{T(c, categories_en.get(c, c))}</button>' for c in cats)
    obt = f'<a href="{OBTAINIUM_URL}" rel="noopener">Obtainium</a>'
    return (head("AutoBuilds — пропатченные приложения для Android",
                 "Каталог пропатченных APK: скачивание и импорт в Obtainium.", 0,
                 title_en="AutoBuilds — patched Android apps",
                 description_en="Catalog of patched APKs: download or import into Obtainium.",
                 canonical_url=SITE_URL)
            + "<body>\n" + topbar(0, status_html=status_html) + f"""<main class="wrap">
<section class="intro">
 <h1>{T("Пропатченные приложения", "Patched apps")}</h1>
 <p>{L(f"Свежие сборки на патчах Morphe и ReVanced, новые сверху. Скачайте APK или импортируйте в {obt}, чтобы обновления приходили сами.",
       f"Fresh builds with Morphe and ReVanced patches, newest first. Download the APK or import it into {obt} to get updates automatically.")}</p>
</section>
<section class="toolbar" {I18N(**{"aria-label": ["Поиск и фильтры", "Search and filters"]})}>
 <input type="search" id="q" placeholder="Поиск по названию, источнику или пакету" {I18N(placeholder=["Поиск по названию, источнику или пакету", "Search by name, source or package"], **{"aria-label": ["Поиск", "Search"]})}>
 <div class="filters">
  <div class="seg" role="group" {I18N(**{"aria-label": ["Канал", "Channel"]})}>
   <button type="button" class="seg-btn active" data-channel="">{T("Все", "All")}</button>
   <button type="button" class="seg-btn" data-channel="release">Release</button>
   <button type="button" class="seg-btn" data-channel="prerelease">Pre</button>
  </div>
  <select id="source" {I18N(**{"aria-label": ["Источник патчей", "Patch source"]})}><option value="" {I18N(text=["Источники", "All sources"])}>Источники</option>{src_opts}</select>
  <select id="sort" {I18N(**{"aria-label": ["Сортировка", "Sort"]})}><option value="date" {I18N(text=["Новые", "Newest first"])}>Новые</option><option value="name" {I18N(text=["По имени", "By name"])}>По имени</option></select>
 </div>
 <div class="chips" role="group" {I18N(**{"aria-label": ["Категория", "Category"]})}><button type="button" class="chip active" data-category="" aria-pressed="true">{T("Все категории", "All categories")}</button>{cat_chips}</div>
</section>
<section class="bulk" id="bulk">
 <span id="count" class="muted">{T(f"Приложений: {len(apps)}", f"Apps: {len(apps)}")}</span>
 <span class="bulk-actions">
  <button type="button" class="btn btn-sm" id="select-toggle" aria-pressed="false">{T("Выбрать", "Select")}</button>
  <button type="button" class="btn btn-sm only-selecting" id="select-all">{T("Выбрать все", "Select all")}</button>
  <button type="button" class="btn btn-sm btn-download-all only-selecting" id="bulk-download" disabled>{T("Скачать выбранное", "Download selected")}</button>
  <a class="btn btn-sm btn-import" id="bulk-import" href="#">{T("Импортировать все", "Import all")}</a>
 </span>
</section>
<section class="grid" id="grid">
{chr(10).join(cards)}
</section>
<p class="empty" id="empty" hidden>{T("Ничего не найдено. Измените поиск или фильтры.", "Nothing found. Change the search or filters.")}</p>
{HELP_HTML}
</main>
<script type="application/json" id="apps-data">{entries}</script>
<script src="assets/site.js?v={ASSET_VERSION}" defer></script>
""" + footer(0) + "</body>\n</html>\n")



# ------------------------------------------------------------- build errors

TRIGGERS = {"schedule": ("Плановая ежедневная сборка", "Scheduled daily build"),
            "workflow_dispatch": ("Ручной запуск", "Started by hand"),
            "workflow_run": ("Запуск после другой сборки", "Started after another workflow")}


def queue_reason(code):
    """(ru, en) for a planner reason code from build-failures.json "reasons"."""
    code = str(code)
    m = re.match(r"app-version:\s*'?(.*?)'?\s*->\s*'?(.*?)'?$", code)
    if m:
        return (f"новая версия приложения {m.group(2)}", f"new app version {m.group(2)}")
    m = re.match(r"newer-compatible-version-pending:\s*(.+)$", code)
    if m:
        return (f"есть более новая совместимая версия {m.group(1)}", f"a newer compatible version {m.group(1)} is pending")
    m = re.match(r"patches-behind-release:\s*(.+?)\s*<\s*(.+)$", code)
    if m:
        return (f"в релизе патчи {m.group(1)}, а есть {m.group(2)}",
                f"the release has patches {m.group(1)}, {m.group(2)} is out")
    fixed = {"patch-source-updated": ("вышли новые патчи", "new patches were released"),
             "new-entry": ("новое приложение в сборке", "new app in the build"),
             "force-rebuild": ("принудительная пересборка", "forced rebuild")}
    if code in fixed:
        return fixed[code]
    if code.startswith("full-rebuild"):
        return ("полная пересборка", "full rebuild")
    return (code, code)


def load_failures(apps):
    """Failed builds, newest first: build-failures.json (journal written by the
    autobuild) or, until it exists, the remembered pairs in failed-pairs.json."""
    labels = {(a["app"], a["source"]): a["label"] for a in apps}
    raw = load_json(ROOT / "build-failures.json", None) if (ROOT / "build-failures.json").is_file() else None
    entries = []
    if isinstance(raw, list):
        entries = [dict(e) for e in raw if isinstance(e, dict) and e.get("app")]
    else:
        for key, items in (load_json(ROOT / "failed-pairs.json", {}) or {}).items():
            app, source, channel = (key.split("|") + ["", "", ""])[:3]
            for i in items if isinstance(items, list) else []:
                entries.append({"app": app, "source": source, "channel": channel, "kind": "patch",
                                "app_version": i.get("app_version"), "patch_version": i.get("patch_version"),
                                "error": i.get("reason", ""), "at": i.get("failed_at", ""), "remembered": True})
    for e in entries:
        e["channel"] = channel_id(e.get("channel") or "release")
        e["label"] = labels.get((e["app"], e.get("source", "")), get_app_label(e["app"]))
        if not e.get("failed_patches"):
            e["failed_patches"] = re.findall(r"Failed:\s*([^;\n]+?)\s*(?=;|$|Failed:)", str(e.get("error") or ""))
    entries.sort(key=lambda e: str(e.get("at") or ""), reverse=True)
    return entries


def group_failures(failures):
    """One build attempt = one group: the same app version tried with several
    patch releases in one run (or within the same minute) is shown once."""
    groups = {}
    for e in failures:
        key = (e["app"], e.get("source"), e.get("channel"), str(e.get("app_version") or ""),
               e.get("run_number") or str(e.get("at") or "")[:16], e.get("kind") or "patch")
        groups.setdefault(key, []).append(e)
    return list(groups.values())


def failure_reason(e):
    """(ru, en) plain-language reason of one failed build."""
    err = str(e.get("error") or "")
    patches = e.get("failed_patches") or []
    kind = e.get("kind") or "patch"
    if kind == "download":
        return ("Не удалось скачать APK этой версии ни с одного зеркала. Завтра сборка попробует снова.",
                "The APK of this version could not be downloaded from any mirror. The next build tries again.")
    if kind == "publish":
        return ("Сборка получилась, но не опубликовалась в релиз (ошибка GitHub). Следующий запуск попробует снова.",
                "The build worked but could not be published to its release (GitHub error). The next run tries again.")
    if patches:
        if re.search(r"fingerprint", err, re.I):
            extra = (" Патч не нашёл нужное место в коде этой версии (fingerprint).",
                     " The patch could not find its place in this version's code (fingerprint).")
        elif re.search(r"exception|dependency", err, re.I):
            extra = (" Упал патч, от которого он зависит.", " A patch it depends on failed.")
        else:
            extra = (" Обычно это значит, что автор ещё не обновил патч под эту версию приложения.",
                     " Usually the patch author has not updated it for this app version yet.")
        names = ", ".join(f"«{p}»" for p in patches)
        names_en = ", ".join(f"“{p}”" for p in patches)
        one = len(patches) == 1
        return ((f"Не применился патч {names}." if one else f"Не применились патчи: {names}.") + extra[0],
                (f"Patch {names_en} could not be applied." if one else f"Patches {names_en} could not be applied.") + extra[1])
    if re.search(r"fingerprint", err, re.I):
        return ("Патч не нашёл нужное место в коде этой версии приложения (fingerprint).",
                "A patch could not find its place in this app version's code (fingerprint).")
    if re.search(r"0 patches|no patches", err, re.I):
        return ("Ни один патч не подошёл к этой версии приложения.", "No patch fits this app version.")
    return ("Сборка не удалась, подробности ниже.", "The build failed, details below.")


def app_key(a):
    return f"{a['app']}|{a['source']}|{a['channel']}"


def app_failures(a, failures):
    """Failed builds of one app (same app, source and channel), newest first."""
    return [e for e in failures if e["app"] == a["app"] and str(e.get("source") or "") == a["source"]
            and (e.get("channel") or a["channel"]) == a["channel"]]


def app_health(a, report, failures):
    """"ok", "bad" or "none" (no data yet) for the app's current state.

    Bad: its last build failed, a failure came after its last check or
    publication, or the published build is not on the newest versions. Old
    failures followed by a good build are history, not a problem."""
    r = report.get(app_key(a)) or {}
    fails = app_failures(a, failures)
    last_ok = max(str(r.get("at") or ""), str(a.get("published_at") or ""))
    if r.get("status") == "failed" or r.get("behind"):
        return "bad"
    if fails and str(fails[0].get("at") or "") > last_ok:
        return "bad"
    return "ok" if r or a.get("published_at") else "none"


def report_link(app):
    """«Отчёт о сборках» in the app's details: green when all is well, red when not."""
    state = app.get("health") or "none"
    mark = {"ok": "✓ ", "bad": "⚠ "}.get(state, "")
    return (f'<a class="report-link {state}" href="../errors.html#{esc(app["slug"])}">'
            f'{mark}{T("Отчёт о сборках", "Build report")}</a>')


def build_status(apps, depth=0):
    """Compact site-wide build status for the sticky navigation."""
    bad = [a for a in apps if a.get("health") == "bad"]
    href = ("../" * depth) + "errors.html"
    if not bad:
        return f'<a class="build-status ok" href="{href}">✓ {T("Сборки ОК", "Builds OK")}</a>'
    return (f'<a class="build-status bad" href="{href}">⚠ {T("Сбои", "Issues")}: '
            f'{len(bad)}</a>')


def fmt_datetime(iso):
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(KYIV)
    except ValueError:
        return ""
    return dt.strftime("%d.%m.%Y %H:%M")


def failure_cards(failures, in_app=False):
    """One card per failed build attempt; in_app: inside an app's report item,
    so the heading names the app version instead of the app."""
    rows = []
    for group in group_failures(failures):
        e = group[0]
        trig = TRIGGERS.get(e.get("trigger") or "")
        why = [queue_reason(c) for c in dict.fromkeys(e.get("reasons") or [])]
        trigger = " · ".join(x for x in [T(*trig) if trig else "", T("принудительно", "forced") if e.get("force") else "",
                                         L(esc(", ".join(r for r, _ in why)), esc(", ".join(en for _, en in why))) if why else ""] if x)
        run = (f'<a href="{esc(e["run_url"])}" rel="noopener">#{esc(str(e.get("run_number") or ""))}</a>'
               if e.get("run_url") else (f'#{esc(str(e["run_number"]))}' if e.get("run_number") else ""))
        # Reasons: the same reason for several patch releases is told once.
        reasons, seen = [], {}
        for x in group:
            r = failure_reason(x)
            if r not in seen:
                seen[r] = []
                reasons.append(r)
            seen[r].append(str(x.get("patch_version") or ""))
        multi = len(group) > 1
        reason_html = "".join(
            f'<p class="reason">{T(ru, en)}'
            + (f' <span class="muted">({T("патчи", "patches")} {esc(", ".join(v for v in seen[(ru, en)] if v))})</span>' if multi else "")
            + '</p>' for ru, en in reasons)
        versions = [str(x.get("patch_version") or "") for x in group if x.get("patch_version")]
        patch_cell = esc(versions[0]) if len(versions) == 1 else (
            L(f"перепробовано {len(versions)}: {esc(versions[0])} … {esc(versions[-1])}", f"{len(versions)} tried: {esc(versions[0])} … {esc(versions[-1])}") if versions else "")
        facts = [(("Версия приложения", "App version"), esc(str(e.get("app_version") or ""))),
                 (("Версия патчей", "Patch version"), patch_cell),
                 (("Запуск", "Run"), run), (("Причина запуска", "Why it ran"), trigger),
                 (("Инструмент", "Tool"), esc(str(e.get("cli") or "")))]
        dl = "".join(f"<dt>{T(*k)}</dt><dd>{v}</dd>" for k, v in facts if v)
        memo = (f'<p class="muted">{T("Эти пары запомнены и больше не пробуются, пока не выйдет новая версия приложения или патчей (или до принудительной сборки).", "These pairs are remembered and not tried again until a new app or patch version comes out (or a forced build).")}</p>'
                if any(x.get("remembered") for x in group) else "")
        errors = list(dict.fromkeys(str(x["error"]) for x in group if x.get("error")))
        tech = (f'<details class="tech"><summary>{T("Техническая ошибка", "Technical error")}</summary><pre>{esc(chr(10).join(errors))}</pre></details>'
                if errors else "")
        dev = prerelease_badge(e.get("channel") or "release")
        heading = (f"<h4>APK {esc(str(e.get('app_version') or '?'))}</h4>" if in_app else
                   f"<h2>{esc(e['label'])} <span class=\"source\">{esc(e.get('source', ''))}</span>{dev}</h2>")
        rows.append(f"""<article class="card error-card">
 <div class="error-head">{heading}<span class="muted">{esc(fmt_datetime(e.get('at')))}</span></div>
 {reason_html}
 <dl class="facts">{dl}</dl>
 {memo}{tech}
</article>""")
    return rows


def run_info(e):
    """(run link, trigger text) of a report or failure entry."""
    trig = TRIGGERS.get(e.get("trigger") or "")
    why = [queue_reason(c) for c in dict.fromkeys(e.get("reasons") or [])]
    trigger = " · ".join(x for x in [T(*trig) if trig else "", T("принудительно", "forced") if e.get("force") else "",
                                     L(esc(", ".join(r for r, _ in why)), esc(", ".join(en for _, en in why))) if why else ""] if x)
    run = (f'<a href="{esc(e["run_url"])}" rel="noopener">#{esc(str(e.get("run_number") or ""))}</a>'
           if e.get("run_url") else (f'#{esc(str(e["run_number"]))}' if e.get("run_number") else ""))
    return run, trigger


BUILD_RESULTS = {
    "published": ("Опубликована", "Published"),
    "skipped": ("Без изменений", "No changes"),
    "failed": ("Ошибка", "Failed"),
}
FEED_DAYS = 0        # days shown open in the feed (0: always collapsed)
FEED_MAX_DAYS = 30   # days kept in the feed at all


def _feed_identity(app, source, channel):
    return (str(app or ""), str(source or ""), channel_id(channel or "release"))


def _seconds(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _entry_versions(entry):
    """The version fields of a build report entry that the feed shows."""
    return {"previous": entry.get("previous"), "used": entry.get("used") or {},
            "newest": entry.get("newest") or {}, "behind": entry.get("behind") or []}


VERSION_PARTS = (("app", ("APK", "APK"), "app_version"), ("patch", ("Патчи", "Patches"), "patch_version"),
                 ("cli", ("Инструмент", "Tool"), "cli"))


def version_rows(ev):
    """[(kind, (ru, en), html)] per part of a feed event: kind is "up" (changed),
    "behind" (stayed, a newer one exists) or "same". [] when the entry has no
    "previous" (older history): the feed then shows the plain version line."""
    previous, used = ev.get("previous"), ev.get("used") or {}
    if previous is None:
        return []
    behind = {b.get("part"): b for b in ev.get("behind") or []}
    rows = []
    for part, label, key in VERSION_PARTS:
        before, now, b = previous.get(key) or "", used.get(key) or "", behind.get(part)
        if b:
            text = (f'{esc(b.get("used") or now or "?")} <span class="vr-newest">→ {esc(b.get("newest") or "?")}</span>'
                    f'<span class="vr-why">{L(*behind_reason(b))}</span>')
            rows.append(("behind", label, text))
        elif before and now and before != now:
            rows.append(("up", label, f'{esc(before)} <span class="vr-new">→ {esc(now)}</span>'))
        elif now and not before:
            rows.append(("up", label, f'<span class="vr-new">{T("новая", "new")} {esc(now)}</span>'))
        elif now and part != "cli":
            rows.append(("same", label, f'{esc(now)} <span class="muted">({T("без изменений", "unchanged")})</span>'))
    return rows


def build_events(apps, history=(), failures=()):
    """The build feed: real events, newest first.

    - published: every release of a catalog app (the current one and its
      history), with the run that made it when the build report knows it;
    - failed: one per failed build attempt from the failure journal, plus
      failed report entries the journal does not have (e.g. publishing failed);
    - skipped: report entries of runs that found nothing new to build."""
    by_key = {_feed_identity(a["app"], a["source"], a["channel"]): a for a in apps}
    events, releases = [], {}

    def release_event(a, at, app_version, patch_version, url, name, channel):
        ev = {"status": "published", "at": str(at or ""), "app": a, "label": a["label"],
              "source": a["source"], "channel": channel_id(channel or a["channel"]),
              "app_version": str(app_version or ""), "patch_version": str(patch_version or ""),
              "url": url, "name": name}
        events.append(ev)
        releases.setdefault((a["app"], a["source"], ev["app_version"], ev["patch_version"]), []).append(ev)

    for a in apps:
        if a.get("published_at"):
            release_event(a, a["published_at"], a.get("app_version"), a.get("patch_version"),
                          a.get("release_url"), a.get("release_tag"), a["channel"])
        for h in a.get("history") or []:
            if h.get("at"):
                release_event(a, h["at"], h.get("app_version"), h.get("patch_version"),
                              h.get("url"), h.get("name"), h.get("channel") or a["channel"])

    failed_runs = set()
    for group in group_failures(list(failures)):
        e = group[0]
        key = _feed_identity(e["app"], e.get("source"), e.get("channel"))
        failed_runs.add(key + (str(e.get("run_number") or ""),))
        versions = list(dict.fromkeys(str(x.get("patch_version") or "") for x in group if x.get("patch_version")))
        events.append({"status": "failed", "at": str(e.get("at") or ""), "app": by_key.get(key),
                       "label": e.get("label") or get_app_label(e["app"]), "source": str(e.get("source") or ""),
                       "channel": key[2], "app_version": str(e.get("app_version") or ""),
                       "patch_version": ", ".join(versions), "reason": failure_reason(e),
                       "run_url": e.get("run_url"), "run_number": e.get("run_number")})

    for entry in history:
        key = _feed_identity(entry.get("app"), entry.get("source"), entry.get("channel"))
        status = entry.get("status")
        used = entry.get("used") or {}
        a = by_key.get(key)
        url = None
        if status == "published":
            # The release this run made: same versions, published within a few
            # hours after the run's report entry (a release replaced in place
            # keeps its old date, so the run is then shown on its own).
            same = releases.get((key[0], key[1], str(used.get("app_version") or ""), str(used.get("patch_version") or ""))) or []
            match = next((ev for ev in same if 0 <= _seconds(ev["at"]) - _seconds(entry.get("at")) <= 6 * 3600), None)
            if match is not None:
                match.update(_entry_versions(entry))
                match.setdefault("run_url", entry.get("run_url"))
                match.setdefault("run_number", entry.get("run_number"))
                continue
            if same:
                url = same[0].get("url")
        elif status == "failed":
            if key + (str(entry.get("run_number") or ""),) in failed_runs:
                continue
        elif status != "skipped":
            continue
        reason = None
        if status == "failed":
            behind = entry.get("behind") or []
            reason = behind_reason(behind[0]) if behind else ("Сборка не удалась.", "The build failed.")
        events.append({"status": status, "at": str(entry.get("at") or ""), "app": a,
                       "label": a["label"] if a else get_app_label(key[0]), "source": key[1],
                       "channel": key[2], "app_version": str(used.get("app_version") or ""),
                       "patch_version": str(used.get("patch_version") or ""), "reason": reason,
                       "run_url": entry.get("run_url"), "run_number": entry.get("run_number"),
                       "url": url, **_entry_versions(entry)})
    events.sort(key=lambda ev: ev["at"], reverse=True)
    return events


def _event_title(ev):
    title = (f'{esc(ev["label"])} <span class="source">{esc(ev["source"])}</span>'
             f'{prerelease_badge(ev["channel"])}')
    slug = (ev.get("app") or {}).get("slug")
    return f'<a class="bh-app" href="#{esc(slug)}">{title}</a>' if slug else f'<span class="bh-app">{title}</span>'


def build_history_item(ev):
    status = BUILD_RESULTS.get(ev["status"], ("Результат неизвестен", "Unknown result"))
    try:
        time = datetime.fromisoformat(ev["at"].replace("Z", "+00:00")).astimezone(KYIV).strftime("%H:%M")
    except ValueError:
        time = ""
    rows = version_rows(ev)
    versions = "" if rows else " · ".join(f"{T(ru, en)} {esc(ev[key])}" for ru, en, key in
                                           (("APK", "APK", "app_version"), ("Патчи", "Patches", "patch_version")) if ev.get(key))
    rows_html = ('<ul class="version-rows">' + "".join(
        f'<li class="vr-{kind}"><b>{T(*label)}</b> {text}</li>' for kind, label, text in rows) + "</ul>") if rows else ""
    run, _ = run_info(ev)
    release = (f'<a href="{esc(ev["url"])}" rel="noopener">{T("релиз", "release")}</a>'
               if ev.get("url") else "")
    meta = " · ".join(x for x in (versions, release, run) if x)
    reason = (f'<p class="reason">{T(*ev["reason"])}</p>' if ev.get("reason") else "")
    return (f'<li class="build-history-item {esc(ev["status"])}"><div class="bh-head">'
            f'<span class="build-result {esc(ev["status"])}">{T(*status)}</span>{_event_title(ev)}'
            f'<span class="bh-time">{esc(time)}</span></div>'
            f'<div class="build-history-meta">{meta}</div>{rows_html}{reason}</li>')


def _skipped_versions(ev):
    used = ev.get("used") or {}
    parts = [esc(used[k]) for k in ("app_version", "patch_version") if used.get(k)]
    return f' <span class="muted">{" · ".join(parts)}</span>' if parts else ""


def _day_counts(day_events):
    counts = {k: sum(ev["status"] == k for ev in day_events) for k in BUILD_RESULTS}
    labels = {"published": ("опубликовано", "published"), "failed": ("ошибок", "failed"),
              "skipped": ("без изменений", "no changes")}
    return " · ".join(f'<span class="build-result {k}">{T(*labels[k])}: {counts[k]}</span>'
                      for k in ("published", "failed", "skipped") if counts[k])


def build_feed(events):
    """Feed grouped by day (Kyiv time); checks that found nothing new are one
    line per day instead of a row per app."""
    days = {}
    for ev in events:
        try:
            day = datetime.fromisoformat(ev["at"].replace("Z", "+00:00")).astimezone(KYIV).strftime("%d.%m.%Y")
        except ValueError:
            continue
        days.setdefault(day, []).append(ev)
    blocks = []
    for i, (day, day_events) in enumerate(list(days.items())[:FEED_MAX_DAYS]):
        rows = "".join(build_history_item(ev) for ev in day_events if ev["status"] != "skipped")
        skipped = {}
        for ev in day_events:
            if ev["status"] == "skipped":
                skipped.setdefault(_feed_identity((ev.get("app") or {}).get("app") or ev["label"], ev["source"], ev["channel"]), ev)
        if skipped:
            names = "".join(f'<span class="bh-skip-app">{_event_title(ev)}{_skipped_versions(ev)}</span>'
                            for ev in skipped.values())
            rows += (f'<li class="build-history-item skipped"><div class="bh-head">'
                     f'<span class="build-result skipped">{T("Проверены, новых версий нет", "Checked, nothing new")}</span></div>'
                     f'<div class="build-history-meta bh-skipped">{names}</div></li>')
        opened = " open" if i < FEED_DAYS else ""
        blocks.append(f'<details class="build-day"{opened}><summary><h3>{esc(day)}</h3>'
                      f'<span class="bh-counts">{_day_counts(day_events)}</span></summary>'
                      f'<ol>{rows}</ol></details>')
    return "".join(blocks)


PARTS = {"app": ("приложения", "app"), "patch": ("патчей", "patches"), "cli": ("инструмента", "tool")}


def behind_reason(b):
    """(ru, en) why a part of a build is not the newest one."""
    part_ru, part_en = PARTS.get(b.get("part"), ("", ""))
    used, newest = esc(str(b.get("used") or "?")), esc(str(b.get("newest") or "?"))
    code = b.get("code") or "other"
    patches = b.get("failed_patches") or []
    names = ", ".join(f"«{esc(x)}»" for x in patches)
    names_en = ", ".join(f"“{esc(x)}”" for x in patches)
    head_ru = f"Версия {part_ru} {used}, новейшая {newest}: "
    head_en = f"{part_en.capitalize()} {used}, newest is {newest}: "
    texts = {
        "patch-failed": (f"новейшие патчи не легли на эту версию приложения" + (f", не применился {names}" if names else "") + ".",
                         f"the newest patches failed on this app version" + (f", {names_en} could not be applied" if names else "") + "."),
        "app-not-supported": ("патчи пока не поддерживают более новую версию приложения.",
                              "the patches do not support the newer app version yet."),
        "download-failed": ("более новую версию не удалось скачать ни с одного зеркала.",
                            "the newer version could not be downloaded from any mirror."),
        "pair-remembered": ("эта пара уже падала раньше и повторно не пробуется до выхода новой версии.",
                            "this pair failed before and is not retried until a new version comes out."),
        "tag-latest": ("источник берёт только стабильные релизы патчей, а новейший — предварительный.",
                       "the source only takes stable patch releases and the newest one is a pre-release."),
        "floor": ("новее опубликованной ничего подходящего не нашлось.", "nothing newer than the published one fits."),
    }
    ru, en = texts.get(code, (esc(str(b.get("detail") or "причина не указана")) + ".", esc(str(b.get("detail") or "no reason given")) + "."))
    if code in texts and b.get("detail"):
        ru, en = ru + f" {esc(str(b['detail']))}", en + f" {esc(str(b['detail']))}"
    return head_ru + ru, head_en + en


def load_build_report():
    data = load_json(ROOT / "build-report.json", {}) if (ROOT / "build-report.json").is_file() else {}
    apps = data.get("apps") if isinstance(data, dict) else None
    if not isinstance(apps, dict):
        apps = {}
    # Keys "<app>|<source>|<channel>" written with the old channel names.
    result = {}
    for key, value in apps.items():
        if not isinstance(value, dict):
            continue
        parts = str(key).split("|")
        if len(parts) == 3:
            parts[2] = channel_id(parts[2])
        result["|".join(parts)] = value
    history = data.get("history") if isinstance(data, dict) else []
    history = [dict(entry) for entry in history if isinstance(entry, dict)
               and entry.get("app") and entry.get("source")] if isinstance(history, list) else []
    if not history:
        history = [dict(entry) for entry in apps.values() if isinstance(entry, dict)
                   and entry.get("app") and entry.get("source")]
    for entry in history:
        entry["channel"] = channel_id(entry.get("channel") or "release")
    history.sort(key=lambda entry: str(entry.get("at") or ""), reverse=True)
    return {"apps": result, "history": history}


def load_report():
    return load_build_report()["apps"]


def _ver(used, newest):
    used, newest = str(used or ""), str(newest or "")
    if newest and used and newest != used:
        return f'{esc(used)} <span class="behind">→ {esc(newest)}</span>'
    return esc(used or newest)


def extra_sources(a):
    """[(source, version)] of our patches in the app's release (the updater)."""
    out = {}
    for x in a.get("extras") or []:
        out.setdefault(x["source"], x["version"])
    return list(out.items())


def report_line(a, r):
    used, newest = r.get("used") or {}, r.get("newest") or {}
    cells = [(("APK", "APK"), _ver(used.get("app_version") or a["app_version"], newest.get("app_version"))),
             (("Патчи", "Patches"), _ver(used.get("patch_version") or a["patch_version"], newest.get("patch_version")))]
    cells += [((src, src), esc(ver)) for src, ver in extra_sources(a) if ver]
    cells.append((("Инструмент", "Tool"), _ver(used.get("cli"), newest.get("cli"))))
    store = newest.get("app_version_store")
    if store and store != (newest.get("app_version") or used.get("app_version")):
        cells.append((("В магазине", "In the store"), esc(store)))
    return " · ".join(f'{T(*k)} {v}' for k, v in cells if v)


STATUS = {"published": ("опубликована новая сборка", "a new build was published"),
          "skipped": ("новой сборки не потребовалось", "no new build was needed"),
          "failed": ("сборка не удалась", "the build failed")}


def app_report_item(a, r, failures):
    """One app on the build report: a collapsible card (like the patch list),
    its summary line on top; opened, its last check, good and failed builds."""
    health = a.get("health") or "none"
    behind = r.get("behind") or []
    if health == "bad":
        text = (T("не всё последнее", "not all latest") if behind and r.get("status") != "failed"
                else T("последняя сборка не удалась", "the last build failed"))
        state = f'<span class="state bad">⚠ {text}</span>'
    elif health == "ok":
        state = f'<span class="state ok">✓ {T("всё последнее", "all latest")}</span>'
    else:
        state = f'<span class="muted">{T("нет данных", "no data")}</span>'
    extras = "".join(f' <span class="source">{esc(src)}</span>' for src, _ in extra_sources(a))
    dev = prerelease_badge(a["channel"])
    notes = "".join(f'<li>{L(*behind_reason(b))}</li>' for b in behind)

    last = ""
    if r:
        run, trigger = run_info(r)
        status = STATUS.get(r.get("status") or "")
        facts = [(("Время", "Time"), esc(fmt_datetime(r.get("at")))),
                 (("Итог", "Result"), T(*status) if status else ""),
                 (("Запуск", "Run"), run), (("Причина запуска", "Why it ran"), trigger)]
        last = (f'<h4>{T("Последняя проверка", "Last check")}</h4><dl class="facts">'
                + "".join(f"<dt>{T(*k)}</dt><dd>{v}</dd>" for k, v in facts if v) + "</dl>")

    good = []
    if a.get("release_url"):
        good.append(f'<li><a href="{esc(a["release_url"])}" rel="noopener">{esc(a["release_tag"])}</a>'
                    f' · {esc(a["date"])} <span class="badge release">{T("на сайте", "on the site")}</span></li>')
    good += [f'<li><a href="{esc(h["url"])}" rel="noopener">{esc(h["name"])}</a>'
             f'{" · " + esc(h["date"]) if h["date"] else ""}</li>' for h in a.get("history") or []]
    fails = failure_cards(app_failures(a, failures), in_app=True)
    good_html = (f'<ul class="build-list">{"".join(good)}</ul>' if good
                 else f'<p class="muted">{T("Пока нет.", "None yet.")}</p>')
    fail_html = "".join(fails[:3]) or f'<p class="muted">{T("Неудачных сборок нет.", "No failed builds.")}</p>'
    if len(fails) > 3:
        fail_html += (f'<details class="more-fails"><summary>{T(f"Ещё {len(fails) - 3}", f"{len(fails) - 3} more")}</summary>'
                      f'{"".join(fails[3:])}</details>')
    return f"""<details class="card report-card" id="{esc(a['slug'])}">
 <summary><div class="report-sum">
  <div class="error-head"><h3>{esc(a['label'])} <span class="source">{esc(a['source'])}</span>{extras}{dev}</h3>{state}</div>
  <p class="report-line">{report_line(a, r)}</p>
 </div></summary>
 {'<ul class="behind-list">' + notes + '</ul>' if notes else ''}
 {last}
 <h4>{T("Удачные сборки", "Successful builds")} <span class="muted">{len(good)}</span></h4>{good_html}
 <h4>{T("Неудачные сборки", "Failed builds")} <span class="muted">{len(fails)}</span></h4>{fail_html}
 <p><a href="feed/{esc(a['slug'])}.html">{T("Страница приложения", "App page")} →</a></p>
</details>"""


def errors_page(failures, apps=(), report=None, history=(), status_html=""):
    report = report or {}
    order = {"bad": 0, "ok": 1, "none": 2}
    items = [app_report_item(a, report.get(app_key(a)) or {}, failures)
             for a in sorted(apps, key=lambda a: (order.get(a.get("health"), 2), a["label"].lower(), a["source"]))]
    known = {(a["app"], a["source"]) for a in apps}
    other = failure_cards([e for e in failures if (e["app"], str(e.get("source") or "")) not in known])
    bad = sum(a.get("health") == "bad" for a in apps)
    no_report = "" if report else (f'<p class="muted">{T("Сравнение с новейшими версиями появится после следующей автосборки.", "Comparison with the newest versions appears after the next automatic build.")}</p>')
    feed = build_feed(build_events(apps, history, failures))
    feed_html = feed or f'<p class="muted">{T("История появится после следующих сборок.", "History will appear after the next builds.")}</p>'
    other_html = (f'<details class="card report-card"><summary><div class="report-sum"><div class="error-head"><h3>{T("Приложения не из каталога", "Apps not in the catalog")}</h3>'
                  f'<span class="muted">{len(other)}</span></div></div></summary>{"".join(other)}</details>') if other else ""
    apps_html = "".join(items) or f'<p class="muted">{T("Нет приложений.", "No apps.")}</p>'
    history_section = f"""<section class="report-section build-history">
 <div class="history-switch" role="tablist" {I18N(**{"aria-label": ["Представление отчёта", "Report view"]})}>
  <button type="button" class="history-view-btn active" role="tab" data-history-view="timeline" aria-selected="true">{T("Лента сборок", "Build feed")}</button>
  <button type="button" class="history-view-btn" role="tab" data-history-view="apps" aria-selected="false">{T("По приложениям", "By app")} <span class="count">{len(items)}</span>{f' <span class="count bad">⚠ {bad}</span>' if bad else ""}</button>
 </div>
 <div class="build-history-view" role="tabpanel" data-history-panel="timeline">
  <p class="muted">{T("Публикации и сбои по дням, новые сверху. Нажмите на приложение, чтобы открыть его отчёт.", "Publications and failures by day, newest first. Click an app to open its report.")}</p>
  {feed_html}
 </div>
 <div class="build-history-view" role="tabpanel" data-history-panel="apps" id="apps" hidden>
  <p class="muted">{T("Сначала приложения с проблемами, затем по алфавиту.", "Apps with problems first, then alphabetically.")}</p>
  {apps_html}{other_html}
 </div>
</section>"""
    return (head("Отчёт о сборках — AutoBuilds", "Что опубликовано, что новее и почему сборки не удались.", 0,
                 title_en="Build report — AutoBuilds", description_en="What is published, what is newer and why builds failed.",
                 canonical_url=SITE_URL + "errors.html")
            + "<body>\n" + topbar(0, back=True, status_html=status_html) + f"""<main class="wrap app-page">
<section class="intro">
 <h1>{T("Отчёт о сборках", "Build report")}</h1>
 <p>{T("Лента последних сборок и состояние каждого приложения. Неудачные сборки не трогают опубликованные: на сайте остаётся последняя удачная.",
       "The latest builds and the state of every app. Failed builds do not touch published ones: the site keeps the last good build.")}</p>
 <p class="muted">{T(f"Приложений: {len(items)} · с проблемами: {bad}", f"Apps: {len(items)} · with problems: {bad}")}</p>
 {no_report}
</section>
{history_section}
</main>
<script src="assets/site.js?v={ASSET_VERSION}" defer></script>
""" + footer(0) + "</body>\n</html>\n")


# ----------------------------------------------------------------------- main

def _changes_key(md):
    """Changelog text without what differs between copies of the same notes:
    the "**owner/repo · tag**" line, version/date headings, links, spacing."""
    lines = []
    for line in (md or "").splitlines():
        t = line.strip()
        if not t or re.match(r"^\*\*[^*]+ · [^*]+\*\*$", t):
            continue
        if re.match(r"^#{1,6}\s", t) and re.search(r"\d+\.\d+|\d{4}-\d{2}-\d{2}", t):
            continue
        t = re.sub(r"\]\([^)]*\)", "]", t)
        lines.append(" ".join(t.split()).lower())
    return "\n".join(lines)


def mark_repeats(app):
    """Guard against copied release notes. Versions newest first: the current
    one, then app["history"]. An entry whose changelog is the same as the one
    of the next older version shows "no changes" instead of the copy; the
    oldest occurrence keeps the text. same_patches: the patch version did not
    change (only the app was updated), so the notes are naturally the same."""
    chain = [{"patch_version": app["patch_version"], "changes": app["changes"]}] + app["history"]
    for newer, older in zip(chain, chain[1:]):
        newer["repeat"] = False
        if not newer["changes"] or not older["changes"]:
            continue
        if _changes_key(newer["changes"]) == _changes_key(older["changes"]):
            newer["repeat"] = True
            newer["same_patches"] = bool(newer["patch_version"]) and newer["patch_version"] == older["patch_version"]
    app["changes_repeat"] = chain[0].get("repeat", False)
    app["changes_same_patches"] = chain[0].get("same_patches", False)


def collect(releases):
    entries = load_json(ROOT / "obtainium-apps.json")
    status = {s["id"]: s for s in load_json(ROOT / "obtainium-status.json", [])}
    meta_all = load_json(ROOT / "site" / "meta.json", {})
    meta = {k: v for k, v in meta_all.items() if not k.startswith("_")}
    categories_en = meta_all.get("_categories_en") or {}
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
        # Releases of this app are found by its manifest, named by the public slug.
        manifests = {f"manifest-{slug}.json", f"manifest-dev-{slug}.json"}
        history = []
        for r in sorted(releases, key=lambda r: r.get("published_at") or "", reverse=True):
            if r.get("draft") or r.get("tag_name") == feed.get("release_tag"):
                continue
            if any(str(a.get("name", "")).lower() in manifests for a in r.get("assets", [])):
                h_facts, h_changes = parse_release_body(r.get("body"))
                history.append({"name": r.get("name") or r.get("tag_name"), "url": r.get("html_url") or f"{REPO_URL}/releases/tag/{r.get('tag_name')}",
                                "date": fmt_date(r.get("published_at")), "at": r.get("published_at") or "",
                                "app_version": h_facts.get("Версия приложения", ""), "channel": release_channel(r),
                                "patch_version": h_facts.get("Версия патчей", ""), "changes": h_changes,
                                # Old APKs are offered without a static .apk link (see history_apk_link).
                                "apks": [x.get("browser_download_url") or f"{REPO_URL}/releases/download/{r.get('tag_name')}/{x.get('name')}"
                                         for x in r.get("assets", []) if str(x.get("name", "")).lower().endswith(".apk")],
                                "changes_ru": h_changes, "changes_en": h_changes})
        on, off = read_patches(app, source)
        m = meta_for(meta, app, source)
        label = get_app_label(app)
        category = m.get("category") or "Другое"
        # Navigation apps added through external patch sources belong to Maps.
        if app in ("waze", "osmand"):
            category = "Карты"
        desc = m.get("description") or ""
        apps.append({
            "slug": slug, "page_url": page_url, "entry": entry, "app": app, "source": source,
            "label": label, "title": f"{label} ({source})", "meta": m,
            "category": category,
            "category_en": categories_en.get(category, category),
            # Description in both languages: description / description_en from
            # site/meta.json, the missing one machine translated in translate_apps().
            "desc_src": desc,
            "desc_ru": (desc if lang_of(desc) == "ru" else "") if desc else f"Пропатченная сборка {label} с патчами {source}.",
            "desc_en": m.get("description_en") or ((desc if lang_of(desc) == "en" else "") if desc
                                                   else f"Patched {label} build with {source} patches."),
            "channel": channel_id(feed.get("channel") or st.get("channel") or "release"),
            "package_id": feed.get("package_id") or entry["id"],
            "app_version": feed.get("app_version", ""), "patch_version": feed.get("patch_version", ""),
            "release_tag": feed.get("release_tag", ""), "release_url": feed.get("release_url", ""),
            "published_at": rel.get("published_at") or "", "date": fmt_date(rel.get("published_at")),
            "apks": [{**a, "size": human_size(sizes.get(a["name"])), "size_en": human_size(sizes.get(a["name"]), en=True)}
                     for a in feed.get("apks", [])],
            "feed_apks": feed.get("apks", []),
            "settings": json.loads(entry.get("additionalSettings") or "{}"),
            "import_url": import_link(entry), "facts": facts, "changes": changes,
            "changes_ru": changes, "changes_en": changes,
            "patches_on": on, "patches_off": off, "patch_repo": patch_repo(source), "history": history[:10],
            # Patches the build really applied (None for releases made before
            # it was recorded): on-but-missing ones are shown as skipped.
            "applied": applied_patches.from_text(rel.get("body")),
            # Our own patches applied on top of the source's (src/extra_patches.py).
            "extras": extra_patch_items(applied_patches.extras_from_text(rel.get("body"))),
        })
        mark_repeats(apps[-1])
    apps.sort(key=lambda a: a["published_at"], reverse=True)
    return apps


def translate_apps(apps, translator):
    """Machine translation of the texts that come from elsewhere: descriptions
    without description_en, patch changelogs and patch descriptions."""
    to_en = [a["desc_src"] for a in apps if not a["desc_en"]]
    to_ru = [a["desc_src"] for a in apps if not a["desc_ru"]]
    for a in apps:
        for p in a.get("patch_details") or []:
            if p["description"]:
                to_en.append(p["description"])
                to_ru.append(p["description"])
    en, ru = translator.many(to_en, "en"), translator.many(to_ru, "ru")
    for a in apps:
        a["desc_en"] = a["desc_en"] or en.get(a["desc_src"]) or a["desc_src"]
        a["desc_ru"] = a["desc_ru"] or ru.get(a["desc_src"]) or a["desc_src"]
        for p in a.get("patch_details") or []:
            if p["description"]:
                p["description_ru"] = ru.get(p["description"]) or p["description"]
                p["description_en"] = en.get(p["description"]) or p["description"]
        names = [a["label"], a["app"]]
        for item in [a] + a["history"]:
            if item["changes"] and not item.get("repeat"):
                item["changes_ru"] = translator.markdown(item["changes"], "ru", names) or item["changes"]
                item["changes_en"] = translator.markdown(item["changes"], "en", names) or item["changes"]
    translator.save()
    print(f"Translations: {translator.sent} requests, {translator.failed} failed"
          f"{' (stopped: rate limited)' if translator.blocked else ''}")


def fetch_patch_details(apps):
    """Names and descriptions of the patches in each build, from the patch
    repo's patches-list.json / patches.json (GitHub, Codeberg or GitLab).
    Best effort: without a list the page keeps patches/<app>-<source>.txt."""
    found = 0
    for app in apps:
        try:
            data = fetch_patch_list(app["source"], app["patch_version"])
            pkg = original_package(app["app"]) or app["package_id"]
            app["patch_details"] = (patch_details(data, pkg, app["patches_on"], app["patches_off"], app.get("applied"))
                                    if data else [])
        except Exception as e:
            print(f"patch list {app['slug']}: {e}", file=sys.stderr)
            app["patch_details"] = []
        found += bool(app["patch_details"])
    print(f"Patch descriptions: {found} of {len(apps)} apps")


def feed_patch_list(app):
    """Patches of a build for the in-app updater's "Patch status" screen:
    [{name, status: on|skipped|off, description_ru, description_en, ours}] in the
    order of the site's Patches section (ours first, then on, skipped, off).
    Without the patch repo's list it falls back to the patches/<app>-<source>.txt
    names (no descriptions)."""
    out = [{"name": x["name"], "status": "on", "ours": True,
            "description_ru": x.get("description_ru") or "",
            "description_en": x.get("description_en") or x.get("description_ru") or ""}
           for x in app.get("extras") or []]
    details = app.get("patch_details")
    if not details:
        done = None if app.get("applied") is None else {n.lower() for n in app["applied"]}
        details = [{"name": n, "description": "", "on": True,
                    "skipped": bool(done is not None and n.lower() not in done)} for n in app["patches_on"]]
        details += [{"name": n, "description": "", "on": False, "skipped": False} for n in app["patches_off"]]
    groups = {"on": [], "skipped": [], "off": []}
    for p in details:
        status = "skipped" if p.get("skipped") else "on" if p["on"] else "off"
        d_ru = p.get("description_ru") or p.get("description") or ""
        groups[status].append({"name": p["name"], "status": status, "ours": False,
                               "description_ru": d_ru, "description_en": p.get("description_en") or d_ru})
    return out + groups["on"] + groups["skipped"] + groups["off"]


def add_patches_to_feed(out_dir, apps):
    """Adds "patches" to docs/feed/<slug>.json (written by update_obtainium.py);
    the file stays schema 1, older updaters ignore the field."""
    for app in apps:
        path = Path(out_dir) / "feed" / f"{app['slug']}.json"
        if not path.is_file():
            path = ROOT / "docs" / "feed" / f"{app['slug']}.json"
        patches = feed_patch_list(app)
        if not patches or not path.is_file():
            continue
        data = load_json(path)
        data["patches"] = patches
        target = Path(out_dir) / "feed" / f"{app['slug']}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build(out_dir, releases, icons=False):
    out_dir = Path(out_dir)
    meta_all = load_json(ROOT / "site" / "meta.json", {})
    categories = meta_all.get("_categories", [])
    apps = collect(releases)
    if icons:
        fetch_icons(apps, out_dir)
        fetch_patch_details(apps)
    translate_apps(apps, Translator(online=icons))
    failures = load_failures(apps)
    report_data = load_build_report()
    report = report_data["apps"]
    history = report_data["history"]
    for app in apps:
        app["health"] = app_health(app, report, failures)
    status_html = build_status(apps)
    written, kept = 0, 0
    (out_dir / "feed").mkdir(parents=True, exist_ok=True)
    for app in apps:
        page = app_page(app, build_status(apps, depth=1))
        try:
            check_obtainium_links(page, app["page_url"], app["feed_apks"], app["settings"])
        except ValueError as e:
            print(f"KEEP minimal page for {app['slug']}: {e}", file=sys.stderr)
            kept += 1
            continue
        (out_dir / "feed" / f"{app['slug']}.html").write_text(page, encoding="utf-8")
        written += 1
    add_patches_to_feed(out_dir, apps)
    (out_dir / "errors.html").write_text(
        errors_page(failures, apps, report, history, status_html), encoding="utf-8")
    (out_dir / "index.html").write_text(
        index_page(apps, categories, meta_all.get("_categories_en"), failures, status_html), encoding="utf-8")
    (out_dir / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}sitemap.xml\n", encoding="utf-8")
    sitemap_urls = [SITE_URL, SITE_URL + "errors.html"] + [a["page_url"] for a in apps]
    sitemap = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<urlset xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">\n"
    sitemap += "".join(f"  <url><loc>{esc(url)}</loc></url>\n" for url in sitemap_urls)
    (out_dir / "sitemap.xml").write_text(sitemap + "</urlset>\n", encoding="utf-8")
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
