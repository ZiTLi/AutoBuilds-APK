#!/usr/bin/env python3
"""Write docs/status.json: how much GitHub storage the repository uses.

Published with the site (https://zitli.github.io/AutoBuilds-APK/status.json)
so the daily summary can read it without GitHub API access.

Counts live (not expired) Actions artifacts, APK assets in releases and the
git repository size. Prints a ::warning:: when artifacts pass WARN_GB.
For a public repository artifact storage is not billed; the free 500 MB
quota of a personal account only applies to private repositories.

Usage: python scripts/storage_status.py [--out docs/status.json]
Needs GITHUB_TOKEN/GH_TOKEN with actions:read and contents:read.
"""
import argparse
import json
import os
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO = os.environ.get("GITHUB_REPOSITORY", "ZiTLi/AutoBuilds-APK")
WARN_GB = float(os.environ.get("ARTIFACTS_WARN_GB", "10"))
PRIVATE_QUOTA_GB = 0.5


def api(path):
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    req = urllib.request.Request(
        f"https://api.github.com/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "autobuilds-status",
                 **({"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.loads(res.read().decode("utf-8"))


def paged(path, key=None, pages=20):
    out = []
    for page in range(1, pages + 1):
        sep = "&" if "?" in path else "?"
        data = api(f"{path}{sep}per_page=100&page={page}")
        batch = data[key] if key else data
        out.extend(batch)
        if len(batch) < 100:
            break
    return out


def gb(n):
    return round(n / 1e9, 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "docs" / "status.json"))
    args = ap.parse_args()

    repo = api(f"repos/{REPO}")
    artifacts = [a for a in paged(f"repos/{REPO}/actions/artifacts", "artifacts") if not a.get("expired")]
    by_name = defaultdict(lambda: [0, 0])
    for a in artifacts:
        # apk-youtube-rvx -> apk-*, updater-test-results-api30 -> updater-test-results-*
        name = a["name"]
        group = "apk-*" if name.startswith("apk-") else "build-records-*" if name.startswith("build-records-") \
            else "updater-test-results-*" if name.startswith("updater-test-results-") else name
        by_name[group][0] += 1
        by_name[group][1] += a.get("size_in_bytes", 0)
    art_bytes = sum(a.get("size_in_bytes", 0) for a in artifacts)
    last_expiry = max((a.get("expires_at") or "" for a in artifacts), default="")

    releases = paged(f"repos/{REPO}/releases", pages=10)
    rel_bytes = sum(x.get("size", 0) for r in releases for x in r.get("assets", []))

    status = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repository": REPO,
        "private": bool(repo.get("private")),
        "artifacts": {
            "count": len(artifacts),
            "size_gb": gb(art_bytes),
            "last_expires_at": last_expiry,
            "groups": [{"name": k, "count": v[0], "size_gb": gb(v[1])}
                       for k, v in sorted(by_name.items(), key=lambda kv: -kv[1][1])],
            "warn_gb": WARN_GB,
            "billed": bool(repo.get("private")),
            "note": ("Private repository: artifacts count against the 0.5 GB free quota."
                     if repo.get("private") else
                     "Public repository: artifact storage is not billed."),
        },
        "releases": {"count": len(releases), "assets_size_gb": gb(rel_bytes)},
        "git_size_gb": gb(repo.get("size", 0) * 1024),
    }
    Path(args.out).write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(status["artifacts"], ensure_ascii=False))

    limit = PRIVATE_QUOTA_GB if repo.get("private") else WARN_GB
    if art_bytes / 1e9 > limit:
        print(f"::warning::Actions artifacts use {gb(art_bytes)} GB (> {limit} GB). "
              "Delete old artifacts or lower retention-days.")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### Storage\nArtifacts: {len(artifacts)}, {gb(art_bytes)} GB · "
                    f"Release assets: {gb(rel_bytes)} GB · Git: {status['git_size_gb']} GB\n")


if __name__ == "__main__":
    main()
