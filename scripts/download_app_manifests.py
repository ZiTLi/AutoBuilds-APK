#!/usr/bin/env python3
"""Download the latest dedicated manifest asset for every active patch-config entry."""
import json,os,subprocess,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.channel import channel_for_entry, manifest_asset_name, release_matches_channel
def run(args):
 p=subprocess.run(args,text=True,capture_output=True,env={**os.environ,"GH_TOKEN":os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN","")})
 if p.returncode: raise RuntimeError((p.stderr or p.stdout).strip())
 return p.stdout
def main():
 repo=os.environ.get("GITHUB_REPOSITORY","")
 if not repo: raise RuntimeError("GITHUB_REPOSITORY is missing")
 cfg=json.loads(Path("patch-config.json").read_text(encoding="utf-8"))
 pages=json.loads(run(["gh","api","--paginate","--slurp",f"repos/{repo}/releases?per_page=100"]))
 releases=[rel for page in pages for rel in page] if pages and isinstance(pages[0],list) else pages
 out=Path("app-manifests"); out.mkdir(exist_ok=True)
 for item in cfg["patch_list"]:
  app=item["app_name"]; source=item["source"]; channel=channel_for_entry(item)
  asset=manifest_asset_name(app,source,channel)
  candidates=[]
  for rel in releases:
   if rel.get("draft") or rel.get("prerelease"): continue
   if not release_matches_channel(str(rel.get("tag_name","")),channel): continue
   if any(a.get("name")==asset for a in rel.get("assets",[])):
    candidates.append(rel)
  selected_channel=channel
  if not candidates:
   # A channel toggle may precede its first publication. Keep the stable
   # Obtainium import usable by temporarily reading the previous channel's
   # manifest; the active channel is still recorded in the status metadata.
   selected_channel="dev" if channel=="auto" else "auto"
   asset=manifest_asset_name(app,source,selected_channel)
   candidates=[rel for rel in releases
               if not rel.get("draft") and not rel.get("prerelease")
               and release_matches_channel(str(rel.get("tag_name","")),selected_channel)
               and any(a.get("name")==asset for a in rel.get("assets",[]))]
  if not candidates: raise RuntimeError(f"No published dedicated release manifest found for {app}/{source} in either channel")
  candidates.sort(key=lambda r:r.get("published_at") or "",reverse=True)
  tag=candidates[0]["tag_name"]
  dest=out/f"{app}__{source}.json"
  run(["gh","release","download",tag,"--repo",repo,"--pattern",asset,"--dir",str(out),"--clobber"])
  downloaded=out/asset
  if not downloaded.is_file(): raise RuntimeError(f"Download did not produce {asset}")
  downloaded.replace(dest)
  print(f"{app}/{source}: active={channel}, manifest={selected_channel}, release={tag} -> {dest}")
if __name__=="__main__":
 try: main()
 except Exception as e: print(f"ERROR: {e}",file=sys.stderr); sys.exit(1)
