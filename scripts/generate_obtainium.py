#!/usr/bin/env python3
"""Generate Obtainium import entries from the active APK build configuration.

Source of truth:
- patch-config.json: active (app_name, source) build variants
- apps/*/<app_name>.json: Android package ID

The output keeps one Obtainium entry per app/source pair. APK architecture
selection remains delegated to Obtainium's autoApkFilterByArch option.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PATCH_CONFIG = ROOT / "patch-config.json"
APPS_DIR = ROOT / "apps"
OUTPUT = ROOT / "obtainium-apps.json"
REPO_URL = "https://github.com/ZiTLi/AutoBuilds-APK"
RELEASE_URL = "https://github.com/ZiTLi/AutoBuilds-APK/releases/tag/latest"
AUTHOR = "ZiTLi"

APP_LABELS = {
    "youtube": "YouTube",
    "youtube-music": "YouTube Music",
    "google-photos": "Google Photos",
    "wps-office": "WPS Office",
}
SOURCE_LABELS = {
    "anddea": "Anddea",
    "rvx": "RVX",
    "ginarena": "GinaArena",
    "akash-sriram": "Akash-Sriram",
}


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def package_id_for(app_name: str) -> str:
    """Find and validate the package ID from the app's provider config."""
    matches = sorted(APPS_DIR.glob(f"*/{app_name}.json"))
    package_ids = set()
    for path in matches:
        try:
            data = load_json(path)
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read app config {path.relative_to(ROOT)}: {exc}") from exc
        package = str(data.get("package") or data.get("package_name") or "").strip()
        if package:
            package_ids.add(package)

    if not package_ids:
        raise ValueError(
            f"No Android package ID found for '{app_name}' in apps/*/{app_name}.json"
        )
    if len(package_ids) != 1:
        raise ValueError(
            f"Conflicting package IDs for '{app_name}': {', '.join(sorted(package_ids))}"
        )
    return next(iter(package_ids))


def display_label(value: str, aliases: dict[str, str]) -> str:
    return aliases.get(value.lower(), value.replace("-", " ").replace("_", " ").title())


def generate() -> list[dict[str, str]]:
    config = load_json(PATCH_CONFIG)
    patch_list = config.get("patch_list")
    if not isinstance(patch_list, list):
        raise ValueError("patch-config.json must contain a 'patch_list' array")

    entries: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for item in patch_list:
        app = str(item.get("app_name") or "").strip()
        source = str(item.get("source") or "").strip()
        if not app or not source:
            raise ValueError(f"Invalid patch_list entry: {item!r}")

        key = (app, source)
        if key in seen:
            continue
        seen.add(key)

        package_id = package_id_for(app)
        # Current build output convention:
        # <app>-v<app-version>-<source>-v<patch-version>.apk
        apk_filter = (
            rf"^{re.escape(app)}-v.*-{re.escape(source)}-v.*\.apk$"
        )
        settings = {
            "apkFilterRegEx": apk_filter,
            "autoApkFilterByArch": True,
            "installerMode": "system",
        }
        app_label = display_label(app, APP_LABELS)
        source_label = display_label(source, SOURCE_LABELS)

        entry = {
            "id": package_id,
            "url": REPO_URL,
            "author": AUTHOR,
            "name": f"{app_label} ({source_label})",
            "additionalSettings": "",
        }

        # Pilot: use the shared GitHub Release page as an HTML source for WPS.
        # Extract both versions from the selected APK filename and combine
        # them so either an app update or a patch update changes the version.
        if app == "wps-office" and source == "ginarena":
            settings.update({
                # HTML source provides absolute asset URLs, so do not anchor
                # this filter to the beginning of the URL.
                "apkFilterRegEx": (
                    rf"{re.escape(app)}-v.*-{re.escape(source)}-v.*\.apk$"
                ),
                "versionExtractionRegEx": (
                    rf"{re.escape(app)}-v([^/]+)-{re.escape(source)}-v([^/]+)\.apk$"
                ),
                "matchGroupToUse": "$1v$2",
                "installerMode": "system",
                # Android's versionName contains only the app version, not the
                # patch version. Keep Obtainium's tracked composite version.
                "versionDetection": False,
            })
            entry["url"] = RELEASE_URL
            entry["overrideSource"] = "HTML"

        entry["additionalSettings"] = json.dumps(
            settings, ensure_ascii=False, separators=(",", ":")
        )
        entries.append(entry)

    if not entries:
        raise ValueError("No active app/source entries found; refusing to overwrite Obtainium list")
    return entries


def main() -> int:
    try:
        entries = generate()
        rendered = json.dumps(entries, ensure_ascii=False, indent=2) + "\n"
        OUTPUT.write_text(rendered, encoding="utf-8")
        print(f"Generated {OUTPUT.relative_to(ROOT)} with {len(entries)} app/source entries.")
        for entry in entries:
            print(f"  - {entry['name']} [{entry['id']}]")
        return 0
    except Exception as exc:
        print(f"ERROR: Obtainium generation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
