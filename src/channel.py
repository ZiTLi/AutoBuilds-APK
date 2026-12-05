"""Shared channel rules for automatic and developer APK releases."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

PATCH_CONFIG = Path(__file__).resolve().parents[1] / "patch-config.json"
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_slug_cache: dict = {"key": None, "map": {}}


def _slug_map() -> dict:
    """{(app, source): slug} from patch-config.json, read again when the file changes."""
    path = Path(os.environ.get("PATCH_CONFIG_PATH") or PATCH_CONFIG)
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return {}
    if _slug_cache["key"] != key:
        mapping = {}
        try:
            items = json.loads(path.read_text(encoding="utf-8")).get("patch_list") or []
        except Exception:
            items = []
        for item in items:
            app = str(item.get("app_name") or "").strip().lower()
            source = str(item.get("source") or "").strip().lower()
            if app and source:
                mapping[(app, source)] = entry_slug(item)
        _slug_cache.update(key=key, map=mapping)
    return _slug_cache["map"]


def entry_slug(entry: dict) -> str:
    """The public name of a patch-config entry: its Obtainium page, feed, release
    tags, manifest and APK file names. It never contains the patch source, so the
    source can change without breaking apps already imported into Obtainium.
    Defaults to the app name; an app built from two sources needs its own slug
    for the second entry (for example "youtube-morphe")."""
    slug = str(entry.get("slug") or entry.get("app_name") or "").strip().lower()
    return slug


def slug_for(app: str, source: str = "") -> str:
    """Public name of the app/source pair (see entry_slug); the app name when the
    pair is not in patch-config.json."""
    app_key = str(app or "").strip().lower()
    source_key = str(source or "").strip().lower()
    mapping = _slug_map()
    slug = mapping.get((app_key, source_key))
    if slug:
        return slug
    default = app_key
    if source_key and default in mapping.values():
        # Another source of this app owns the plain name.
        return f"{default}-{source_key}"
    return default


def validate_slugs(entries: list[dict]) -> None:
    """Every entry needs a unique, URL-safe public name."""
    owners: dict[str, tuple[str, str]] = {}
    for item in entries:
        slug = entry_slug(item)
        pair = (str(item.get("app_name", "")), str(item.get("source", "")))
        if not _SLUG_RE.match(slug):
            raise ValueError(f"Invalid slug {slug!r} for {pair[0]}/{pair[1]}")
        app = pair[0].strip().lower()
        if slug != app and not slug.startswith(app + "-"):
            # Build jobs collect "<app>-*.apk": the public name starts with the app name.
            raise ValueError(f"Slug {slug!r} of {pair[0]}/{pair[1]} must be {app!r} or start with {app + '-'!r}")
        if slug in owners:
            raise ValueError(
                f"Slug {slug!r} is used by {owners[slug][0]}/{owners[slug][1]} and {pair[0]}/{pair[1]}: "
                f'give one of them its own "slug" in patch-config.json')
        owners[slug] = pair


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
    return f"{prefix}{slug_for(app, source)}.json"


def release_tag(app: str, app_version: str, patch_version: str, channel: str, source: str = "") -> str:
    channel = normalize_channel(channel)
    base = f"{slug_for(app, source)}-v{app_version}-v{patch_version}"
    return base if channel == "auto" else f"dev-{base}"


def release_title(base_title: str, channel: str) -> str:
    return base_title if normalize_channel(channel) == "auto" else f"{base_title} DEV"


def apk_filename(app: str, app_version: str, source: str, patch_version: str, channel: str) -> str:
    """<slug>-v<app version>-v<patch version>[-dev].apk: no source in the name, so
    Obtainium's filter keeps matching after a change of patch source."""
    suffix = "-dev" if normalize_channel(channel) == "dev" else ""
    return f"{slug_for(app, source)}-v{app_version}-v{patch_version}{suffix}.apk"


_APK_NAME_RE = re.compile(r"^(?P<app>\d[^/]*?)-v(?P<patch>\d[^/]*)$")


def split_apk_name(apk_name: str, app: str, source: str) -> tuple[str, str, bool] | None:
    """(app version, patch version, dev) of a build output of this pair, or None."""
    stem = apk_name[:-4] if apk_name.lower().endswith(".apk") else apk_name
    prefix = f"{slug_for(app, source)}-v"
    if not stem.lower().startswith(prefix):
        return None
    match = _APK_NAME_RE.match(stem[len(prefix):])
    if not match:
        return None
    patch = match.group("patch")
    dev = patch.endswith("-dev")
    return match.group("app"), patch[:-4] if dev else patch, dev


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
    parts = split_apk_name(apk_name, app, source)
    if not parts or not parts[1]:
        raise ValueError(f"Unexpected APK filename for {app}/{source}: {apk_name}")
    _, patch_version, is_dev_name = parts
    if (channel == "dev") != is_dev_name:
        raise ValueError(
            f"APK channel mismatch: {apk_name} is "
            f"{'dev' if is_dev_name else 'auto'}, expected {channel}"
        )
    if not patch_version:
        raise ValueError(f"Empty patch version in APK filename: {apk_name}")
    return patch_version
