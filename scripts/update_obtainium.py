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
REPO_URL = "https://github.com/ZiTLi/AutoBuilds-APK"

# Obtainium needs Android package IDs. Keep these explicit rather than
# guessing: an unknown app must fail the workflow instead of silently
# publishing an incomplete import list.
APP_METADATA = {
    "wps-office": {"package": "cn.wps.moffice_eng", "title": "WPS Office"},
    "google-photos": {
        "package": "com.google.android.apps.photos",
        "title": "Google Photos",
    },
    "youtube": {"package": "com.google.android.youtube", "title": "YouTube"},
    "youtube-music": {
        "package": "com.google.android.apps.youtube.music",
        "title": "YouTube Music",
    },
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

        metadata = APP_METADATA.get(app_name)
        source_label = SOURCE_LABELS.get(source)
        if metadata is None or source_label is None:
            raise ValueError(
                "Missing Obtainium metadata for "
                f"{app_name}/{source}. Add its Android package/title to "
                "APP_METADATA and its display label to SOURCE_LABELS in "
                "scripts/update_obtainium.py."
            )

        # Matches this repository's release APK naming convention:
        # <app>-v<app-version>-<source>-v<patch-version>.apk
        apk_regex = (
            "^"
            + re.escape(app_name).replace("-", r"\\-")
            + "-v.*-"
            + re.escape(source).replace("-", r"\\-")
            + "-v.*\\.apk$"
        )
        settings = {
            "apkFilterRegEx": apk_regex,
            "autoApkFilterByArch": True,
        }
        apps.append(
            {
                "id": metadata["package"],
                "url": REPO_URL,
                "author": "ZiTLi",
                "name": f"{metadata['title']} ({source_label})",
                "additionalSettings": json.dumps(
                    settings, ensure_ascii=False, separators=(",", ":")
                ),
            }
        )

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
