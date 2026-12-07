"""Download cache: never fetch the same app APK or patch/CLI file twice.

A build can need the same file many times: the patch-release fallback retries
the same app version against up to 20 patch releases, the ABI fallback runs
the whole build again, and the daily run retries an app that was skipped
yesterday. Every one of those used to download the APK (100-300 MB, through
FlareSolverr) again.

Files live under ``DOWNLOAD_CACHE_DIR`` (default ``~/.cache/autobuilds``):

- ``apks/<app>/<arch>/<version>[@<versionCode>]/<file>`` plus ``meta.json``
  (the app release dates for the release notes);
- ``resources/<sha256 of url>/<file>`` for release assets (patches, CLI,
  APKEditor). Release asset URLs name their tag, so the content is fixed.

The workflows keep the folder between runs with actions/cache. A hit is
copied into the working directory, because the build renames, merges and
deletes its input. ``DOWNLOAD_CACHE=off`` turns the cache off.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from pathlib import Path

KEEP_APK_VERSIONS = 3
RESOURCE_MAX_AGE_DAYS = 14


def root() -> Path | None:
    if (os.environ.get("DOWNLOAD_CACHE") or "").strip().lower() in {"off", "0", "false", "no"}:
        return None
    return Path(os.environ.get("DOWNLOAD_CACHE_DIR") or "~/.cache/autobuilds").expanduser()


def _safe(part: str) -> str:
    return "".join(c if c.isalnum() or c in "._-" else "_" for c in str(part)) or "_"


def _apk_dir(app: str, version: str, arch: str, version_code: int | None) -> Path | None:
    base = root()
    if base is None or not version:
        return None
    leaf = _safe(version) + (f"@{version_code}" if version_code else "")
    return base / "apks" / _safe(app) / _safe(arch) / leaf


def _copy_out(cached: Path, dest_dir: Path = Path(".")) -> Path:
    target = dest_dir / cached.name
    shutil.copy2(cached, target)
    now = time.time()
    os.utime(cached.parent, (now, now))
    return target


def get_apk(app: str, version: str, arch: str, version_code: int | None = None):
    """(copy of the cached APK in the working directory, metadata) or (None, {})."""
    folder = _apk_dir(app, version, arch, version_code)
    if folder is None or not folder.is_dir():
        return None, {}
    files = [p for p in folder.iterdir() if p.is_file() and p.name != "meta.json"]
    if len(files) != 1 or files[0].stat().st_size == 0:
        return None, {}
    meta = {}
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    logging.info(f"♻️ Using cached download of {app} v{version} ({arch}): {files[0].name}")
    return _copy_out(files[0]), meta


def discard_apk(app: str, version: str, arch: str, version_code: int | None = None) -> None:
    """Remove a cached APK that failed post-download verification."""
    folder = _apk_dir(app, version, arch, version_code)
    if folder is not None:
        shutil.rmtree(folder, ignore_errors=True)


def put_apk(app: str, version: str, arch: str, version_code: int | None,
            path: Path, metadata: dict | None = None) -> None:
    folder = _apk_dir(app, version, arch, version_code)
    if folder is None or not Path(path).is_file():
        return
    try:
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        shutil.copy2(path, folder / Path(path).name)
        (folder / "meta.json").write_text(json.dumps(metadata or {}, ensure_ascii=False), encoding="utf-8")
        _prune_versions(folder.parent)
    except Exception as e:
        logging.warning(f"Could not cache {path}: {e}")


def _prune_versions(arch_dir: Path, keep: int = KEEP_APK_VERSIONS) -> None:
    versions = sorted((p for p in arch_dir.iterdir() if p.is_dir()),
                      key=lambda p: p.stat().st_mtime, reverse=True)
    for old in versions[keep:]:
        shutil.rmtree(old, ignore_errors=True)


def _resource_dir(url: str) -> Path | None:
    base = root()
    if base is None or not cacheable_url(url):
        return None
    return base / "resources" / hashlib.sha256(url.encode()).hexdigest()[:32]


def cacheable_url(url: str) -> bool:
    """Release assets only: their URL names the release tag, so they never change."""
    return "/releases/download/" in (url or "")


def get_resource(url: str, name: str | None = None) -> Path | None:
    folder = _resource_dir(url)
    if folder is None or not folder.is_dir():
        return None
    files = [p for p in folder.iterdir() if p.is_file() and p.name != ".url"]
    if len(files) != 1 or files[0].stat().st_size == 0:
        return None
    logging.info(f"♻️ Using cached {files[0].name}")
    target = Path(name) if name else Path(files[0].name)
    shutil.copy2(files[0], target)
    now = time.time()
    os.utime(folder, (now, now))
    return target


def put_resource(url: str, path: Path) -> None:
    folder = _resource_dir(url)
    if folder is None or not Path(path).is_file():
        return
    try:
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        shutil.copy2(path, folder / Path(path).name)
        (folder / ".url").write_text(url, encoding="utf-8")
    except Exception as e:
        logging.warning(f"Could not cache {path}: {e}")


def prune_below_published(app: str, published_app: str, patch_repo: str,
                          published_patch: str) -> None:
    """Drop cached files the automatic build will never use again: this app's
    APK versions below the published one, and this source's patch releases
    below the published patch version (src/release_floor.py)."""
    from src import release_floor, utils
    base = root()
    if base is None:
        return
    if published_app:
        app_dir = base / "apks" / _safe(app)
        for version_dir in (app_dir.glob("*/*") if app_dir.is_dir() else []):
            version = version_dir.name.split("@", 1)[0]
            if release_floor.compare_app_versions(version, published_app) == -1:
                logging.info(f"Cache: dropping {app} v{version} (below published v{published_app})")
                shutil.rmtree(version_dir, ignore_errors=True)
    resources = base / "resources"
    prefix = f"https://github.com/{patch_repo}/releases/download/".lower() if patch_repo else ""
    if not (published_patch and prefix and resources.is_dir()):
        return
    for entry in resources.iterdir():
        try:
            url = (entry / ".url").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if not url.lower().startswith(prefix):
            continue
        tag = url[len(prefix):].split("/", 1)[0]
        if release_floor.compare_patch_versions(tag, published_patch) == -1:
            logging.info(f"Cache: dropping {patch_repo} {tag} (below published patches v{published_patch})")
            shutil.rmtree(entry, ignore_errors=True)


def prune_resources(max_age_days: int = RESOURCE_MAX_AGE_DAYS) -> None:
    base = root()
    folder = base / "resources" if base else None
    if folder is None or not folder.is_dir():
        return
    cutoff = time.time() - max_age_days * 86400
    for entry in folder.iterdir():
        if entry.is_dir() and entry.stat().st_mtime < cutoff:
            shutil.rmtree(entry, ignore_errors=True)
