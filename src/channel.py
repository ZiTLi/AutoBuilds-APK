"""Shared channel rules for Release and Pre-release APK publications.

Two channels, stored as "release" and "prerelease" (patch-config "channel" and
"last_channel", manifests, the feed JSON read by the in-app updater, build
journals):

* "release"    -> a normal GitHub release;
* "prerelease" -> a GitHub release marked as pre-release.

The old values "auto" and "dev" (and patch-config's "auto": true/false) are
still read, since published manifests and installed apps carry them.

Both channels use the same public names: tag <slug>-v<app>-v<patches>, APK
<slug>-v<app>-v<patches>.apk, manifest manifest-<slug>.json, title without a
channel suffix. Releases published before the rename carry the old
Pre-release names (tag dev-..., APK ...-dev.apk, manifest-dev-<slug>.json) and
are still recognised as Pre-release.
"""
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


RELEASE = "release"
PRERELEASE = "prerelease"
CHANNELS = (RELEASE, PRERELEASE)
_CHANNEL_ALIASES = {
    "release": RELEASE, "auto": RELEASE,
    "prerelease": PRERELEASE, "pre-release": PRERELEASE, "dev": PRERELEASE,
}
_CHANNEL_LABELS = {RELEASE: "Release", PRERELEASE: "Pre-release"}
LEGACY_PRERELEASE_TAG_PREFIX = "dev-"


def normalize_channel(value: str | None) -> str:
    """Channel id: "release" or "prerelease" (old "auto"/"dev" accepted)."""
    channel = _CHANNEL_ALIASES.get((value or RELEASE).strip().lower())
    if channel is None:
        raise ValueError(f"Unsupported release channel: {value!r}")
    return channel


def channel_id(value: str | None) -> str:
    """normalize_channel() for stored data: an unknown value is kept as is
    instead of failing (journals must never break a build)."""
    try:
        return normalize_channel(value)
    except ValueError:
        return str(value).strip().lower()


def env_channel() -> str:
    """Channel of this build job ($CHANNEL, release by default)."""
    return normalize_channel(os.environ.get("CHANNEL") or RELEASE)


def other_channel(channel: str | None) -> str:
    return RELEASE if normalize_channel(channel) == PRERELEASE else PRERELEASE


def channel_label(channel: str | None) -> str:
    """Public name of a channel: "Release" or "Pre-release"."""
    return _CHANNEL_LABELS[normalize_channel(channel)]


def is_prerelease_channel(channel: str | None) -> bool:
    return normalize_channel(channel) == PRERELEASE


def channel_for_entry(entry: dict) -> str:
    """Channel of a patch-config entry: its "channel", or the old "auto"
    flag (true: release, false: prerelease); release when neither is set."""
    value = entry.get("channel")
    if value is not None:
        try:
            return normalize_channel(str(value))
        except ValueError:
            raise ValueError(
                f"patch-config channel must be release or prerelease for "
                f"{entry.get('app_name')}/{entry.get('source')}: {value!r}") from None
    auto = entry.get("auto", True)
    if not isinstance(auto, bool):
        raise ValueError(
            f"patch-config auto must be boolean for {entry.get('app_name')}/{entry.get('source')}"
        )
    return RELEASE if auto else PRERELEASE


def is_auto_entry(entry: dict) -> bool:
    """True for a Release entry (built by the daily run)."""
    return channel_for_entry(entry) == RELEASE


def manifest_asset_name(app: str, source: str, channel: str) -> str:
    """Manifest file published in a release of this pair (same for both channels)."""
    normalize_channel(channel)
    return f"manifest-{slug_for(app, source)}.json"


def manifest_asset_names(app: str, source: str, channel: str) -> list[str]:
    """Manifest names that identify a release of this pair in this channel:
    the current name, plus the old Pre-release name for releases made before."""
    names = [manifest_asset_name(app, source, channel)]
    if normalize_channel(channel) == PRERELEASE:
        names.append(f"manifest-dev-{slug_for(app, source)}.json")
    return names


def release_tag(app: str, app_version: str, patch_version: str, channel: str, source: str = "") -> str:
    normalize_channel(channel)
    return f"{slug_for(app, source)}-v{app_version}-v{patch_version}"


def release_title(base_title: str, channel: str) -> str:
    """The release title; the channel is shown by GitHub's Pre-release mark."""
    normalize_channel(channel)
    return base_title


def apk_filename(app: str, app_version: str, source: str, patch_version: str, channel: str) -> str:
    """<slug>-v<app version>-v<patch version>.apk for both channels: no source in
    the name, so Obtainium's filter keeps matching after a change of patch source."""
    normalize_channel(channel)
    return f"{slug_for(app, source)}-v{app_version}-v{patch_version}.apk"


_APK_NAME_RE = re.compile(r"^(?P<app>\d[^/]*?)-v(?P<patch>\d[^/]*)$")


def split_apk_name(apk_name: str, app: str, source: str) -> tuple[str, str, bool] | None:
    """(app version, patch version, old Pre-release name) of a build output of
    this pair, or None. The flag is True only for the old "-dev.apk" names."""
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


def release_channel(release: dict) -> str:
    """Channel of a GitHub release: "prerelease" when GitHub marks it as a
    pre-release or its tag has the old "dev-" prefix, otherwise "release"."""
    tag = str(release.get("tag_name") or "")
    if release.get("prerelease") or tag.startswith(LEGACY_PRERELEASE_TAG_PREFIX):
        return PRERELEASE
    return RELEASE


def release_matches_channel(release: dict, channel: str) -> bool:
    return release_channel(release) == normalize_channel(channel)


def _asset_named(release: dict, names: list[str]) -> str | None:
    """The release's real asset name matching one of ``names``, letter case ignored
    (patch-config may spell a source with capitals, e.g. "Hoo")."""
    wanted = {n.lower() for n in names}
    for item in release.get("assets") or []:
        name = str(item.get("name", ""))
        if name.lower() in wanted:
            return name
    return None


def find_channel_release(releases: list[dict], app: str, source: str,
                         channel: str) -> tuple[dict | None, str]:
    """Newest published release of this pair in this channel and its manifest
    asset name; (None, current manifest name) when there is none."""
    names = manifest_asset_names(app, source, channel)
    candidates = []
    for release in releases:
        if release.get("draft") or not release_matches_channel(release, channel):
            continue
        asset = _asset_named(release, names)
        if asset:
            candidates.append((release.get("published_at") or "", release, asset))
    if not candidates:
        return None, names[0]
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1], candidates[0][2]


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


def build_patch_version(apk_name: str, app: str, source: str) -> str:
    """Patch version of a fresh build output of this pair.

    Both channels use the same file name, so everything after the second
    "-v" is the patch version (a bundle may itself be "1.0.0-dev")."""
    parts = split_apk_name(apk_name, app, source)
    if not parts or not parts[1]:
        raise ValueError(f"Unexpected APK filename for {app}/{source}: {apk_name}")
    _, patch_version, ends_in_dev = parts
    return f"{patch_version}-dev" if ends_in_dev else patch_version


def extract_patch_version(apk_name: str, app: str, source: str, channel: str) -> str:
    """Patch version of a published APK of this pair, from its file name.

    In the Pre-release channel a trailing "-dev" is the old channel suffix
    (releases made before the rename) and is dropped. Prefer the manifest
    entry's own "patch_version", which new publications record."""
    channel = normalize_channel(channel)
    patch_version = build_patch_version(apk_name, app, source)
    if channel == PRERELEASE and patch_version.endswith("-dev"):
        patch_version = patch_version[:-4]
    if not patch_version:
        raise ValueError(f"Empty patch version in APK filename: {apk_name}")
    return patch_version
