#!/usr/bin/env python3
"""Generate Obtainium entries from the shared manifest and per-app manifests."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATCH_CONFIG = ROOT / "patch-config.json"
OUTPUT = ROOT / "obtainium-apps.json"
SHARED_MANIFEST = ROOT / "manifest.json"
WPS_MANIFEST = ROOT / "manifest-wps.json"
REPO_URL = "https://github.com/ZiTLi/AutoBuilds-APK"

APP_TITLES = {
    "wps-office": "WPS Office",
    "google-photos": "Google Photos",
    "youtube": "YouTube",
    "youtube-music": "YouTube Music",
}
SOURCE_LABELS = {
    "ginarena": "GinaArena",
    "akash-sriram": "Akash-Sriram",
    "rvx": "RVX",
}

def read_entries(path: Path) -> list[dict]:
    if not path.is_file():
        raise FileNotFoundError(f"Required manifest is missing: {path.name}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    entries = payload.get("entries", {})
    if isinstance(entries, dict):
        return list(entries.values())
    if isinstance(entries, list):
        return entries
    raise ValueError(f"{path.name}: manifest entries must be an object or array")

def main() -> None:
    config = json.loads(PATCH_CONFIG.read_text(encoding="utf-8"))
    patch_list = config.get("patch_list")
    if not isinstance(patch_list, list):
        raise ValueError("patch-config.json must contain a patch_list array")

    shared_entries = read_entries(SHARED_MANIFEST)
    wps_entries = read_entries(WPS_MANIFEST)
    apps: list[dict] = []
    seen: set[tuple[str, str]] = set()

    for item in patch_list:
        app_name = str(item.get("app_name", "")).strip().lower()
        source = str(item.get("source", "")).strip().lower()
        key = (app_name, source)
        if not app_name or not source or key in seen:
            raise ValueError(f"Invalid or duplicate patch-config entry: {item!r}")
        seen.add(key)

        # WPS has its own release history; the other apps remain on legacy latest.
        manifest_entries = (
            wps_entries if key == ("wps-office", "ginarena") else shared_entries
        )
        matching = [
            entry for entry in manifest_entries
            if isinstance(entry, dict)
            and str(entry.get("app_name", "")).strip().lower() == app_name
            and str(entry.get("source", "")).strip().lower() == source
        ]
        if not matching:
            raise ValueError(f"No manifest build records found for {app_name}/{source}")

        package_ids = {str(entry.get("package_id") or "").strip() for entry in matching}
        if "" in package_ids or len(package_ids) != 1:
            raise ValueError(
                f"Missing/conflicting Package IDs for {app_name}/{source}: {sorted(package_ids)}"
            )

        apk_regex = (
            "^" + re.escape(app_name) + "-v.*-" + re.escape(source) + r"-v.*\.apk$"
        )
        settings = {
            "apkFilterRegEx": apk_regex,
            "autoApkFilterByArch": True,
            "installerMode": "system",
        }
        if key == ("wps-office", "ginarena"):
            settings["filterReleaseTitlesByRegEx"] = r"^WPS Office \d.* v\d"
            settings["releaseTitleAsVersion"] = True
            settings["verifyLatestTag"] = False

        title = APP_TITLES.get(app_name) or app_name.replace("-", " ").title()
        source_label = SOURCE_LABELS.get(source) or source.replace("-", " ").title()
        apps.append({
            "id": next(iter(package_ids)),
            "url": REPO_URL,
            "author": "ZiTLi",
            "name": f"{title} ({source_label})",
            "additionalSettings": json.dumps(
                settings, ensure_ascii=False, separators=(",", ":")
            ),
        })

    if not apps:
        raise ValueError("patch-config.json contains no active applications")
    OUTPUT.write_text(
        json.dumps(apps, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Generated {OUTPUT.name}: {len(apps)} active entries")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
