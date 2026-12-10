#!/usr/bin/env python3
"""Safely clean dedicated app releases while preserving one current release per channel."""
import argparse
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "patch-config.json"
FAILED_PAIRS = ROOT / "failed-pairs.json"


def load_pages(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data and isinstance(data[0], list):
        return [item for page in data for item in page]
    return data


def reset_generated_state(root=ROOT):
    """Remove publication/build history while preserving source configuration."""
    files = {
        "build-failures.json": "[]\n",
        "build-report.json": json.dumps({"apps": {}, "history": []}, ensure_ascii=False, indent=2) + "\n",
        "failed-pairs.json": "{}\n",
        "obtainium-apps.json": "[]\n",
        "obtainium-status.json": "[]\n",
    }
    for name, value in files.items():
        (root / name).write_text(value, encoding="utf-8")
        print(f"Reset {name}")

    # These are generated per-app feed pages/data. Keep the directory marker.
    feed_dir = root / "docs" / "feed"
    if feed_dir.is_dir():
        for path in feed_dir.iterdir():
            if path.is_file() and path.suffix.lower() in {".html", ".json"}:
                path.unlink()
                print(f"Removed generated feed: {path.relative_to(root)}")

    # The catalog is generated from Obtainium entries and releases.
    catalog = root / "docs" / "index.html"
    if catalog.is_file():
        catalog.unlink()
        print("Removed generated docs/index.html")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("cleanup_old", "full_reset"), required=True)
    parser.add_argument("--releases", required=True)
    parser.add_argument("--tags", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    entries = config.get("patch_list", [])
    slug_pairs = {}
    for entry in entries:
        slug = str(entry.get("slug") or entry.get("app_name") or "").strip().lower()
        if slug:
            slug_pairs[slug] = (str(entry.get("app_name", "")), str(entry.get("source", "")))

    releases = load_pages(args.releases)
    tag_refs = load_pages(args.tags)
    tags = {str(x.get("ref", "")).removeprefix("refs/tags/") for x in tag_refs}

    def classify_tag(tag):
        for slug in sorted(slug_pairs, key=len, reverse=True):
            if tag.startswith(slug + "-v"):
                return slug, "release"
            if tag.startswith("dev-" + slug + "-"):
                return slug, "prerelease"
        return None

    app_releases = []
    keep_by_channel = {}
    for release in releases:
        tag = str(release.get("tag_name") or "")
        matched = None
        for slug in slug_pairs:
            asset_names = {str(a.get("name", "")).lower() for a in release.get("assets", [])}
            if f"manifest-{slug}.json" in asset_names or f"manifest-dev-{slug}.json" in asset_names:
                channel = "prerelease" if release.get("prerelease") or tag.startswith("dev-") else "release"
                matched = (slug, channel)
                break
        if matched is None:
            matched = classify_tag(tag)
        if matched is None:
            continue
        item = {"tag": tag, "slug": matched[0], "channel": matched[1],
                "published_at": release.get("published_at") or release.get("created_at") or ""}
        app_releases.append(item)
        key = matched
        current = keep_by_channel.get(key)
        if current is None or item["published_at"] > current["published_at"]:
            keep_by_channel[key] = item

    if args.mode == "full_reset":
        delete_releases = app_releases
        keep_tags = set()
    else:
        delete_releases = [
            item for item in app_releases
            if keep_by_channel[(item["slug"], item["channel"])]["tag"] != item["tag"]
        ]
        keep_tags = {item["tag"] for item in keep_by_channel.values()}

    delete_release_tags = {item["tag"] for item in delete_releases}
    delete_tags = set()
    for tag in tags:
        if tag == "updater-patch":
            continue
        classified = classify_tag(tag)
        if not classified:
            continue
        if args.mode == "full_reset" or tag not in keep_tags:
            delete_tags.add(tag)

    print(f"MODE: {args.mode}")
    print(f"App releases found: {len(app_releases)}")
    print(f"Releases to delete: {len(delete_releases)}")
    for item in sorted(delete_releases, key=lambda x: (x["slug"], x["channel"], x["tag"])):
        print(f"  DELETE RELEASE [{item['channel']}] {item['tag']}")
    if args.mode == "cleanup_old":
        for item in sorted(keep_by_channel.values(), key=lambda x: (x["slug"], x["channel"])):
            print(f"  KEEP [{item['channel']}] {item['tag']}")
    print(f"App tags to delete (including orphan tags): {len(delete_tags)}")
    for tag in sorted(delete_tags):
        print(f"  DELETE TAG {tag}")
    print("Infrastructure tag preserved: updater-patch")
    if not args.apply:
        print("Preview only; no releases, tags, or files changed.")
        return

    for item in sorted(delete_releases, key=lambda x: x["tag"]):
        subprocess.run(
            ["gh", "release", "delete", item["tag"], "--repo",
             os.environ["GITHUB_REPOSITORY"], "--yes", "--cleanup-tag"],
            check=True,
        )
        print(f"Deleted release: {item['tag']}")

    repo = os.environ["GITHUB_REPOSITORY"]
    for tag in sorted(delete_tags - delete_release_tags):
        result = subprocess.run(
            ["gh", "api", "-X", "DELETE", f"repos/{repo}/git/refs/tags/{tag}"],
            text=True, capture_output=True,
        )
        if result.returncode and "Not Found" not in (result.stderr + result.stdout):
            raise RuntimeError(f"Could not delete tag {tag}: {result.stderr or result.stdout}")
        print(f"Deleted orphan tag: {tag}")

    if args.mode == "full_reset":
        changed = False
        for entry in entries:
            if "last_channel" in entry:
                del entry["last_channel"]
                changed = True
        if changed:
            CONFIG.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print("Reset last_channel publication markers in patch-config.json")

        reset_generated_state()

    print("Release management completed.")


if __name__ == "__main__":
    main()
