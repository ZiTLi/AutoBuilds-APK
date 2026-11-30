#!/usr/bin/env python3
"""Generate Obtainium's import list from the active patch-config.json entries.

The HTML import page reads obtainium-apps.json directly (cache disabled), so
updating this JSON also refreshes the page's displayed list without rebuilding
the static HTML page.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATCH_CONFIG = ROOT / "patch-config.json"
OUTPUT = ROOT / "obtainium-apps.json"
MANIFEST = ROOT / "manifest.json"
REPO_URL = "https://github.com/ZiTLi/AutoBuilds-APK"
RELEASE_URL = "https://github.com/ZiTLi/AutoBuilds-APK/releases/tag/latest"

# Only display names are static. Android Package IDs always come from the
# package embedded in the final built APK and recorded in manifest.json.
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


def main():
    config = json.loads(PATCH_CONFIG.read_text(encoding="utf-8"))
    patch_list = config.get("patch_list")
    if not isinstance(patch_list, list):
        raise ValueError("patch-config.json must contain a patch_list array")

    if not MANIFEST.is_file():
        raise FileNotFoundError(
            "manifest.json is required. Download it from the latest GitHub Release "
            "before generating Obtainium entries."
        )
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    entries = manifest.get("entries", {})
    if isinstance(entries, list):
        manifest_entries = entries
    elif isinstance(entries, dict):
        manifest_entries = list(entries.values())
    else:
        raise ValueError("manifest.json entries must be an object or array")

    apps = []
    seen = set()
    for item in patch_list:
        app_name = str(item.get("app_name", "")).strip().lower()
        source = str(item.get("source", "")).strip().lower()
        if not app_name or not source:
            raise ValueError(f"Invalid patch-config entry: {item!r}")

        key = (app_name, source)
        if key in seen:
            raise ValueError(f"Duplicate patch-config entry: {app_name}/{source}")
        seen.add(key)

        # Friendly labels are optional. New apps and patch sources are
        # included automatically without adding Package ID metadata here.
        title = APP_TITLES.get(app_name) or app_name.replace("-", " ").title()
        source_label = SOURCE_LABELS.get(source) or source.replace("-", " ").title()

        matching = [
            entry for entry in manifest_entries
            if isinstance(entry, dict)
            and str(entry.get("app_name", "")).strip().lower() == app_name
            and str(entry.get("source", "")).strip().lower() == source
        ]
        if not matching:
            raise ValueError(
                f"No manifest build records found for {app_name}/{source}; "
                "refusing to guess its Package ID."
            )
        package_ids = {
            str(entry.get("package_id") or "").strip()
            for entry in matching
        }
        if "" in package_ids:
            raise ValueError(
                f"Missing package_id in one or more manifest architectures for "
                f"{app_name}/{source}; rebuild the app before syncing Obtainium."
            )
        if len(package_ids) != 1:
            raise ValueError(
                f"Conflicting Package IDs for {app_name}/{source}: "
                f"{sorted(package_ids)}. Obtainium cannot safely choose one."
            )
        package_id = next(iter(package_ids))

        # Matches this repository's release APK naming convention:
        # <app>-v<app-version>-<source>-v<patch-version>.apk
        apk_regex = (
            "^"
            + re.escape(app_name)
            + "-v.*-"
            + re.escape(source)
            + "-v.*\\.apk$"
        )
        settings = {
            "apkFilterRegEx": apk_regex,
            "autoApkFilterByArch": True,
        }
        app_url = REPO_URL
        override_source = None

        # WPS is published on the shared GitHub Release page. Its filename
        # contains both the upstream app version and the Morphe patch version:
        # wps-office-v<app-version>-ginarena-v<patch-version>.apk
        # Track both parts so an update to either one changes Obtainium's
        # version. The APK filter is intentionally unanchored because HTML
        # source links are absolute URLs, not bare asset filenames.
        if app_name == "wps-office" and source == "ginarena":
            settings.update({
                "apkFilterRegEx": (
                    rf"{re.escape(app_name)}-v.*-{re.escape(source)}-v.*\\.apk$"
            ),
                "versionExtractionRegEx": (
                    rf"{re.escape(app_name)}-v([^/]+)-{re.escape(source)}-v([^/]+)\\.apk$"
                ),
                "matchGroupToUse": "$1v$2",
                "versionDetection": False,
                "installerMode": "system",
            })
            app_url = RELEASE_URL
            override_source = "HTML"

        app_entry = {
            "id": package_id,
            "url": app_url,
            "author": "ZiTLi",
            "name": f"{title} ({source_label})",
            # Obtainium's import schema expects additionalSettings as
            # a JSON-encoded string, not a nested JSON object.
            "additionalSettings": json.dumps(
                settings, ensure_ascii=False, separators=(",", ":")
            ),
        }
        if override_source:
            app_entry["overrideSource"] = override_source
        apps.append(app_entry)

    if not apps:
        raise ValueError("patch-config.json contains no active applications")

    rendered = json.dumps(apps, ensure_ascii=False, indent=2) + "\n"
    current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else None
    if current == rendered:
        print(f"Obtainium list is already up to date ({len(apps)} entries).")
        return

    OUTPUT.write_text(rendered, encoding="utf-8")
    print(f"Updated obtainium-apps.json with {len(apps)} active entries:")
    for app in apps:
        print(f"  - {app['name']} [{app['id']}]")


if __name__ == "__main__":
    main()
