#!/usr/bin/env python3
"""Generate Obtainium JSON and per-app feed pages from the dedicated release
manifest of every configured app/source.

Each app/source gets its own tiny static page under docs/feed/<app>-<source>.html
containing only that app's own APK download link(s), served via GitHub Pages.
Obtainium's "HTML" source type tracks that page directly instead of the whole
repository's release feed, so it never sees any other app's releases and has
nothing to filter out (no more "N hidden by filters" noise in Obtainium).
"""
import json,re,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from src.channel import channel_for_entry, entry_slug, normalize_channel, other_channel, validate_slugs
from src.app_naming import get_app_label
from src.extra_patches import updater_version
CONFIG=ROOT/"patch-config.json"; MANIFEST_DIR=ROOT/"app-manifests"; OUTPUT=ROOT/"obtainium-apps.json"; STATUS_OUTPUT=ROOT/"obtainium-status.json"
FEED_DIR=ROOT/"docs"/"feed"
REPO_URL="https://github.com/ZiTLi/AutoBuilds-APK"
PAGES_BASE="https://zitli.github.io/AutoBuilds-APK/feed"

FEED_PAGE_TEMPLATE = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} - feed</title>
<style>
 :root{{color-scheme:dark}}
 body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
      background:#0d1117;color:#e6edf3;font:16px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}}
 main{{width:min(100%,520px);padding:28px 26px;border:1px solid #30363d;border-radius:14px;background:#161b22}}
 h1{{font-size:19px;margin:0 0 4px}}
 .version{{color:#8b949e;font-size:13px;margin:0 0 20px}}
 a.dl{{display:block;padding:11px 18px;margin-top:8px;border-radius:9px;background:#238636;
      color:#fff;text-decoration:none;font-weight:650}}
 a.dl:hover{{background:#2ea043}}
</style>
</head>
<body>
<main>
 <h1>{title}</h1>
 <p class="version">APK {appver} | Патч {patchver}</p>
{links}
</main>
</body>
</html>
"""


def find_manifest(name):
 """Resolve app-manifests/<name> ignoring case, so a manifest saved as
 cake__Hoo.json and one saved as cake__hoo.json are both found. Returns the
 lowercase path (which does not exist) when nothing matches."""
 exact=MANIFEST_DIR/name
 if exact.is_file(): return exact
 if MANIFEST_DIR.is_dir():
  for candidate in MANIFEST_DIR.glob("*.json"):
   if candidate.name.lower()==name.lower(): return candidate
 return exact


def main():
 cfg=json.loads(CONFIG.read_text(encoding="utf-8")); items=cfg.get("patch_list")
 if not isinstance(items,list) or not items: raise ValueError("patch_list must be a non-empty array")
 validate_slugs(items)
 result=[]; status_result=[]; seen=set()
 FEED_DIR.mkdir(parents=True,exist_ok=True)
 for item in items:
  app=str(item.get("app_name","")).strip().lower(); source=str(item.get("source","")).strip().lower()
  if not app or not source or (app,source) in seen: raise ValueError(f"Invalid/duplicate config entry: {item}")
  seen.add((app,source))
  path=find_manifest(f"{app}__{source}.json")
  if not path.is_file():
   # A registered pair that has never been published (no last_channel) has no
   # release yet, so it simply has no Obtainium entry. A published pair whose
   # manifest is missing is still an error.
   if not item.get("last_channel"):
    print(f"Skipping never-published entry: {app}/{source}",file=sys.stderr); continue
   raise FileNotFoundError(f"Missing dedicated release manifest: {path}")
  data=json.loads(path.read_text(encoding="utf-8")); entries=data.get("entries",{})
  channel=channel_for_entry(item)
  if str(data.get("app_name",app)).lower()!=app:
   raise ValueError(f"Manifest app mismatch for {app}/{source}: {path}")
  # After a change of patch source the release still carries the old one until
  # the first build with the new source is published.
  published_source=str(data.get("source") or source).lower()
  # Older manifests say "auto" / "dev"; the feed carries the new names.
  try: manifest_channel=normalize_channel(str(data.get("channel") or "release"))
  except ValueError: raise ValueError(f"Invalid manifest channel in {path}: {data.get('channel')}") from None
  if manifest_channel != channel: print(f"Using previous {manifest_channel} manifest while {channel} channel is awaiting its first release: {app}/{source}",file=sys.stderr)
  if not isinstance(entries,dict) or not entries: raise ValueError(f"Manifest has no entries: {path}")
  ids={str(v.get("package_id","")).strip() for v in entries.values()}
  if "" in ids or len(ids)!=1: raise ValueError(f"Package ID missing/conflicting in {path}: {ids}")
  other=other_channel(channel)
  counterpart=find_manifest(f"{app}__{source}__{other}.json")
  if counterpart.is_file():
   other_data=json.loads(counterpart.read_text(encoding="utf-8"))
   if (str(other_data.get("app_name","")).lower()!=app
       or not str(other_data.get("source","")).strip()
       or normalize_channel(str(other_data.get("channel") or "release"))!=other):
    raise ValueError(f"Counterpart manifest metadata mismatch: {counterpart}")
   other_entries=other_data.get("entries",{})
   other_ids={str(v.get("package_id","")).strip() for v in other_entries.values()}
   if "" in other_ids or len(other_ids)!=1:
    raise ValueError(f"Package ID missing/conflicting in counterpart manifest {counterpart}: {other_ids}")
   if other_ids != ids:
    raise ValueError(
     f"Package ID changed between Release and Pre-release for {app}/{source}: "
     f"active={ids}, other={other_ids}. A single Obtainium installation cannot safely migrate."
    )
  appver=str(data.get("app_version","")); patchver=str(data.get("patch_version",""))
  release_tag=str(data.get("release_tag") or "")
  if not release_tag: raise ValueError(f"Manifest missing release_tag for {app}/{source}: {path}")
  title=get_app_label(app)
  # Public name: page, feed, file names. No source in it, so changing the patch
  # source never breaks an app already imported into Obtainium.
  slug=entry_slug(item)
  label=title if slug==app else f"{title} ({slug[len(app)+1:] if slug.startswith(app+'-') else slug})"

  # One link per published APK entry (today always exactly one: "universal").
  apk_names=sorted({str(v.get("apk") or "") for v in entries.values() if v.get("apk")})
  if not apk_names: raise ValueError(f"Manifest has no apk filenames for {app}/{source}: {path}")
  links_html="\n".join(
   f' <a class="dl" href="{REPO_URL}/releases/download/{release_tag}/{name}">Скачать APK{(" ("+arch+")") if (arch:=next((v.get("arch") for v in entries.values() if v.get("apk")==name),"")) and arch!="universal" else ""}</a>'
   for name in apk_names
  )
  # Machine-readable twin of the page for the in-app updater patch
  # (updater-patch/, sources/updater.json). Same data, same release.
  FEED_DIR.joinpath(f"{slug}.json").write_text(
   json.dumps({
    "schema":1,"slug":slug,"app_name":app,"source":published_source,"channel":manifest_channel,
    "package_id":next(iter(ids)),"app_version":appver,"patch_version":patchver,
    "version_name":f"{appver} v{patchver}" if patchver else appver,
    "release_tag":release_tag,"release_url":f"{REPO_URL}/releases/tag/{release_tag}",
    # Previous versions for the next Telegram post (scripts/notify_telegram.py).
    "tool_version":next((str(v.get("tool")) for v in entries.values() if v.get("tool")),""),
    "updater_version":next((u for v in entries.values() if (u:=updater_version(v.get("extra_patch_details")))),""),
    "apks":[{"arch":next((v.get("arch") for v in entries.values() if v.get("apk")==name),"universal") or "universal",
             "name":name,"url":f"{REPO_URL}/releases/download/{release_tag}/{name}"} for name in apk_names],
   },ensure_ascii=False,indent=2)+"\n",
   encoding="utf-8",
  )
  FEED_DIR.joinpath(f"{slug}.html").write_text(
   FEED_PAGE_TEMPLATE.format(title=label,appver=appver,patchver=patchver,links=links_html),
   encoding="utf-8",
  )

  # The real APK's AndroidManifest versionName (what Obtainium reads on-device
  # and compares against) is set by src/version_name.build_version_name() to
  # exactly f"{app_version} v{patch_version}" - no app label. versionExtractionRegEx/
  # matchGroupToUse must reproduce that exact string, or Obtainium cannot
  # reconcile "installed" vs "latest" and permanently falls back to
  # pseudo-versioning for that app (confirmed live: it silently flips the
  # app's own additionalSettings to disable version detection the first time
  # the formats fail to match).
  settings={
   # <slug>-v<app version>-v<patch version>[-dev].apk. The app version may
   # contain "-" (X: "12.46.1-prod.01"), so match it lazily up to "-v<digit>".
   # [^/]: the release tag in the download URL has the same shape as the file name.
   "versionExtractionRegEx":"(?:^|/)"+re.escape(slug)+r"-v(\d[\w.\-]*?)-v(\d[^/]*?)(?:-dev)?\.apk$",
   "matchGroupToUse":"$1 v$2",
   # Obtainium applies this filter twice: to the link URL on the page, then to
   # the release's file key "<hash>-<file name>" (html.dart APKDetails), so the
   # name may follow "/" or "-" (a bare "^|/" anchor made it "APK not found").
   "apkFilterRegEx":"(?:^|[/-])"+re.escape(slug)+r"-v\d[^/]*\.apk$",
   "installerMode":"system",
  }
  package_id=next(iter(ids))
  result.append({"id":package_id,"url":f"{PAGES_BASE}/{slug}.html","author":"ZiTLi",
   "name":label,"additionalSettings":json.dumps(settings,separators=(",",":"))})
  status_result.append({"id":package_id,"slug":slug,"app_name":app,"source":source,"channel":channel,
                        "display_name":label})
 if len({x["id"] for x in result})!=len(result): raise ValueError("Duplicate Android package IDs across configured entries")
 OUTPUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 STATUS_OUTPUT.write_text(json.dumps(status_result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 print(f"Generated {len(result)} stable Obtainium entries from {len(seen)} active-channel manifests")
if __name__=="__main__":
 try: main()
 except Exception as e: print(f"ERROR: {e}",file=sys.stderr); sys.exit(1)
