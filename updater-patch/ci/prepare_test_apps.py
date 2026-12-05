#!/usr/bin/env python3
"""Prepare the universality test of the updater patch.

For every test app (different UI toolkits and target SDKs) this script:

1. downloads the newest APK the app publishes on GitHub (an x86_64-capable one,
   because the test emulators are x86_64);
2. patches it with the updater bundle only, the same way the build pipeline's
   second pass does, pointing the update feed at a temporary CI release;
3. writes two builds of it, "<version> v1.0.0" (installed on the emulator) and
   "<version> v1.0.1" (published in the CI release), signed with the repository key;
4. writes the feed JSON the installed build will find.

Output directory layout:
  install/<id>.apk          builds installed on the emulator
  publish/<id>-update.apk   builds the updater must download and install
  publish/feed-<id>.json    feeds
  apps.json                 what emulator_test.sh tests
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src import version_name  # noqa: E402

# id, GitHub repo, what it covers.
TEST_APPS = [
    ("fossify-calculator", "FossifyOrg/Calculator", "Kotlin, Android Views"),
    ("seal", "JunkFood02/Seal", "Jetpack Compose"),
    ("localsend", "localsend/localsend", "Flutter"),
    # Termux was tried too: the patch applies and the banner appears, but its first
    # start installs a bootstrap under a modal dialog (and ANRs on slow emulators),
    # which covers the banner until it finishes, so the automated tap cannot reach it.
]

ARM_ONLY = re.compile(r"(arm64|armeabi|arm-?v7|arm-?v8|aarch64|v7a|v8a|armv7|armv8|\barm\b|_arm\.|-arm\.)", re.I)
X86 = re.compile(r"(x86_64|x86-64|x64)", re.I)

session = requests.Session()
token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
if token:
    session.headers["Authorization"] = f"Bearer {token}"
session.headers["Accept"] = "application/vnd.github+json"


def releases(repo: str) -> list[dict]:
    r = session.get(f"https://api.github.com/repos/{repo}/releases?per_page=10", timeout=60)
    r.raise_for_status()
    return [rel for rel in r.json() if not rel.get("draft")]


def pick_apk(repo: str) -> tuple[str, str, str]:
    """(tag, asset name, url) of the best APK of the newest release that has one."""
    for rel in releases(repo):
        ranked = []
        for asset in rel.get("assets", []):
            name = asset["name"]
            if not name.lower().endswith(".apk"):
                continue
            low = name.lower()
            if "universal" in low:
                score = 0
            elif X86.search(name):
                score = 1
            elif ARM_ONLY.search(name) or re.search(r"\bx86\b|_x86\.|-x86\.|i686", low):
                continue
            else:
                score = 2  # no ABI in the name: usually one APK for every ABI
            if "debug" in low:
                score += 0.5
            ranked.append((score, name, asset["browser_download_url"]))
        if ranked:
            ranked.sort()
            return rel["tag_name"], ranked[0][1], ranked[0][2]
    raise RuntimeError(f"No x86_64-capable APK found in the latest releases of {repo}")


def download(url: str, target: Path) -> None:
    with session.get(url, stream=True, timeout=300, headers={"Accept": "application/octet-stream"}) as r:
        r.raise_for_status()
        with target.open("wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)


def morphe_cli(work: Path) -> Path:
    rel = session.get("https://api.github.com/repos/MorpheApp/morphe-cli/releases/latest", timeout=60)
    rel.raise_for_status()
    jars = [a for a in rel.json()["assets"] if a["name"].endswith(".jar")
            and "sources" not in a["name"] and "javadoc" not in a["name"]]
    jars.sort(key=lambda a: ("all" not in a["name"], a["name"]))
    if not jars:
        raise RuntimeError("morphe-cli release has no jar")
    target = work / jars[0]["name"]
    download(jars[0]["browser_download_url"], target)
    print(f"Using {target.name} ({rel.json()['tag_name']})")
    return target


def build_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or "/usr/local/lib/android/sdk"
    tools = sorted((Path(sdk) / "build-tools").iterdir(), reverse=True)
    for directory in tools:
        if (directory / name).is_file():
            return str(directory / name)
    raise RuntimeError(f"{name} not found")


def our_build(repo: str, app: str, source: str, target: Path) -> str:
    """Download the newest APK this repository built for app:source: a release
    asset, else the output of a Manual Patch and Update run. Returns its origin."""
    # <slug>-v<app>-v<patch>.apk (slug from patch-config.json, see src/channel.py),
    # or the older <app>-v<app>-<source>-v<patch>.apk.
    slug = app.lower().replace("_", "-")
    try:
        config = json.loads((Path(__file__).resolve().parents[2] / "patch-config.json").read_text(encoding="utf-8"))
        for item in config.get("patch_list", []):
            if (str(item.get("app_name", "")).lower(), str(item.get("source", "")).lower()) == (app.lower(), source.lower()):
                slug = str(item.get("slug") or slug).lower()
    except (OSError, ValueError):
        pass
    pattern = re.compile(rf"^(?:{re.escape(slug)}-v\d.*-v\d.*|{re.escape(app)}-v.+-{re.escape(source)}-v.+)\.apk$", re.I)
    best = None
    for page in range(1, 4):
        r = session.get(f"https://api.github.com/repos/{repo}/releases?per_page=100&page={page}", timeout=60)
        r.raise_for_status()
        for rel in r.json():
            for asset in rel.get("assets", []):
                if pattern.match(asset["name"]) and (best is None or rel["published_at"] > best[0]):
                    best = (rel["published_at"], rel["tag_name"], asset)
        if len(r.json()) < 100:
            break
    if best:
        download(best[2]["browser_download_url"], target)
        return f"release {best[1]} / {best[2]['name']}"

    import io
    import zipfile
    runs = session.get(f"https://api.github.com/repos/{repo}/actions/workflows/manual-patch.yml/runs"
                       "?status=success&per_page=30", timeout=60)
    runs.raise_for_status()
    for run_info in runs.json().get("workflow_runs", []):
        arts = session.get(run_info["artifacts_url"], timeout=60).json().get("artifacts", [])
        for art in arts:
            if art["name"] != "manual-build-output" or art.get("expired"):
                continue
            z = session.get(art["archive_download_url"], timeout=600)
            z.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
                for name in zf.namelist():
                    base_name = name.rsplit("/", 1)[-1]
                    if name.endswith(".apk") and pattern.match(base_name):
                        target.write_bytes(zf.read(name))
                        return f"Manual Patch run {run_info['id']} / {base_name}"
    raise RuntimeError(f"No APK built by this repository for {app}:{source} (no release, no manual run)")


def bump(version: str) -> str:
    """A versionName the updater sees as newer: one more patch-version step."""
    app_version, sep, patch = version.rpartition(" v")
    if not sep:
        return f"{version} v9999"
    return f"{app_version} v{patch}.9999"


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def finish(patched: Path, new_version_name: str, out: Path) -> None:
    """Set versionName, zipalign and sign, as src/__main__.py does."""
    tmp = out.with_suffix(".tmp.apk")
    shutil.copy2(patched, tmp)
    version_name.set_version_name(tmp, new_version_name)
    aligned = out.with_suffix(".aligned.apk")
    run([build_tool("zipalign"), "-f", "-P", "16", "4", str(tmp), str(aligned)])
    run([build_tool("apksigner"), "sign", "--ks", str(ROOT / "keystore/public.jks"),
         "--ks-pass", "pass:public", "--key-pass", "pass:public", "--ks-key-alias", "public",
         "--in", str(aligned), "--out", str(out)])
    tmp.unlink()
    aligned.unlink()
    out.with_name(out.name + ".idsig").unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mpp", required=True, type=Path)
    parser.add_argument("--repo", required=True, help="owner/name of the repository holding the CI release")
    parser.add_argument("--tag", required=True, help="tag of the temporary CI release")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--targets", default="",
                        help="app:source pairs built by this repository to test instead of the open-source apps")
    args = parser.parse_args()

    out = args.out.resolve()
    work = out / "work"
    for d in (work, out / "install", out / "publish"):
        d.mkdir(parents=True, exist_ok=True)
    cli = morphe_cli(work)
    base = f"https://github.com/{args.repo}/releases/download/{args.tag}"

    jobs = []  # (id, covers, label, fetch(target) -> origin, versions(original) -> (installed, update))
    if args.targets.strip():
        for target in [t.strip() for t in args.targets.split(",") if t.strip()]:
            app, _, source = target.partition(":")
            jobs.append((f"{app}-{source}", f"{app}:{source} build of this repository",
                         lambda t, a=app, s=source: our_build(args.repo, a, s, t),
                         lambda v: (v, bump(v))))
    else:
        for app_id, repo, covers in TEST_APPS:
            def fetch(t, r=repo):
                tag, name, url = pick_apk(r)
                download(url, t)
                return f"{r} {tag} / {name}"
            jobs.append((app_id, covers, fetch, lambda v: (f"{v} v1.0.0", f"{v} v1.0.1")))

    prepared, problems = [], []
    for app_id, covers, fetch, versions in jobs:
        try:
            source_apk = work / f"{app_id}-original.apk"
            origin = fetch(source_apk)
            print(f"\n=== {app_id}: {origin}", flush=True)
            meta = version_name.read_metadata(source_apk)

            patched = work / f"{app_id}-patched.apk"
            run(["java", "-jar", str(cli), "patch", "--patches", str(args.mpp.resolve()),
                 "--out", str(patched), str(source_apk),
                 "-e", "AutoBuilds updater",
                 f"-OupdateUrl={base}/feed-{app_id}.json",
                 "-Oarch=universal",
                 "-OcheckIntervalMinutes=0"])
            if not patched.is_file():
                raise RuntimeError("morphe-cli produced no APK")

            installed, update = versions(meta["version_name"])
            finish(patched, installed, out / "install" / f"{app_id}.apk")
            finish(patched, update, out / "publish" / f"{app_id}-update.apk")
            app_version, _, patch_version = update.rpartition(" v")

            feed = {
                "schema": 1, "app_name": app_id, "source": "ci", "channel": "auto",
                "package_id": meta["package_id"], "app_version": app_version, "patch_version": patch_version,
                "version_name": update, "release_tag": args.tag,
                "release_url": f"https://github.com/{args.repo}/releases/tag/{args.tag}",
                "apks": [{"arch": "universal", "name": f"{app_id}-update.apk",
                          "url": f"{base}/{app_id}-update.apk"}],
            }
            (out / "publish" / f"feed-{app_id}.json").write_text(json.dumps(feed, indent=2), encoding="utf-8")
            prepared.append({
                "id": app_id, "release": origin, "covers": covers,
                "package": meta["package_id"], "installed_version": installed, "update_version": update,
            })
        except Exception as error:  # one broken upstream release must not hide the others
            print(f"::warning::{app_id} could not be prepared: {error}", flush=True)
            problems.append({"id": app_id, "covers": covers, "error": str(error)})

    (out / "apps.json").write_text(json.dumps({"apps": prepared, "skipped": problems}, indent=2), encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    print(f"\nPrepared {len(prepared)} app(s), skipped {len(problems)}")
    return 0 if prepared else 1


if __name__ == "__main__":
    sys.exit(main())
