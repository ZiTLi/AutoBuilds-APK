#!/usr/bin/env python3
"""Publish all APK architectures for one configured app/source as one versioned release."""
import argparse, json, os, re, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from record_build import extract_package_id, extract_version_code
from src.app_naming import build_release_title
from src.channel import normalize_channel, other_channel, manifest_asset_name, release_tag, release_title, build_patch_version, find_channel_release, channel_label
def gh(args):
    env=os.environ.copy()
    if not (env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")): raise RuntimeError("Missing GitHub token")
    env["GH_TOKEN"]=env.get("GH_TOKEN") or env["GITHUB_TOKEN"]
    p=subprocess.run(["gh",*args],text=True,capture_output=True,env=env)
    if p.returncode: raise RuntimeError((p.stderr or p.stdout).strip())
    return p.stdout.strip()
def safe(s): return re.sub(r"[^A-Za-z0-9._+-]+","-",s).strip("-")

def verify_counterpart_package_id(repo, app, source, channel, package_id, releases=None):
    """Reject a channel publication that would break the existing Obtainium identity.

    `releases` may be pre-fetched (raw `gh api --paginate --slurp
    repos/{repo}/releases?per_page=100` output, i.e. a list of pages) by the
    caller to avoid re-fetching the repo's full release list once per app
    when this is called repeatedly in the same job. Falls back to a live
    fetch when not provided, so standalone/manual invocations are unaffected.
    """
    other = other_channel(channel)
    if releases is None:
        releases = json.loads(gh([
            "api", "--paginate", "--slurp", f"repos/{repo}/releases?per_page=100"
        ]))
    releases = (
        [release for page in releases for release in page]
        if releases and isinstance(releases[0], list)
        else releases
    )
    release, asset = find_channel_release(releases, app, source, other)
    if release is None:
        print(f"No prior {channel_label(other)} manifest for {app}/{source}; first channel publication.")
        return

    tag = release["tag_name"]
    with tempfile.TemporaryDirectory(prefix="counterpart-manifest-") as temp_dir:
        gh([
            "release", "download", tag, "--repo", repo,
            "--pattern", asset, "--dir", temp_dir, "--clobber",
        ])
        manifest_path = Path(temp_dir) / asset
        if not manifest_path.is_file():
            raise RuntimeError(f"Could not download counterpart manifest {asset} from {tag}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if (str(manifest.get("app_name", "")).lower() != app.lower()
            or not str(manifest.get("source", "")).strip()
            or normalize_channel(str(manifest.get("channel") or "release")) != other):
        raise RuntimeError(f"Counterpart manifest metadata mismatch: {asset} from {tag}")
    entries = manifest.get("entries", {})
    ids = {
        str(value.get("package_id", "")).strip()
        for value in entries.values()
    } if isinstance(entries, dict) else set()
    if len(ids) != 1 or "" in ids:
        raise RuntimeError(f"Counterpart manifest has missing/conflicting Package IDs: {ids}")
    if ids != {package_id}:
        raise RuntimeError(
            f"Package ID continuity check failed for {app}/{source}: "
            f"new {channel_label(channel)} APK={package_id}, existing {channel_label(other)}={ids}. "
            "Refusing to publish a second Obtainium identity."
        )
    print(f"Verified Package ID continuity across Release and Pre-release: {package_id}")


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--app",required=True); ap.add_argument("--source",required=True)
    ap.add_argument("--channel", default=os.environ.get("CHANNEL") or "release",
                    help="release or prerelease")
    ap.add_argument("--apks-dir",type=Path,default=Path("release-apks"))
    ap.add_argument("--records-dir",type=Path,default=Path("build_records"))
    ap.add_argument("--planner-manifest",type=Path,default=Path("new_manifest.json"))
    ap.add_argument(
        "--allow-partial-arches",
        action="store_true",
        help="Keep prior manifest state for architectures not rebuilt in a manual run",
    )
    ap.add_argument(
        "--releases-cache",
        type=Path,
        default=None,
        help=(
            "Path to a pre-fetched 'gh api --paginate --slurp "
            "repos/{repo}/releases?per_page=100' JSON file, to avoid "
            "re-fetching the full release list once per app in the same job."
        ),
    )
    a=ap.parse_args()
    channel=normalize_channel(a.channel)
    repo=os.environ.get("GITHUB_REPOSITORY","")
    if not repo or "/" not in repo: raise RuntimeError("GITHUB_REPOSITORY is missing")
    records=[]
    for fp in sorted(a.records_dir.glob("*.json")):
        r=json.loads(fp.read_text(encoding="utf-8"))
        if r.get("app_name")==a.app and r.get("source")==a.source:
            apk=a.apks_dir/r.get("apk","")
            if apk.is_file() and r.get("package_id"): records.append((apk,r))
    if not records: raise RuntimeError(f"No APK + build record found for {a.app}/{a.source}")

    # Re-read the Package ID from each final patched APK immediately before
    # creating the dedicated release manifest. The APK itself is authoritative;
    # refresh the build record rather than preserving an earlier/stale ID.
    package_ids=set()
    for apk, record in records:
        actual_id=extract_package_id(apk)
        actual_version_code=extract_version_code(apk)
        record["package_id"]=actual_id
        record["built_version_code"]=actual_version_code
        package_ids.add(actual_id)
        print(f"Re-read final APK versionCode: {apk.name} -> {actual_version_code}")
        print(f"Re-read final APK Package ID: {apk.name} -> {actual_id}")
    if len(package_ids)!=1:
        raise RuntimeError(
            f"Conflicting Package IDs across {a.app}/{a.source} final APKs: {sorted(package_ids)}"
        )

    releases_cache=None
    if a.releases_cache is not None:
        if not a.releases_cache.is_file():
            raise RuntimeError(f"--releases-cache file not found: {a.releases_cache}")
        releases_cache=json.loads(a.releases_cache.read_text(encoding="utf-8"))

    appvers={str(r.get("resolved_version","")) for _,r in records}
    if "" in appvers or len(appvers)!=1: raise RuntimeError(f"Conflicting/missing app versions: {appvers}")
    patchvers=set()
    for apk,_ in records:
        patchvers.add(build_patch_version(apk.name, a.app, a.source))
    if len(patchvers)!=1: raise RuntimeError(f"Conflicting patch versions across architectures: {patchvers}")
    appver=next(iter(appvers)); patchver=next(iter(patchvers))
    title=release_title(build_release_title(a.app, appver, patchver), channel)
    tag=release_tag(a.app, safe(appver), safe(patchver), channel, a.source)
    # Also when this very release moves from the other channel: its manifest
    # still holds the Package ID that Obtainium users have installed.
    verify_counterpart_package_id(repo, a.app, a.source, channel, next(iter(package_ids)),
                                  releases=releases_cache)
    # Preserve planner state (source signatures, configured versions and
    # version-detection metadata) in each dedicated release manifest.
    entries={}
    recorded_keys={record["key"] for _,record in records}
    if a.planner_manifest.is_file():
        planner=json.loads(a.planner_manifest.read_text(encoding="utf-8"))
        planner_entries=planner.get("entries",{})
        if not isinstance(planner_entries,dict):
            raise RuntimeError("Planner manifest entries must be an object")
        for key,value in planner_entries.items():
            if (str(value.get("app_name","")).lower()==a.app.lower()
                    and str(value.get("source","")).lower()==a.source.lower()):
                entry=dict(value)
                pending=entry.pop("pending_source_sig","")
                if pending:
                    if key not in recorded_keys:
                        if not a.allow_partial_arches:
                            raise RuntimeError(
                                f"Planner requested a rebuild for {key}, but no build record was produced; "
                                "refusing to advance source_sig"
                            )
                        # A manual run may intentionally build only one ABI.
                        # Preserve the old source signature and APK for an
                        # already-published architecture so the next planner
                        # run will still detect and rebuild it. If this is a
                        # first publication with no prior APK/signature, omit
                        # the unbuilt architecture; its missing row will force
                        # a build on the next normal run.
                        if not entry.get("apk") or not entry.get("source_sig"):
                            print(f"Skipping unbuilt architecture without prior release state: {key}")
                            continue
                        print(f"Keeping prior release state for unbuilt architecture: {key}")
                    else:
                        entry["source_sig"]=pending
                entries[key]=entry

    for apk,record in records:
        key=record["key"]
        entry=entries.get(key,{})
        entry.update({
            "app_name":a.app,
            "source":a.source,
            "arch":record.get("arch","universal"),
            "apk":apk.name,
            "package_id":record["package_id"],
            "built_version_code":record.get("built_version_code"),
            "built_version":record.get("resolved_version",""),
            # Also in the APK name; recorded because an old Pre-release name
            # ended in "-dev" and a patch bundle may itself be "x.y.z-dev".
            "patch_version":patchver,
            "built_at":record.get("built_at",""),
            "dates":record.get("dates",{}),
            "version_agnostic":bool(record.get("version_agnostic")),
            # Set when an older compatible version was built because the newest
            # was not downloadable yet; cleared by the next normal build.
            "pending_app_version":str(record.get("pending_app_version") or ""),
            # Extra patch bundles (e.g. the updater) this build applied.
            "extra_patches":list(record.get("extra_patches") or []),
        })
        if record.get("version_mode"):
            entry["version_mode"]=record["version_mode"]
        # For the feed and the Telegram post ("old -> new").
        entry["tool"]=str(record.get("tool") or "")
        entry["extra_patch_details"]=list(record.get("extra_patch_details") or [])
        entries[key]=entry

    if not entries:
        raise RuntimeError(f"No planner/build manifest entries found for {a.app}/{a.source}")
    for key, entry in entries.items():
        missing = [
            field for field in ("apk", "package_id", "built_version", "source_sig")
            if not str(entry.get(field) or "").strip()
        ]
        if missing:
            raise RuntimeError(
                f"Incomplete dedicated manifest entry {key}: missing {', '.join(missing)}"
            )
        if entry.get("pending_source_sig"):
            raise RuntimeError(f"Unresolved pending source signature for {key}")

    manifest={"schema":1,"app_name":a.app,"source":a.source,"channel":channel,"app_version":appver,
              "patch_version":patchver,"release_tag":tag,"release_title":title,"entries":entries}
    manifest_path=a.apks_dir/manifest_asset_name(a.app,a.source,channel)
    manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    exists=subprocess.run(["gh","release","view",tag,"--repo",repo],capture_output=True,text=True,env={**os.environ,"GH_TOKEN":os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN","")}).returncode==0
    def generate(published_at=""):
        cmd=[sys.executable,"scripts/generate_release_notes.py","--app",a.app,"--source",a.source,
             "--title",title,"--channel",channel,"--records",str(a.records_dir)]
        if published_at:
            cmd.extend(["--published-at",published_at])
        result=subprocess.run(cmd,check=True,text=True,capture_output=True)
        return result.stdout

    notes=generate()
    # Pre-release channel: a GitHub pre-release. An existing release with this
    # tag (the same pair published before in the other channel) is moved to
    # this channel by setting the flag explicitly.
    prerelease=channel=="prerelease"
    if exists:
        gh(["release","edit",tag,"--repo",repo,"--title",title,"--notes",notes,
            f"--prerelease={'true' if prerelease else 'false'}"])
    else:
        gh(["release","create",tag,"--repo",repo,"--title",title,"--notes",notes,
            *(["--prerelease"] if prerelease else [])])

    # GitHub is the source of truth for the actual publication timestamp.
    release_data=json.loads(gh(["release","view",tag,"--repo",repo,"--json","publishedAt"]))
    published_at=release_data.get("publishedAt") or ""
    if published_at:
        notes=generate(published_at)
        gh(["release","edit",tag,"--repo",repo,"--title",title,"--notes",notes])
    # Remove legacy sidecar assets from this release if it is being republished.
    if exists:
        assets=json.loads(gh(["release","view",tag,"--repo",repo,"--json","assets"])).get("assets",[])
        obsolete={f"release-history-{a.app}-{a.source}.json", f"release-notes-{a.app}-{a.source}.md"}
        for asset in assets:
            if asset.get("name") in obsolete:
                gh(["release","delete-asset",tag,"--repo",repo,asset["name"]])

    gh(["release","upload",tag,"--repo",repo,"--clobber",*[str(p) for p,_ in records],str(manifest_path)])
    data=json.loads(gh(["release","view",tag,"--repo",repo,"--json","name,tagName,assets,isPrerelease"]))
    names={x["name"] for x in data.get("assets",[])}
    expected={p.name for p,_ in records}|{manifest_path.name}
    if data.get("name")!=title or data.get("tagName")!=tag or not expected.issubset(names):
        raise RuntimeError(f"Release verification failed; expected={sorted(expected)}, got={sorted(names)}")
    if bool(data.get("isPrerelease"))!=prerelease:
        raise RuntimeError(f"Release verification failed: {tag} should be {channel_label(channel)}")
    print(f"Verified {title} ({channel_label(channel)}): {tag}, {len(records)} APK(s)")
if __name__=="__main__":
    try: main()
    except Exception as e: print(f"ERROR: {e}",file=sys.stderr); sys.exit(1)
