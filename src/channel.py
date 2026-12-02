"""Shared channel rules for automatic and developer APK releases."""
from __future__ import annotations

import re


def normalize_channel(value: str | None) -> str:
    channel = (value or "auto").strip().lower()
    if channel not in {"auto", "dev"}:
        raise ValueError(f"Unsupported release channel: {value!r}")
    return channel


def is_auto_entry(entry: dict) -> bool:
    # Backward compatibility: entries created before the channel field are AUTO.
    value = entry.get("auto", True)
    if not isinstance(value, bool):
        raise ValueError(
            f"patch-config auto must be boolean for {entry.get('app_name')}/{entry.get('source')}"
        )
    return value


def channel_for_entry(entry: dict) -> str:
    return "auto" if is_auto_entry(entry) else "dev"


def manifest_asset_name(app: str, source: str, channel: str) -> str:
    channel = normalize_channel(channel)
    prefix = "manifest-" if channel == "auto" else "manifest-dev-"
    return f"{prefix}{app}-{source}.json"


def release_tag(app: str, app_version: str, patch_version: str, channel: str) -> str:
    channel = normalize_channel(channel)
    base = f"{app}-v{app_version}-v{patch_version}"
    return base if channel == "auto" else f"dev-{base}"


def release_title(base_title: str, channel: str) -> str:
    return base_title if normalize_channel(channel) == "auto" else f"{base_title} DEV"


def apk_filename(app: str, app_version: str, source: str, patch_version: str, channel: str) -> str:
    suffix = "-dev" if normalize_channel(channel) == "dev" else ""
    return f"{app}-v{app_version}-{source}-v{patch_version}{suffix}.apk"


def release_matches_channel(tag: str, channel: str) -> bool:
    channel = normalize_channel(channel)
    return tag.startswith("dev-") if channel == "dev" else not tag.startswith("dev-")


def validate_unique_package_ids(entries: list[dict]) -> None:
    owners: dict[str, tuple[str, str]] = {}
    for item in entries:
        package_id = str(item.get("package_id") or item.get("id") or "").strip()
        if not package_id:
            continue
        pair = (str(item.get("app_name", "")), str(item.get("source", "")))
        previous = owners.get(package_id)
        if previous and previous != pair:
            raise ValueError(
                f"Package ID {package_id!r} is shared by {previous[0]}/{previous[1]} "
                f"and {pair[0]}/{pair[1]}"
            )
        owners[package_id] = pair


def extract_patch_version(apk_name: str, app: str, source: str, channel: str) -> str:
    """Extract the patch version and verify the APK filename's channel."""
    channel = normalize_channel(channel)
    stem = apk_name[:-4] if apk_name.lower().endswith(".apk") else apk_name
    prefix = f"{app}-v"
    marker = f"-{source}-v"
    if not stem.startswith(prefix):
        raise ValueError(f"Unexpected APK filename for {app}: {apk_name}")
    app_and_source, separator, patch_version = stem[len(prefix):].partition(marker)
    if not separator or not app_and_source or not patch_version:
        raise ValueError(f"Unexpected APK filename for {app}/{source}: {apk_name}")
    is_dev_name = patch_version.endswith("-dev")
    if is_dev_name:
        patch_version = patch_version[:-4]
    if (channel == "dev") != is_dev_name:
        raise ValueError(
            f"APK channel mismatch: {apk_name} is "
            f"{'dev' if is_dev_name else 'auto'}, expected {channel}"
        )
    if not patch_version:
        raise ValueError(f"Empty patch version in APK filename: {apk_name}")
    return patch_version
