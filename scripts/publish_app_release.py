#!/usr/bin/env python3
"""Publish all APK architectures for one configured app/source as one versioned release."""
import argparse, json, os, re, subprocess, sys
from pathlib import Path

from record_build import extract_package_id

LABELS = {"wps-office":"WPS Office","google-photos":"Google Photos","youtube":"YouTube","youtube-music":"YouTube Music","tiktok":"TikTok"}
def gh(args):
    env=os.environ.copy()
    if not (env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")): raise RuntimeError("Missing GitHub token")
    env["GH_TOKEN"]=env.get("GH_TOKEN") or env["GITHUB_TOKEN"]
    p=subprocess.run(["gh",*args],text=True,capture_output=True,env=env)
    if p.returncode: raise RuntimeError((p.stderr or p.stdout).strip())
    return p.stdout.strip()
def safe(s): return re.sub(r"[^A-Za-z0-9._+-]+","-",s).strip("-")

def find_previous_history(repo, app, source, current_tag, history_name, output_dir):
    """Carry the most recent matching history asset forward across versioned tags."""
    if not repo:
        return False
    releases = json.loads(gh(["release","list","--repo",repo,"--limit","100","--json","tagName,publishedAt"]))
    prefix = f"{app}-v"
    releases = sorted(
        (r for r in releases if r.get("tagName") != current_tag and str(r.get("tagName","")).startswith(prefix)),
        key=lambda r: r.get("publishedAt") or "", reverse=True
    )
    for release in releases:
        tag = release["tagName"]
        assets = json.loads(gh(["release","view",tag,"--repo",repo,"--json","assets"])).get("assets",[])
        if any(x.get("name") == history_name for x in assets):
            gh(["release","download",tag,"--repo",repo,"--pattern",history_name,"--dir",str(output_dir),"--clobber"])
            return True
    return False

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--app",required=True); ap.add_argument("--source",required=True)
    ap.add_argument("--apks-dir",type=Path,default=Path("release-apks"))
    ap.add_argument("--records-dir",type=Path,default=Path("build_records"))
    a=ap.parse_args()
    repo=os.environ.get("GITHUB_REPOSITORY","")
    if not repo or "/" not in repo: raise RuntimeError("GITHUB_REPOSITORY is missing")
    records=[]
    for fp in sorted(a.records_dir.glob("*.json")):
        r=json.loads(fp.read_text(encoding="utf-8"))
        if r.get("app_name")==a.app and r.get("source")==a.source:
            apk=a.apks_dir/r.get("apk","")
            if apk.is_file() and r.get("package_id"): records.append((apk,r))
    if not records: raise RuntimeError(f"No APK + build record found for {a.app}/{a.source}")

    # The build record and the file selected for upload must describe the same
    # binary. Re-read every final APK immediately before publication; never
    # trust a stale record, a filename, or a previously generated manifest.
    package_ids=set()
    for apk, record in records:
        recorded_id=str(record.get("package_id") or "").strip()
        actual_id=extract_package_id(apk)
        if not recorded_id or actual_id != recorded_id:
            raise RuntimeError(
                f"Package ID mismatch before publishing {apk.name}: "
                f"build record={recorded_id!r}, actual APK={actual_id!r}. "
                "Release upload aborted."
            )
        package_ids.add(actual_id)
        print(f"Verified final APK Package ID: {apk.name} -> {actual_id}")
    if len(package_ids)!=1:
        raise RuntimeError(
            f"Conflicting Package IDs across {a.app}/{a.source} architectures: {sorted(package_ids)}"
        )

    appvers={str(r.get("resolved_version","")) for _,r in records}
    if "" in appvers or len(appvers)!=1: raise RuntimeError(f"Conflicting/missing app versions: {appvers}")
    patchvers=set()
    for apk,_ in records:
        m=re.match(rf"^{re.escape(a.app)}-v.+-{re.escape(a.source)}-v(.+)\\.apk$",apk.name)
        if not m: raise RuntimeError(f"Unexpected APK filename: {apk.name}")
        patchvers.add(m.group(1))
    if len(patchvers)!=1: raise RuntimeError(f"Conflicting patch versions across architectures: {patchvers}")
    appver=next(iter(appvers)); patchver=next(iter(patchvers))
    label=LABELS.get(a.app,a.app.replace("-"," ").title())
    title=f"{label} {appver} v{patchver}"
    tag=f"{a.app}-v{safe(appver)}-v{safe(patchver)}"
    entries={r["key"]:r for _,r in records}
    manifest={"schema":1,"app_name":a.app,"source":a.source,"app_version":appver,
              "patch_version":patchver,"release_tag":tag,"release_title":title,"entries":entries}
    manifest_path=a.apks_dir/f"manifest-{a.app}-{a.source}.json"
    manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\\n",encoding="utf-8")
    extra_assets=[]
    exists=subprocess.run(["gh","release","view",tag,"--repo",repo],capture_output=True,text=True,env={**os.environ,"GH_TOKEN":os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN","")}).returncode==0
    if a.app in LABELS:
        history_path=a.apks_dir/f"release-history-{a.app}-{a.source}.json"
        notes_path=a.apks_dir/f"release-notes-{a.app}-{a.source}.md"
        if exists:
            assets=json.loads(gh(["release","view",tag,"--repo",repo,"--json","assets"])).get("assets",[])
            if any(x.get("name")==history_path.name for x in assets):
                gh(["release","download",tag,"--repo",repo,"--pattern",history_path.name,"--dir",str(a.apks_dir),"--clobber"])
            else:
                find_previous_history(repo,a.app,a.source,tag,history_path.name,a.apks_dir)
        else:
            find_previous_history(repo,a.app,a.source,tag,history_path.name,a.apks_dir)

        def generate(published_at=""):
            cmd=[sys.executable,"scripts/generate_release_notes.py","--app",a.app,"--source",a.source,
                 "--title",title,"--records",str(a.records_dir),"--out",str(notes_path),"--history",str(history_path)]
            if published_at:
                cmd.extend(["--published-at",published_at])
            subprocess.run(cmd,check=True)

        generate()
        if exists:
            gh(["release","edit",tag,"--repo",repo,"--title",title,"--notes-file",str(notes_path)])
        else:
            gh(["release","create",tag,"--repo",repo,"--title",title,"--notes-file",str(notes_path)])

        # GitHub is the source of truth for the actual publication timestamp.
        release_data=json.loads(gh(["release","view",tag,"--repo",repo,"--json","publishedAt"]))
        published_at=release_data.get("publishedAt") or ""
        if published_at:
            generate(published_at)
            gh(["release","edit",tag,"--repo",repo,"--title",title,"--notes-file",str(notes_path)])
        extra_assets=[str(notes_path),str(history_path)]
    else:
        note=f"Автоматическая сборка {title}.\\n\\nПриложение: {a.app}\\nИсточник патчей: {a.source}\\nАрхитектур APK: {', '.join(sorted(r.get('arch','') for _,r in records))}"
        if exists: gh(["release","edit",tag,"--repo",repo,"--title",title,"--notes",note])
        else: gh(["release","create",tag,"--repo",repo,"--title",title,"--notes",note])
    gh(["release","upload",tag,"--repo",repo,"--clobber",*[str(p) for p,_ in records],str(manifest_path),*extra_assets])
    data=json.loads(gh(["release","view",tag,"--repo",repo,"--json","name,tagName,assets"]))
    names={x["name"] for x in data.get("assets",[])}
    expected={p.name for p,_ in records}|{manifest_path.name}|{Path(x).name for x in extra_assets}
    if data.get("name")!=title or data.get("tagName")!=tag or not expected.issubset(names):
        raise RuntimeError(f"Release verification failed; expected={sorted(expected)}, got={sorted(names)}")
    print(f"Verified {title}: {tag}, {len(records)} APK(s)")
if __name__=="__main__":
    try: main()
    except Exception as e: print(f"ERROR: {e}",file=sys.stderr); sys.exit(1)
