#!/usr/bin/env python3
"""Generate Obtainium JSON from the dedicated release manifest of every configured app/source."""
import json,re,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from src.channel import channel_for_entry
CONFIG=ROOT/"patch-config.json"; MANIFEST_DIR=ROOT/"app-manifests"; OUTPUT=ROOT/"obtainium-apps.json"; STATUS_OUTPUT=ROOT/"obtainium-status.json"
REPO_URL="https://github.com/ZiTLi/AutoBuilds-APK"
LABELS={"wps-office":"WPS Office","google-photos":"Google Photos","youtube":"YouTube","youtube-music":"YouTube Music","tiktok":"TikTok"}
def main():
 cfg=json.loads(CONFIG.read_text(encoding="utf-8")); items=cfg.get("patch_list")
 if not isinstance(items,list) or not items: raise ValueError("patch_list must be a non-empty array")
 result=[]; status_result=[]; seen=set()
 for item in items:
  app=str(item.get("app_name","")).strip().lower(); source=str(item.get("source","")).strip().lower()
  if not app or not source or (app,source) in seen: raise ValueError(f"Invalid/duplicate config entry: {item}")
  seen.add((app,source))
  path=MANIFEST_DIR/f"{app}__{source}.json"
  if not path.is_file(): raise FileNotFoundError(f"Missing dedicated release manifest: {path}")
  data=json.loads(path.read_text(encoding="utf-8")); entries=data.get("entries",{})
  channel=channel_for_entry(item)
  if str(data.get("app_name",app)).lower()!=app or str(data.get("source",source)).lower()!=source:
   raise ValueError(f"Manifest app/source mismatch for {app}/{source}: {path}")
  manifest_channel=str(data.get("channel") or "auto").lower()
  if manifest_channel not in {"auto","dev"}: raise ValueError(f"Invalid manifest channel in {path}: {manifest_channel}")
  if manifest_channel != channel: print(f"Using previous {manifest_channel} manifest while {channel} channel is awaiting its first release: {app}/{source}",file=sys.stderr)
  if not isinstance(entries,dict) or not entries: raise ValueError(f"Manifest has no entries: {path}")
  ids={str(v.get("package_id","")).strip() for v in entries.values()}
  if "" in ids or len(ids)!=1: raise ValueError(f"Package ID missing/conflicting in {path}: {ids}")
  other_channel="dev" if channel=="auto" else "auto"
  counterpart=MANIFEST_DIR/f"{app}__{source}__{other_channel}.json"
  if counterpart.is_file():
   other_data=json.loads(counterpart.read_text(encoding="utf-8"))
   if (str(other_data.get("app_name","")).lower()!=app
       or str(other_data.get("source","")).lower()!=source
       or str(other_data.get("channel") or "auto").lower()!=other_channel):
    raise ValueError(f"Counterpart manifest metadata mismatch: {counterpart}")
   other_entries=other_data.get("entries",{})
   other_ids={str(v.get("package_id","")).strip() for v in other_entries.values()}
   if "" in other_ids or len(other_ids)!=1:
    raise ValueError(f"Package ID missing/conflicting in counterpart manifest {counterpart}: {other_ids}")
   if other_ids != ids:
    raise ValueError(
     f"Package ID changed between AUTO and DEV for {app}/{source}: "
     f"active={ids}, other={other_ids}. A single Obtainium installation cannot safely migrate."
    )
  appver=str(data.get("app_version","")); patchver=str(data.get("patch_version",""))
  title=LABELS.get(app,app.replace("-"," ").title())
  settings={"apkFilterRegEx":"^"+re.escape(app)+r"-v.*-"+re.escape(source)+r"-v.*(?:-dev)?\.apk$",
            "autoApkFilterByArch":True,"installerMode":"system",
            "filterReleaseTitlesByRegEx":"^"+re.escape(title)+r" .+ v.+(?: DEV)?$",
            "releaseTitleAsVersion":True,"verifyLatestTag":False}
  package_id=next(iter(ids))
  result.append({"id":package_id,"url":REPO_URL,"author":"ZiTLi",
   "name":f"{title} ({source})","additionalSettings":json.dumps(settings,separators=(",",":"))})
  status_result.append({"id":package_id,"app_name":app,"source":source,"channel":channel,
                        "display_name":f"{title} ({source})"})
 if len({x["id"] for x in result})!=len(result): raise ValueError("Duplicate Android package IDs across configured entries")
 OUTPUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 STATUS_OUTPUT.write_text(json.dumps(status_result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 print(f"Generated {len(result)} stable Obtainium entries from {len(seen)} active-channel manifests")
if __name__=="__main__":
 try: main()
 except Exception as e: print(f"ERROR: {e}",file=sys.stderr); sys.exit(1)
