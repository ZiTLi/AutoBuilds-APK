import json
import os
import logging
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from src import (
    utils,
    apkpure,
    session,
    uptodown,
    aptoide,
    apkmirror,
    github,
    apkcombo,
    apkfab,
    codeberg,
    androidapksbox,
    telegram,
    download_cache,
)


class UnknownPatchCompatibilityError(ValueError):
    """Raised when the patch CLI cannot tell us which app versions the patches
    support. Building the store's latest in this situation risks shipping a
    build with silently skipped patches, so the build must fail loudly instead
    of falling back to latest."""


_rejected_abis: set[str] = set()

_TIMEZONE_NAME = "Europe/Kyiv"
_KYIV_TZ = ZoneInfo(_TIMEZONE_NAME)
_downloaded_at_by_path: dict[str, str] = {}
_last_apk_metadata: dict = {}
_last_patch_metadata: dict = {}


def local_now() -> str:
    """Return local Kyiv wall-clock time in the agreed manifest format."""
    return datetime.now(_KYIV_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _to_kyiv_time(value: str | None) -> str | None:
    """Convert a source timestamp to Kyiv wall-clock time; preserve date-only values."""
    if not value or value in ("?", "None"):
        return None
    raw = str(value).strip()
    if len(raw) == 10:
        try:
            datetime.strptime(raw, "%Y-%m-%d")
            return raw
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(_KYIV_TZ)
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def _timestamp_precision(value: str | None) -> str:
    if not value:
        return "unknown"
    raw = str(value).strip()
    if len(raw) == 10:
        return "day"
    if re.search(r":\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?$", raw):
        return "second"
    if re.search(r":\d{2}", raw):
        return "minute"
    return "unknown"


def get_apk_metadata() -> dict:
    return dict(_last_apk_metadata)


def get_patch_metadata() -> dict:
    return dict(_last_patch_metadata)


# Build-target preference order. A universal APK installs on every device, so
# it is always attempted first; arm64-v8a covers all current 64-bit devices and
# is the next best; armeabi-v7a is the last resort (32-bit only devices, and the
# single-ABI downloads some mirrors serve for a "universal" request).
ARCH_PRIORITY = ("universal", "arm64-v8a", "armeabi-v7a")

_ARCH_ALIASES = {
    "arm-v7a": "armeabi-v7a",
    "armv7": "armeabi-v7a",
    "armv7a": "armeabi-v7a",
    "arm64": "arm64-v8a",
    "aarch64": "arm64-v8a",
}

# How the last download picked its app version. "latest" means the patches were
# version-agnostic and the store's newest version was used, which the update
# planner needs to know to rebuild when the app (not the patches) updates.
_last_version_mode: str | None = None


def set_version_mode(mode: str) -> None:
    global _last_version_mode
    _last_version_mode = mode


def get_version_mode() -> str | None:
    return _last_version_mode


def normalize_arch(arch: str | None) -> str:
    """Return a canonical architecture name (defaults to ``universal``)."""
    value = (arch or "universal").strip().lower()
    if not value:
        return "universal"
    return _ARCH_ALIASES.get(value, value)


def fallback_arches(arch: str | None) -> list[str]:
    """Return the build targets to try, in order, after ``arch`` fails.

    ``universal`` degrades to ``arm64-v8a`` and then ``armeabi-v7a``;
    ``arm64-v8a`` degrades to ``armeabi-v7a``. Unknown targets have no
    fallback, so an explicitly requested architecture stays explicit.
    """
    value = normalize_arch(arch)
    if value not in ARCH_PRIORITY:
        return []
    return list(ARCH_PRIORITY[ARCH_PRIORITY.index(value) + 1:])


def clear_rejected_abis() -> None:
    _rejected_abis.clear()


def record_rejected_abis(abis) -> None:
    for abi in abis or ():
        norm = utils._normalize_abi(abi)
        if norm in utils.KNOWN_ABIS and norm not in ("x86", "x86_64"):
            _rejected_abis.add(norm)


def get_rejected_abis() -> set[str]:
    return set(_rejected_abis)


# Circuit breaker for mirror sites that are currently rejecting requests
# (observed: APKMirror returning HTTP 403 on every variant for a whole job,
# which used to be retried for every candidate app version before the build
# ever reached a mirror that actually had the file). Two consecutive 403s
# from a platform disable it for the rest of this process; any successful
# download resets the counter, since a mirror can also recover mid-job.
_PLATFORM_DISABLE_THRESHOLD = 2
_platform_failure_counts: dict[str, int] = {}


def _is_http_403(error: Exception) -> bool:
    return "403" in str(error)


def record_platform_outcome(platform: str, *, failed_with_403: bool) -> None:
    if failed_with_403:
        _platform_failure_counts[platform] = _platform_failure_counts.get(platform, 0) + 1
    else:
        _platform_failure_counts[platform] = 0


def platform_disabled(platform: str) -> bool:
    return _platform_failure_counts.get(platform, 0) >= _PLATFORM_DISABLE_THRESHOLD


def reset_platform_breaker() -> None:
    """Clear all per-platform failure counts. Call once per app build so one
    app's dead mirror doesn't disable that mirror for the next app too."""
    _platform_failure_counts.clear()


def set_apk_metadata(metadata: dict) -> None:
    """Restore the app release dates of a cached download (src/download_cache.py)."""
    global _last_apk_metadata
    _last_apk_metadata = dict(metadata or {})


def download_resource(url: str, name: str = None) -> Path:
    cached = download_cache.get_resource(url, name)
    if cached is not None:
        _downloaded_at_by_path[str(cached)] = local_now()
        return cached
    last_error = None
    for attempt in range(2):
        filepath = Path(name) if name else None
        try:
            res = session.get(url, stream=True, timeout=180)
            res.raise_for_status()
            final_url = res.url

            if not name:
                name = utils.extract_filename(res, fallback_url=final_url)

            filepath = Path(name)
            total_size = int(res.headers.get('content-length', 0))
            downloaded_size = 0

            with filepath.open("wb") as file:
                for chunk in res.iter_content(chunk_size=8192):
                    if chunk:
                        file.write(chunk)
                        downloaded_size += len(chunk)

            logging.info(
                f"URL: {final_url} [{downloaded_size}/{total_size}] -> \"{filepath}\" [1]"
            )
            _downloaded_at_by_path[str(filepath)] = local_now()
            download_cache.put_resource(url, filepath)
            return filepath
        except Exception as e:
            last_error = e
            if filepath and filepath.exists():
                filepath.unlink(missing_ok=True)
            if attempt == 0:
                logging.warning(f"Download reset for {url} ({e}); retrying once...")
                time.sleep(2)
                continue
            raise last_error

# Tools (CLI patches) are immutable within one build process. The ABI fallback
# may call run_build several times, so cache them instead of re-downloading the
# whole patch bundle for every architecture attempt. Keyed by (source, patch
# release tag) so a patch-release fallback (a different release than the
# source file's own tag) does not reuse a different release's cached files.
_required_cache: dict[tuple[str, str | None], tuple[list[Path], str]] = {}

# How many of a source's own patch releases (newest first, dev builds
# included) the build will fall back through when every supported app
# version fails to patch against the current one. Bounded so a patch bundle
# that is simply broken cannot turn one app's build into an unbounded sweep
# of that repo's release history.
MAX_PATCH_RELEASES = 3
# Automatic builds (RELEASE_POLICY set) look further back: dev-heavy repos
# such as MorpheApp/morphe-patches publish 5-25 dev builds between two stable
# releases. Releases below the published patch version are dropped before any
# download, and pairs that already failed are skipped (src/failed_pairs.py),
# so the deeper search costs little.
MAX_PATCH_RELEASES_AUTO = 20


def _is_tool_entry(repo_info: dict) -> bool:
    """True for the CLI/tool entry in a sources/*.json list (e.g. morphe-cli,
    morphe-desktop, revanced-cli); false for the patches entry. Unlike the
    post-download 'is this a patch asset' check further below, this must
    work BEFORE downloading anything, so it cannot rely on the asset
    filename -- some patch repos (e.g. akash-sriram's morphe-google-photos)
    have a repo name that does not contain the word 'patch' at all."""
    if (repo_info.get("role") or "").strip().lower() == "tool":
        return True
    repo = (repo_info.get("repo") or repo_info.get("project") or "").lower()
    return "cli" in repo or "desktop" in repo


def get_patch_release_candidates(source: str, limit: int = MAX_PATCH_RELEASES) -> list[dict | None]:
    """Return up to `limit` releases (newest first, any kind) for this
    source's patch repo, for the patch-release fallback chain.

    A single-element [None] means "no override available" -- a non-GitHub
    provider, a bundle-format source, a source with no distinct patch entry,
    or a failed lookup -- in which case the caller should use the existing
    tag-based lookup in download_required unchanged.
    """
    source_path = utils.find_config_file(Path("sources"), source)
    if source_path is None:
        return [None]
    try:
        with source_path.open() as json_file:
            repos_info = json.load(json_file)
    except Exception:
        return [None]

    if not isinstance(repos_info, list) or len(repos_info) < 2:
        return [None]

    patch_entry = None
    for repo_info in repos_info[1:]:
        if not _is_tool_entry(repo_info):
            patch_entry = repo_info
            break
    if not patch_entry:
        return [None]

    provider = (patch_entry.get("provider") or "github").lower().strip()
    user, repo = patch_entry.get("user"), patch_entry.get("repo")
    raw_tag = patch_entry.get("tag")
    tag = "latest" if raw_tag is None else str(raw_tag).strip()
    if provider != "github" or not user or not repo:
        return [None]
    stable_only = False
    if tag == "latest" and (os.environ.get("RELEASE_POLICY") or "").strip():
        # Automatic builds (RELEASE_POLICY set, see src/release_floor.py) may
        # fall back to the previous stable releases of a "latest" source when
        # the newest one builds nothing new; the release floor stops them
        # from going below the published patch version. Pre-releases stay
        # out: "latest" never meant dev builds.
        stable_only = True
    elif tag not in ("", "dev", "prerelease"):
        # A pinned tag ("latest", or an exact version) is an explicit choice
        # to use exactly that one release. The fallback chain only applies
        # to sources that already opted into "whatever is newest" (tag ""),
        # so an app someone pinned to a stable release never gets silently
        # downgraded to -- or retried against -- an older or dev build.
        return [None]

    if stable_only:
        releases = [
            # A full page: repos such as MorpheApp/morphe-patches publish a
            # dozen or more dev pre-releases between two stable releases, so a
            # short window would hold only the newest stable one.
            r for r in utils.list_recent_releases(user, repo, limit=100)
            if not r.get("prerelease") and not r.get("draft")
        ][:limit]
    else:
        releases = utils.list_recent_releases(user, repo, limit=limit)
    return releases or [None]


def download_required(
    source: str,
    patch_release: dict | None = None,
) -> tuple[list[Path], str]:
    global _last_patch_metadata
    cache_key = (source, patch_release.get("tag_name") if patch_release else None)
    cached = _required_cache.get(cache_key)
    if cached and all(path.exists() for path in cached[0]):
        logging.info(f"Reusing already downloaded tools for source {source}")
        return list(cached[0]), cached[1]
    _last_patch_metadata = {}

    source_path = utils.find_config_file(Path("sources"), source)
    if source_path is None:
        raise FileNotFoundError(f"Source configuration not found: sources/{source}.json")
    with source_path.open() as json_file:
        repos_info = json.load(json_file)

    # Handle bundle format
    if isinstance(repos_info, dict) and "bundle_url" in repos_info:
        result = download_from_bundle(repos_info)
        _required_cache[cache_key] = (list(result[0]), result[1])
        return result

    # Handle old list format
    name = repos_info[0]["name"]
    downloaded_files = []

    for repo_info in repos_info[1:]:
        if patch_release is not None and not _is_tool_entry(repo_info):
            # A specific (possibly older) patch release was chosen by the
            # release-fallback chain; use it as-is instead of re-resolving
            # the entry's own tag.
            release = utils.normalize_release(
                patch_release.get("tag_name"),
                patch_release.get("published_at") or patch_release.get("created_at"),
                patch_release.get("assets") or [],
            )
        else:
            release = utils.detect_release(repo_info)
        entry_name = (
            repo_info.get("repo")
            or repo_info.get("project")
            or repo_info.get("name")
            or ""
        ).lower()

        for asset in release["assets"]:
            asset_name = asset["name"]
            asset_url = asset["browser_download_url"]
            if asset_name.endswith(".asc"):
                continue

            # Keep the existing Morphe-specific asset filtering.
            should_download = (
                asset_name.endswith(".mpp") or asset_name.lower().endswith(".jar")
                if ("morphe-patches" in entry_name or "morphe-cli" in entry_name)
                else True
            )
            if should_download:
                downloaded = download_resource(asset_url)
                downloaded_files.append(downloaded)
                is_patch_asset = (
                    "patch" in entry_name
                    or "patch" in asset_name.lower()
                    or asset_name.lower().endswith((".mpp", ".rvp"))
                )
                if is_patch_asset:
                    patch_published_at = _to_kyiv_time(release.get("published_at"))
                    _last_patch_metadata = {
                        "published_at": patch_published_at,
                        "downloaded_at": _downloaded_at_by_path.get(str(downloaded)) or local_now(),
                        "source": entry_name or release.get("tag_name") or "unknown",
                        "precision": _timestamp_precision(release.get("published_at")),
                    }

    _required_cache[cache_key] = (list(downloaded_files), name)
    return downloaded_files, name

def download_from_bundle(bundle_info: dict) -> tuple[list[Path], str]:
    """Download resources from a bundle URL"""
    bundle_url = bundle_info["bundle_url"]
    name = bundle_info.get("name", "bundle-patches")
    
    logging.info(f"Downloading bundle from {bundle_url}")
    
    # Download the bundle JSON
    with session.get(bundle_url) as res:
        res.raise_for_status()
        bundle_data = res.json()
    
    downloaded_files = []
    
    # Check API version and structure
    if "patches" in bundle_data:
        # API v4 format
        patches = bundle_data.get("patches", [])
        integrations = bundle_data.get("integrations", [])
        
        # Download patches (JAR files)
        for patch in patches:
            if "url" in patch:
                filepath = download_resource(patch["url"])
                downloaded_files.append(filepath)
                logging.info(f"Downloaded patch: {patch.get('name', 'unknown')}")
                global _last_patch_metadata
                _last_patch_metadata = {
                    "downloaded_at": _downloaded_at_by_path.get(str(filepath)) or local_now(),
                    "source": name,
                    "precision": "unknown",
                }
        
        # Download integrations (APK files)
        for integration in integrations:
            if "url" in integration:
                filepath = download_resource(integration["url"])
                downloaded_files.append(filepath)
                logging.info(f"Downloaded integration: {integration.get('name', 'unknown')}")
    
    # Also download CLI (still needed) - try ReVanced CLI first
    try:
        cli_release = utils.detect_github_release("revanced", "revanced-cli", "latest")
        for asset in cli_release["assets"]:
            if asset["name"].endswith(".asc"):
                continue
            if asset["name"].endswith(".jar") and "cli" in asset["name"].lower():
                filepath = download_resource(asset["browser_download_url"])
                downloaded_files.append(filepath)
                logging.info("Downloaded ReVanced CLI")
                break
    except Exception as e:
        logging.warning(f"Could not download ReVanced CLI: {e}")
    
    return downloaded_files, name

def _download_links(links: list[str]) -> Path | None:
    """Download one or more variant files for a single app version.

    A single link downloads exactly as before. Multiple links are
    per-device variants of the same version (same base APK, different
    config splits): download each under a part name, combine them into one
    bundle with the union of their entries, and return it under the first
    file's name so downstream merge/patch steps see a single bundle.
    """
    if len(links) == 1:
        return download_resource(links[0])

    first = download_resource(links[0])
    parts = [first]
    for i, link in enumerate(links[1:], start=1):
        part_name = f"{first.stem}__part{i}{first.suffix}"
        parts.append(download_resource(link, name=part_name))

    combined = first.with_name(f"{first.stem}__combined{first.suffix}")
    result = utils.combine_bundles(parts, combined)
    for p in parts:
        p.unlink(missing_ok=True)
    if result is None:
        return None
    result.replace(first)
    _downloaded_at_by_path[str(first)] = local_now()
    logging.info(f"Combined {len(parts)} variants into {first.name}")
    return first


# A patch bundle's declared compatibility list can run to a dozen app
# versions; most of that length exists to cover devices/regions, not to be
# tried one by one. Limit every candidate list to the newest few, so a
# version-blind error (a crashing patch, not a version mismatch) does not
# turn into a long mirror-by-mirror, version-by-version sweep before the
# build gives up.
MAX_APP_VERSIONS = 3


def _load_app_config(app_name: str, platform: str) -> dict:
    """Load (or synthesize from a sibling platform) the per-platform app
    config. Raises FileNotFoundError if no usable config/package id exists."""
    config_path = Path("apps") / platform / f"{app_name}.json"
    config = None
    if config_path.exists():
        with config_path.open() as json_file:
            config = json.load(json_file)
    else:
        # Fallback: search other platform config directories for this app
        for other_platform in ["apkmirror", "uptodown", "apkpure", "aptoide", "github", "apkcombo", "apkfab", "androidapksbox"]:
            if other_platform == platform:
                continue
            other_path = Path("apps") / other_platform / f"{app_name}.json"
            if other_path.exists():
                try:
                    with other_path.open() as json_file:
                        other_cfg = json.load(json_file)
                    if other_cfg.get("package"):
                        aliases = []
                        for p_dir in ["apkmirror", "uptodown", "apkpure", "aptoide", "apkcombo", "apkfab", "androidapksbox"]:
                            p_file = Path("apps") / p_dir / f"{app_name}.json"
                            if p_file.exists():
                                try:
                                    p_data = json.loads(p_file.read_text(encoding="utf-8"))
                                    if p_data.get("name") and p_data["name"] not in aliases:
                                        aliases.append(p_data["name"])
                                except Exception:
                                    pass
                        config = {
                            "name": other_cfg.get("name", app_name),
                            "aliases": aliases,
                            "package": other_cfg["package"],
                            "version": other_cfg.get("version", ""),
                            "arch": other_cfg.get("arch", "universal"),
                            "type": other_cfg.get("type", "APK"),
                            "dpi": other_cfg.get("dpi", "nodpi"),
                            "org": other_cfg.get("org", app_name)
                        }
                        logging.info(f"Synthesized {platform} config for {app_name} from {other_platform}")
                        break
                except Exception:
                    continue

    if not config or not config.get("package"):
        raise FileNotFoundError(f"Config file not found for {app_name} on {platform}")
    return config


def get_candidate_versions(
    app_name: str,
    cli: str,
    patches: str,
    platform_order: list[str],
) -> tuple[list[str], str]:
    """Resolve the patch-compatible version list once, using whichever
    platform in ``platform_order`` has a usable config, instead of letting
    each platform resolve (and fully exhaust) its own version list in turn.

    This is what lets the caller try EVERY mirror for the newest compatible
    version before giving an older version a turn, rather than one mirror
    exhausting its whole version list while mirrors that might have had the
    newest version never get asked for it.
    """
    last_error: Exception | None = None
    for platform in platform_order:
        if platform == "telegram" and not telegram.has_config(app_name):
            continue
        try:
            config = _load_app_config(app_name, platform)
        except FileNotFoundError as e:
            last_error = e
            continue
        compat = utils.get_supported_versions(config["package"], cli, patches)
        if compat is None:
            raise UnknownPatchCompatibilityError(
                f"Cannot determine patch-compatible versions for {app_name} "
                f"(package {config['package']}): the patch bundle reports no "
                f"supported versions for it, or the CLI could not be queried. "
                f"Refusing to fall back to latest to avoid shipping a build "
                f"with silently skipped patches."
            )
        if compat:
            return compat[:MAX_APP_VERSIONS], "compat"
        try:
            platform_module = globals()[platform]
            latest = platform_module.get_latest_version(app_name, config)
        except Exception as e:
            logging.debug(f"Could not get latest version for {app_name} on {platform}: {e}")
            latest = None
        return ([latest] if latest else []), "latest"
    raise last_error or FileNotFoundError(f"No platform config found for {app_name}")


def download_platform(
    app_name: str,
    platform: str,
    cli: str,
    patches: str,
    arch: str = None,
    override_version: str = None,
) -> tuple[Path | None, str | None, list[str]]:
    if platform_disabled(platform):
        logging.warning(
            f"Skipping {platform} for {app_name}: disabled after repeated "
            f"HTTP 403 responses earlier in this job."
        )
        return None, None, []
    try:
        config = _load_app_config(app_name, platform)

        # Override arch only if explicitly specified non-universal, or if config has no arch set
        if arch and arch != "universal":
            config['arch'] = arch
        elif 'arch' not in config or not config['arch']:
            config['arch'] = arch or "universal"

        platform_module = globals()[platform]

        # Candidate versions (highest -> lowest):
        # - If config pins a version: only try that.
        # - Else if override provided (retry path): try only that.
        # - Else ask the patching CLI for compatible versions and try those.
        #
        # Policy: build ONLY what the patches declare compatibility with.
        # The store's latest version is NEVER appended as a fallback: if the
        # patches target specific versions and none of them are downloadable,
        # building latest would ship with patches silently skipped. Fail loudly
        # instead. Latest is only used when the patches are version-agnostic
        # (CLI query succeeded but declared no specific versions).
        pinned = (config.get("version") or "").strip()
        if override_version:
            candidates = [override_version]
            version_mode = "override"
        elif pinned:
            candidates = [pinned]
            version_mode = "pinned"
        else:
            compat = utils.get_supported_versions(config["package"], cli, patches)
            if compat is None:
                raise UnknownPatchCompatibilityError(
                    f"Cannot determine patch-compatible versions for {app_name} "
                    f"(package {config['package']}): the patch bundle reports no "
                    f"supported versions for it, or the CLI could not be queried. "
                    f"Refusing to fall back to latest to avoid shipping a build "
                    f"with silently skipped patches."
                )
            elif compat:
                candidates = compat[:MAX_APP_VERSIONS]
                version_mode = "compat"
            else:
                try:
                    latest = platform_module.get_latest_version(app_name, config)
                except Exception as e:
                    logging.debug(f"Could not get latest version for {app_name} on {platform}: {e}")
                    latest = None
                candidates = [latest] if latest else []
                version_mode = "latest"
        set_version_mode(version_mode)

        last_error: Exception | None = None
        for version in candidates:
            if not version:
                continue
            # Some platforms (APKPure) list several per-device variant
            # downloads for one version; fetch all of them and combine, so
            # the bundle carries every variant's splits (notably all ABIs).
            # Platforms without HTTP links (Telegram) download the file themselves.
            own_download = getattr(platform_module, "download", None)
            if callable(own_download):
                try:
                    filepath = own_download(version, app_name, config)
                except Exception as e:
                    filepath = None
                    last_error = e
                if filepath is None:
                    last_error = last_error or ValueError(
                        f"No {platform} file found for {app_name} version {version}")
                    continue
                _downloaded_at_by_path[str(filepath)] = local_now()
                links = None
            else:
                links = []
            multi = getattr(platform_module, "get_download_links", None) if links is not None else None
            if callable(multi):
                try:
                    links = multi(version, app_name, config) or []
                except Exception as e:
                    logging.debug(f"get_download_links failed for {app_name}: {e}")
                    links = []
            if links is not None and not links:
                download_link = platform_module.get_download_link(version, app_name, config)
                if download_link:
                    links = [download_link]
            if links is not None and not links:
                last_error = ValueError(f"No download link found for {app_name} version {version}")
                continue
            try:
                if links is not None:
                    filepath = _download_links(links)
                if filepath is None:
                    raise ValueError(f"Failed to combine variant downloads for {app_name} version {version}")
                filepath = utils.ensure_usable_apk(filepath, app_name, version)
                if filepath is None:
                    last_error = ValueError(f"Unusable download for {app_name} version {version}")
                    continue
                ok_abi, abis = utils.has_required_abis(filepath, arch)
                if not ok_abi:
                    logging.warning(
                        f"Discarding download from {platform} for {app_name} v{version}: "
                        f"it provides ABIs {sorted(abis)}, which do not cover {arch or 'universal'}; trying next candidate"
                    )
                    record_rejected_abis(abis)
                    filepath.unlink(missing_ok=True)
                    last_error = ValueError(f"Incompatible ABIs {sorted(abis)} for {app_name} v{version}")
                    continue
                global _last_apk_metadata
                published_at = None
                raw_published_at = None
                get_published = getattr(platform_module, "get_version_published_at", None)
                if callable(get_published):
                    try:
                        raw_published_at = get_published(version, app_name, config)
                        published_at = _to_kyiv_time(raw_published_at)
                    except Exception as metadata_error:
                        logging.debug("Could not read APK release date for %s: %s", app_name, metadata_error)
                _last_apk_metadata = {
                    "published_at": published_at,
                    "downloaded_at": _downloaded_at_by_path.get(str(filepath)) or local_now(),
                    "source": platform,
                    "precision": _timestamp_precision(raw_published_at),
                }
                record_platform_outcome(platform, failed_with_403=False)
                return filepath, version, candidates
            except Exception as e:
                if _is_http_403(e):
                    record_platform_outcome(platform, failed_with_403=True)
                last_error = e
                continue

        raise last_error or ValueError(f"No downloadable versions found for {app_name} on {platform}")

    except UnknownPatchCompatibilityError:
        # Policy refusal: never swallow this as a download error. The build
        # must fail loudly so the version mismatch gets fixed instead of
        # shipping a broken latest build.
        raise
    except Exception as e:
        logging.error(f"Unexpected error: {e}")
        return None, None, []

# Update the specific download functions
def download_apkmirror(
    app_name: str,
    cli: str,
    patches: str,
    arch: str = None,
    override_version: str = None,
) -> tuple[Path | None, str | None, list[str]]:
    return download_platform(app_name, "apkmirror", cli, patches, arch, override_version)

def download_telegram(
    app_name: str,
    cli: str,
    patches: str,
    arch: str = None,
    override_version: str = None,
) -> tuple[Path | None, str | None, list[str]]:
    # Only apps with their own apps/telegram/<app>.json: never synthesize a
    # Telegram config (that would use the owner's session for every app).
    if not telegram.has_config(app_name):
        return None, None, []
    return download_platform(app_name, "telegram", cli, patches, arch, override_version)

def download_github(
    app_name: str,
    cli: str,
    patches: str,
    arch: str = None,
    override_version: str = None,
) -> tuple[Path | None, str | None, list[str]]:
    return download_platform(app_name, "github", cli, patches, arch, override_version)

def download_codeberg(
    app_name: str,
    cli: str,
    patches: str,
    arch: str = None,
    override_version: str = None,
) -> tuple[Path | None, str | None, list[str]]:
    return download_platform(app_name, "codeberg", cli, patches, arch, override_version)

def download_apkpure(
    app_name: str,
    cli: str,
    patches: str,
    arch: str = None,
    override_version: str = None,
) -> tuple[Path | None, str | None, list[str]]:
    return download_platform(app_name, "apkpure", cli, patches, arch, override_version)

def download_aptoide(
    app_name: str,
    cli: str,
    patches: str,
    arch: str = None,
    override_version: str = None,
) -> tuple[Path | None, str | None, list[str]]:
    return download_platform(app_name, "aptoide", cli, patches, arch, override_version)

def download_uptodown(
    app_name: str,
    cli: str,
    patches: str,
    arch: str = None,
    override_version: str = None,
) -> tuple[Path | None, str | None, list[str]]:
    return download_platform(app_name, "uptodown", cli, patches, arch, override_version)

def download_apkcombo(
    app_name: str,
    cli: str,
    patches: str,
    arch: str = None,
    override_version: str = None,
) -> tuple[Path | None, str | None, list[str]]:
    return download_platform(app_name, "apkcombo", cli, patches, arch, override_version)

def download_apkfab(
    app_name: str,
    cli: str,
    patches: str,
    arch: str = None,
    override_version: str = None,
) -> tuple[Path | None, str | None, list[str]]:
    return download_platform(app_name, "apkfab", cli, patches, arch, override_version)

def download_androidapksbox(
    app_name: str,
    cli: str,
    patches: str,
    arch: str = None,
    override_version: str = None,
) -> tuple[Path | None, str | None, list[str]]:
    return download_platform(app_name, "androidapksbox", cli, patches, arch, override_version)

def download_apkeditor() -> Path:
    max_retries = 3
    for attempt in range(max_retries):
        try:
            release = utils.detect_github_release("REAndroid", "APKEditor", "latest")

            for asset in release["assets"]:
                if asset["name"].startswith("APKEditor") and asset["name"].endswith(".jar"):
                    return download_resource(asset["browser_download_url"])

            raise RuntimeError("APKEditor .jar file not found in the latest release")
        except Exception as e:
            if attempt == max_retries - 1:
                raise RuntimeError(f"Failed to download APKEditor after {max_retries} attempts: {e}")
            logging.warning(f"APKEditor download attempt {attempt + 1} failed: {e}. Retrying...")
            time.sleep(2)  # Wait 2 seconds before retry
