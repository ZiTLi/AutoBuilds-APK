#!/usr/bin/env python3
"""Publish one app as an immutable, independently versioned GitHub Release."""
from __future__ import annotations
import argparse, json, os, re, subprocess, sys
from pathlib import Path

REPO = os.environ.get("GITHUB_REPOSITORY", "")
APP_LABELS = {"wps-office": "WPS Office"}

def gh(args: list[str], check: bool = True) -> str:
    env = os.environ.copy()
    token = env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("Missing GH_TOKEN/GITHUB_TOKEN")
    env["GH_TOKEN"] = token
    p = subprocess.run(["gh", *args], text=True, capture_output=True, env=env)
    if check and p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip())
    return p.stdout.strip()

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apk", required=True, type=Path)
    ap.add_argument("--record", required=True, type=Path)
    ap.add_argument("--app", default="wps-office")
    ap.add_argument("--source", default="ginarena")
    args = ap.parse_args()

    if not REPO or "/" not in REPO:
        raise RuntimeError("GITHUB_REPOSITORY must be owner/repository")
    if not args.apk.is_file() or args.apk.stat().st_size < 1024:
        raise RuntimeError(f"APK missing or suspiciously small: {args.apk}")
    record = json.loads(args.record.read_text(encoding="utf-8"))
    if record.get("app_name") != args.app or record.get("source") != args.source:
        raise RuntimeError("Build record app/source does not match requested release")
    if record.get("apk") != args.apk.name or not record.get("package_id"):
        raise RuntimeError("Build record does not identify this APK and Package ID")

    pattern = re.compile(
        rf"^{re.escape(args.app)}-v(?P<appver>.+?)-{re.escape(args.source)}-v(?P<patchver>[^/]+)\.apk$"
    )
    match = pattern.match(args.apk.name)
    if not match:
        raise RuntimeError(f"Unexpected APK filename: {args.apk.name}")
    appver, patchver = match.group("appver"), match.group("patchver")
    title = f"{APP_LABELS.get(args.app, args.app.replace('-', ' ').title())} {appver} v{patchver}"
    # Git tags cannot contain spaces or several punctuation characters that
    # some store version strings include (for example "(12345)"). Keep the
    # human-readable values in the release title and make the tag deterministic.
    tag_appver = re.sub(r"[^A-Za-z0-9._+-]+", "-", appver).strip("-")
    tag_patchver = re.sub(r"[^A-Za-z0-9._+-]+", "-", patchver).strip("-")
    tag = f"{args.app}-v{tag_appver}-v{tag_patchver}"
    if not tag_appver or not tag_patchver:
        raise RuntimeError("Could not derive a safe release tag from APK version fields")

    manifest = {
        "schema": 1,
        "app_name": args.app,
        "source": args.source,
        "app_version": appver,
        "patch_version": patchver,
        "release_tag": tag,
        "release_title": title,
        "entries": {
            record["key"]: record
        }
    }
    manifest_path = args.apk.parent / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    existing = gh(["release", "view", tag, "--repo", REPO], check=False)
    if existing:
        gh(["release", "edit", tag, "--repo", REPO, "--title", title,
            "--notes", f"Автоматическая сборка {title}.\n\nAPK: {args.apk.name}"])
    else:
        gh(["release", "create", tag, "--repo", REPO, "--title", title,
            "--notes", f"Автоматическая сборка {title}.\n\nAPK: {args.apk.name}"])

    gh(["release", "upload", tag, "--repo", REPO, "--clobber",
        str(args.apk), str(manifest_path)])
    payload = json.loads(gh(["release", "view", tag, "--repo", REPO, "--json", "name,tagName,assets"]))
    names = {a.get("name") for a in payload.get("assets", [])}
    if args.apk.name not in names or "manifest.json" not in names:
        raise RuntimeError(f"Release verification failed; assets found: {sorted(str(x) for x in names)}")
    if payload.get("name") != title or payload.get("tagName") != tag:
        raise RuntimeError("Published release title/tag did not match the requested identity")
    print(f"Published and verified: {title} ({tag})")
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
