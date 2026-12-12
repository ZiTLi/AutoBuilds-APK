import json
import logging
import re
import os
from sys import exit
from pathlib import Path
from os import getenv
import subprocess
import shutil
import sys
from src import (
    utils,
    downloader,
    version_name,
    extra_patches,
    release_floor,
    failed_pairs,
    download_cache,
    build_failures,
    build_report,
    telegram,
)
from src.channel import apk_filename, env_channel


class _PatchReleaseExhausted(Exception):
    """Every supported app version failed to patch against one release of
    the patch bundle (download failure on the first/only download attempt
    for a version counts too -- see downloader.get_candidate_versions and
    the "сразу падать" rule for mirror-unavailability). run_build() catches
    this and retries against the next older release, up to
    downloader.MAX_PATCH_RELEASES releases total."""


class _NothingNewToPublish(_PatchReleaseExhausted):
    """This patch release offers no app version that would be a new release
    under the active RELEASE_POLICY (see src/release_floor.py): everything it
    supports is older than, or the same pair as, what is already published."""


def _failure_summary(output: str | None) -> str:
    """The first line of patch CLI output that names the failure."""
    for line in (output or "").splitlines():
        if "failed" in line.lower() or "exception" in line.lower():
            return line.strip()[:250]
    return "fingerprint mismatch"


def _should_retry_with_older_version(output: str | None) -> bool:
    """Detect common patterns that indicate the chosen app version is not
    actually compatible with the selected patches (fingerprint mismatch, etc.)."""
    if not output:
        return False
    t = output.lower()
    return (
        "failed to match the fingerprint" in t
        or "patch.patchexception" in t
        or ("fingerprint" in t and "failed" in t)
        or "patching aborted" in t
    )

_APPLYING_ZERO_PATCHES = re.compile(r"applying\s+0\s+patches\b", re.IGNORECASE)
_FILTERING_PATCHES = re.compile(
    r"Filtering patches for\s+(\S+)\s+v(\S+(?:\s+build\s+\d+|\s*\(\d+\))?)",
    re.IGNORECASE,
)
_BUILD_SUFFIX = re.compile(r"(?:\s+build\s+\d+|\s*\(\d+\))\s*$", re.IGNORECASE)

def _version_without_build(version: str) -> str:
    """Drop a trailing `` build <digits>`` or parenthetical build number."""
    return _BUILD_SUFFIX.sub("", version).strip()


def _should_force_build_suffix_match(output: str | None, downloaded_version: str) -> bool:
    """Return True when Morphe CLI applied 0 patches solely because the APK's
    manifest version includes a trailing build suffix (e.g. '32.41.0(1667052)')
    while its base version matches the downloaded target ('32.41.0')."""
    if not output or not _APPLYING_ZERO_PATCHES.search(output):
        return False
    downloaded_base = utils.normalize_version(_version_without_build(downloaded_version))
    for match in _FILTERING_PATCHES.finditer(output):
        filtered = match.group(2).strip().rstrip(".")
        base = _version_without_build(filtered)
        if base != filtered and utils.normalize_version(base) == downloaded_base:
            return True
    return False

def _unpatched_build_reason(output: str | None, downloaded_version: str) -> str | None:
    """Return why a zero-exit patch CLI run must not be signed, or None to accept.

    An explicit ``Applying 0 patches`` count is a failed build. A
    ``Filtering patches for <package> v<version>`` line is also a failure when
    that version is not the APK just downloaded. A skipped patch with a
    positive apply count and a matching version is a normal build. Missing
    apply-count text is not evidence of zero; a non-zero CLI exit is handled
    by the caller and must not be passed here.
    """
    if not output:
        return None

    if _APPLYING_ZERO_PATCHES.search(output):
        return (
            f"Patch CLI applied 0 patches to v{downloaded_version}; "
            "refusing to sign an unpatched APK"
        )

    downloaded = utils.normalize_version(_version_without_build(downloaded_version))
    for match in _FILTERING_PATCHES.finditer(output):
        package, filtered = match.group(1), match.group(2).strip()
        # The patch CLI truncates long versions with a trailing '...' in its
        # 'Filtering patches' line (e.g. v18.0.3.954559732-release-arm64-v8a...).
        # Drop it so the version comparison below is not a false mismatch.
        filtered = filtered.rstrip('.')
        if utils.normalize_version(_version_without_build(filtered)) != downloaded:
            return (
                f"Patch CLI filtered {package} v{filtered}, "
                f"which is not the downloaded v{downloaded_version}"
            )
    return None

# How many older patch-compatible versions to try when the newest one is not
# downloadable from any mirror (typical for a release that is only a day old).
DOWNLOAD_FALLBACK_VERSIONS = 2


def _is_newer_version(candidate: str, reference: str) -> bool:
    """True if ``candidate`` is strictly newer than ``reference``; False when unsure."""
    try:
        cand = utils.normalize_version(candidate)
        ref = utils.normalize_version(reference)
    except Exception:
        return False
    if not cand or not ref:
        return False
    n = max(len(cand), len(ref))
    return cand + [0] * (n - len(cand)) > ref + [0] * (n - len(ref))


def _previously_published_version(app_name: str, source: str) -> str:
    """Version shipped in the current release of this app/source, or "" if unknown.

    The auto workflow passes it from the planner via PREVIOUS_BUILT_VERSION; the
    manual workflow runs the planner in the same job, so new_manifest.json is read.
    """
    env_version = (getenv("PREVIOUS_BUILT_VERSION") or "").strip()
    if env_version:
        return env_version
    manifest = Path("new_manifest.json")
    if not manifest.is_file():
        return ""
    try:
        entries = json.loads(manifest.read_text(encoding="utf-8")).get("entries", {})
    except Exception:
        return ""
    versions = [
        str(e.get("built_version") or "").strip()
        for e in entries.values()
        if isinstance(e, dict) and e.get("app_name") == app_name and e.get("source") == source
    ]
    versions = [v for v in versions if v]
    if not versions:
        return ""
    newest = versions[0]
    for v in versions[1:]:
        if _is_newer_version(v, newest):
            newest = v
    return newest


def select_download_fallbacks(candidates: list[str], previous: str,
                              limit: int = DOWNLOAD_FALLBACK_VERSIONS) -> list[str]:
    """Older candidate versions worth trying when the newest can't be downloaded.

    Only versions strictly newer than the one already published qualify, so a
    fallback never replaces a release with an older build. Unknown previous
    version -> no fallback.
    """
    if not previous:
        return []
    return [v for v in candidates[1:1 + limit] if _is_newer_version(v, previous)]


def _write_build_meta(version_mode: str | None, build_started_at: str,
                      pending_app_version: str = "", tool: str = "") -> None:
    """Record how this build chose its app version.

    record_build.py and merge_manifest.py propagate this into manifest.json.
    check_app_updates.py uses it to rebuild a version-agnostic app when the app
    itself ships a new version (store latest), while version-pinned apps are
    still rebuilt only when the patches change.
    """
    try:
        Path("build_meta.json").write_text(
            json.dumps({
                "version_mode": version_mode or "",
                "version_agnostic": version_mode == "latest",
                # Newest compatible version that could not be downloaded, when an
                # older one was built instead; the planner rebuilds until it ships.
                "pending_app_version": pending_app_version,
                # Patch tool of this build ("morphe-desktop 2.6.4"), shown in
                # the Telegram post as "old -> new" (scripts/notify_telegram.py).
                "tool": tool,
                "timezone": "Europe/Kyiv",
                "dates": {
                    "apk": downloader.get_apk_metadata(),
                    "patch": downloader.get_patch_metadata(),
                    "build": {"started_at": build_started_at},
                },
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as e:
        logging.warning(f"Could not write build_meta.json: {e}")


def _record_extra_patches(applied: list[str]) -> None:
    """Add the extra patch sources actually applied to build_meta.json, so the
    release manifest remembers them and a later automatic rebuild of the same
    app (for example a manual build refreshed by the daily run) applies them too."""
    path = Path("build_meta.json")
    try:
        meta = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        meta["extra_patches"] = list(applied)
        # Names and bundle versions, for the release notes and the site.
        meta["extra_patch_details"] = list(extra_patches.last_applied) if applied else []
        path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logging.warning(f"Could not record extra patches in build_meta.json: {e}")


def _record_applied_patches(cli_output: str | None) -> None:
    """Add the patches the CLI applied to build_meta.json (src/applied_patches.py)."""
    from src import applied_patches

    names = applied_patches.parse(cli_output)
    if names is None:
        return
    path = Path("build_meta.json")
    try:
        meta = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        meta["applied_patches"] = names
        path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logging.warning(f"Could not record applied patches in build_meta.json: {e}")


def _run_build_once(
    app_name: str,
    source: str,
    arch: str = "universal",
    patch_release: dict | None = None,
) -> str | None:
    """Build APK for specific architecture, against one specific patch
    release (the source's own resolved tag when patch_release is None, or a
    specific older release chosen by run_build()'s fallback chain)."""
    build_started_at = downloader.local_now()
    download_files, name = downloader.download_required(source, patch_release=patch_release)

    # Log downloaded files for debugging
    logging.info(f"📦 Downloaded {len(download_files)} files for {source}:")
    for file in download_files:
        logging.info(f"  - {file.name} ({file.stat().st_size} bytes)")

    # DETECT SOURCE TYPE BASED ON DOWNLOADED FILES
    is_morphe = False
    is_revanced = False

    # Check file contents to determine source type
    for file in download_files:
        if "morphe-cli" in file.name.lower():
            is_morphe = True
            break
        elif "revanced-cli" in file.name.lower():
            is_revanced = True
            break

    # If not detected by CLI name, check patch file extension
    if not is_morphe and not is_revanced:
        for file in download_files:
            if file.suffix == ".mpp":
                is_morphe = True
                break
            elif file.suffix in [".rvp", ".jar"] and "patches" in file.name.lower():
                is_revanced = True
                break

    # If still not detected, fallback to source name
    if not is_morphe and not is_revanced:
        is_morphe = "morphe" in source.lower() or "custom" in source.lower()
        is_revanced = not is_morphe  # Default to ReVanced if not Morphe

    logging.info(f"🔍 Detected: {'Morphe' if is_morphe else 'ReVanced'} source type")

    # FIND FILES BASED ON DETECTED TYPE
    if is_morphe:
        # Find Morphe files - prefer non-dev version
        cli = utils.find_file(download_files, contains="morphe-cli", suffix=".jar", exclude=["dev"])
        if not cli:
            # Fallback to any Morphe CLI
            cli = utils.find_file(download_files, contains="morphe", suffix=".jar")
        
        if not cli:
            cli = utils.find_file(download_files, suffix=".jar")
        patches = utils.find_file(download_files, contains="patches", suffix=".mpp")
        if not patches:
            # Fallback to any .mpp file
            patches = utils.find_file(download_files, suffix=".mpp")
    else:
        # Find ReVanced files
        cli = utils.find_file(download_files, contains="revanced-cli", suffix=".jar")
        patches = utils.find_file(download_files, contains="patches", suffix=".rvp")
        
        if not patches:
            # Try .jar extension for patches
            patches = utils.find_file(download_files, contains="patches", suffix=".jar")

    # Validate tools
    if not cli:
        logging.error(f"❌ CLI not found for source: {source}")
        logging.error(f"Available files: {[f.name for f in download_files]}")
        return None
    if not patches:
        logging.error(f"❌ Patches not found for source: {source}")
        logging.error(f"Available files: {[f.name for f in download_files]}")
        return None

    patches = newest_patch_file(download_files, patches)
    logging.info(f"✅ Using CLI: {cli.name}")
    build_failures.set_cli(cli.name)
    logging.info(f"✅ Using patches: {patches.name}")

    # Release floor (automatic builds only): never go below the published
    # patch release, never below the published app version, and never the
    # same pair again unless forced.
    floor = release_floor.current_floor()
    if floor:
        floor = floor.with_tool(cli.name)
        if floor.tool_upgraded:
            logging.info(
                f"Build tool {cli.name} is newer than the published build's "
                f"({getenv('PREVIOUS_TOOL_VERSION', '')}): the published pair may be "
                f"published again"
            )
    bundle_version = utils.extract_patch_bundle_version(Path(patches).name)
    current_tool = release_floor.tool_file_version(cli.name)

    def _builds_of(version: str) -> str:
        return telegram.build_signature(app_name, version) if telegram.has_config(app_name) else ""

    def _remember_failed_pair(version: str, reason: str) -> bool:
        # The published pair already patched once (with an older tool); a
        # failure with a newer tool must not block it for later tool updates.
        if (floor and floor.app_version == version
                and release_floor.compare_patch_versions(bundle_version, floor.patch_version) == 0):
            logging.info(f"Not remembering the published pair {version} + patches "
                         f"v{bundle_version} as failed")
            return False
        failed_pairs.record(app_name, source, channel_name, version, bundle_version, reason,
                            tool=current_tool, builds=_builds_of(version))
        return failed_pairs.is_active()

    def _journal(kind: str, version: str, output: str | None = None, error: str = "",
                 remembered: bool = False) -> None:
        names, parsed = build_failures.parse_patch_output(output) if output else ([], "")
        build_report.note(
            version, bundle_version,
            {"patch": "patch-failed", "download": "download-failed"}.get(kind, "other"),
            failed_patches=names, error=parsed or error,
        )
        build_failures.record(
            app_name, source, kind, channel=env_channel(),
            app_version=version, patch_version=bundle_version, failed_patches=names,
            error=parsed or error, remembered=remembered,
        )
    if floor and not floor.patch_allowed(bundle_version):
        raise _NothingNewToPublish(
            f"patches v{bundle_version} are older than the published "
            f"{floor.describe()}"
        )

    download_methods = [
        # First: only for apps with apps/telegram/<app>.json (betas posted
        # only in a Telegram channel); every other app skips it at once.
        downloader.download_telegram,
        downloader.download_apkmirror,
        downloader.download_apkpure,
        downloader.download_aptoide,
        downloader.download_uptodown,
        downloader.download_apkfab,
        downloader.download_androidapksbox,
        downloader.download_github,
        downloader.download_codeberg,
        downloader.download_apkcombo,
    ]

    # Resolve the candidate app version list ONCE, so every mirror gets a
    # turn at the newest version before any mirror gets a second turn at an
    # older one. Each mirror resolving (and separately exhausting) its own
    # full version list meant a single mirror rejecting every request (e.g.
    # APKMirror answering HTTP 403 on everything) was retried against every
    # candidate version before the build ever reached a mirror that might
    # actually have had the file.
    platform_names = [m.__name__.replace("download_", "") for m in download_methods]
    try:
        candidates, version_mode = downloader.get_candidate_versions(
            app_name, str(cli), str(patches), platform_names
        )
    except downloader.UnknownPatchCompatibilityError:
        raise
    downloader.set_version_mode(version_mode)
    newest_app = ""
    for v in candidates:
        if not newest_app or (release_floor.compare_app_versions(v, newest_app) or 0) > 0:
            newest_app = v
    build_report.note_newest(app_version=newest_app, patch_version=bundle_version,
                             tool=current_tool)

    channel_name = env_channel()
    if floor:
        known_bad = [v for v in candidates
                     if failed_pairs.is_failed(app_name, source, channel_name, v, bundle_version,
                                            current_tool, builds=_builds_of(v))]
        if known_bad:
            logging.info(
                f"Not trying {', '.join(known_bad)} with patches v{bundle_version}: "
                f"this pair already failed to patch with {current_tool or 'this tool'} "
                f"(failed-pairs.json)"
            )
        for v in known_bad:
            build_report.note(v, bundle_version, "pair-remembered",
                              detail=f"already failed with {current_tool or 'this tool'}")
        candidates = [v for v in candidates if v not in known_bad]
        try:
            published_codes = json.loads(getenv("PREVIOUS_BUILT_VERSION_CODES") or "{}")
            if not isinstance(published_codes, dict):
                published_codes = {}
        except (TypeError, json.JSONDecodeError):
            published_codes = {}

        def _published_code_for_arch(target_arch: str) -> int | None:
            keys = [target_arch]
            if target_arch in ("universal", "noarch"):
                keys.extend(("arm64-v8a", "universal"))
            for key in keys:
                value = published_codes.get(key)
                if isinstance(value, int) and value > 0:
                    return value
            return None

        allowed = [
            v for v in candidates
            if floor.pair_allowed(
                v,
                bundle_version,
                utils.preferred_version_code(arch, v),
                _published_code_for_arch(arch),
            )
        ]
        dropped = [v for v in candidates if v not in allowed]
        if any(
            floor.app_version == v
            and release_floor.compare_patch_versions(bundle_version, floor.patch_version) == 0
            and utils.preferred_version_code(arch, v) is not None
            and _published_code_for_arch(arch) != utils.preferred_version_code(arch, v)
            for v in allowed
        ):
            logging.warning(
                f"Published {floor.describe()} uses a different or unrecorded APK versionCode; "
                f"retrying with patch-required versionCode {utils.preferred_version_code(arch, v)}"
            )
        for v in dropped:
            build_report.note(v, bundle_version, "floor",
                              detail=f"not newer than the published {floor.describe()}")
        if dropped:
            logging.info(
                f"Not trying {', '.join(dropped)} with patches v{bundle_version}: "
                f"not newer than the published {floor.describe()}"
                + ("" if floor.force or floor.tool_upgraded
                   else " (same pair is published only when forced or with a newer build tool)")
            )
        if not allowed:
            raise _NothingNewToPublish(
                f"patches v{bundle_version} support nothing newer than the "
                f"published {floor.describe()}"
            )
        candidates = allowed

    def _download_version(ver: str) -> tuple[Path | None, object | None, list[Exception]]:
        """Try every mirror for exactly one app version. Returns the usable
        APK and the method that produced it, or (None, None, compat_errors)
        if no mirror had a usable copy of this version."""
        compat_errors: list[Exception] = []
        # A download of the right version name but another build (versionCode)
        # is not patch-compatible. Never reuse an unverified or mismatched cache hit.
        wanted_code = utils.preferred_version_code(arch, ver)
        # Files the channel had for this version are already on disk (and the
        # newest one is tried first): do not start from an older mirror copy.
        if telegram.has_config(app_name) and telegram.has_builds(app_name, ver):
            cached, cached_meta = None, None
        else:
            cached, cached_meta = download_cache.get_apk(app_name, ver, arch, wanted_code)
        if cached is not None:
            cached_code = utils.downloaded_version_code(cached)
            if wanted_code and cached_code != wanted_code:
                logging.warning(
                    f"Discarding cached APK for {app_name} v{ver}: versionCode "
                    f"{cached_code if cached_code is not None else 'unknown'}, "
                    f"patches require {wanted_code}"
                )
                cached.unlink(missing_ok=True)
                download_cache.discard_apk(app_name, ver, arch, wanted_code)
            else:
                downloader.set_apk_metadata(cached_meta)
                return cached, "cache", compat_errors
        for method in download_methods:
            try:
                apk_path, got_ver, _ = method(app_name, str(cli), str(patches), arch, override_version=ver)
            except downloader.UnknownPatchCompatibilityError as exc:
                # Each mirror has its own app config, and they can disagree on
                # the package id (stale APKMirror config vs the real package on
                # the other mirrors). One source's package being unsupported
                # must not abort the whole build: try the next source, which
                # may use the package the patches actually target.
                logging.warning(f"{method.__name__}: {exc}")
                logging.warning("Trying the next source (it may use a different package id).")
                compat_errors.append(exc)
                continue
            if not apk_path:
                continue
            # A corrupt download must never reach the patcher: repair it, and
            # if it is still unusable, discard it and try the next mirror.
            apk_path = utils.ensure_usable_apk(apk_path, app_name, got_ver or "")
            if apk_path is None:
                logging.warning(f"Discarding unusable download from {method.__name__}; trying next source")
                continue
            # Reject downloads that provably lack the architecture being
            # built. Mirrors serve per-device variants (for example an XAPK
            # whose only ABI split is armeabi-v7a); patching one and shipping
            # it as "universal" produces an APK that refuses to install on
            # 64-bit-only devices. No ABI evidence (no visible splits or
            # libraries) is not a rejection; the post-merge guard below is
            # the backstop.
            ok_abi, abis = utils.has_required_abis(apk_path, arch)
            if not ok_abi:
                logging.warning(
                    f"Discarding download from {method.__name__}: it provides ABIs "
                    f"{sorted(abis)}, which do not cover {arch}; trying next source"
                )
                downloader.record_rejected_abis(abis)
                apk_path.unlink(missing_ok=True)
                continue
            # Several builds share one version name (Instagram publishes a new
            # versionCode per rollout). Patches made for one build may refuse
            # every other one, so try the next mirror for the declared build.
            if wanted_code:
                got_code = utils.downloaded_version_code(apk_path)
                if got_code != wanted_code:
                    logging.warning(
                        f"{method.__name__} served versionCode "
                        f"{got_code if got_code is not None else 'unknown'}, "
                        f"but the patches require {wanted_code}; discarding this APK "
                        f"and trying the next source"
                    )
                    apk_path.unlink(missing_ok=True)
                    continue
                logging.info(f"✓ {method.__name__} served the declared versionCode {wanted_code}")
            download_cache.put_apk(app_name, ver, arch, wanted_code, apk_path,
                                   downloader.get_apk_metadata())
            return apk_path, method, compat_errors
        return None, None, compat_errors

    other_build_tries: dict[str, int] = {}

    def _try_another_build(ver: str) -> bool:
        """The APK for ``ver`` failed to patch. If it came from the Telegram
        channel (or from the cache, which may hold such a file) and the channel
        has another build of the same version, e.g. the stable file next to the
        beta, drop this one so the next attempt takes the other build."""
        if used_method not in (downloader.download_telegram, "cache"):
            return False
        if not telegram.has_config(app_name) or other_build_tries.get(ver, 0) >= 4:
            return False
        if not telegram.reject_served(app_name, ver):
            return False
        other_build_tries[ver] = other_build_tries.get(ver, 0) + 1
        code = utils.preferred_version_code(arch, ver)
        download_cache.discard_apk(app_name, ver, arch, code)
        download_cache.discard_apk(app_name, ver, arch, None)
        logging.warning(f"{app_name} v{ver}: this Telegram build did not patch; "
                        f"trying another build of the same version")
        return True

    versions_to_try: list[str] = list(candidates) if candidates else []
    if not versions_to_try:
        logging.error(f"❌ No candidate version available to build for {app_name}")
        return None

    input_apk, used_method, compat_errors = _download_version(versions_to_try[0])
    version = versions_to_try[0]
    pending_app_version = ""

    if input_apk is None:
        logging.error(f"❌ Failed to download {app_name} v{version} from any mirror")
        _journal("download", version, error="no mirror had this app version")
        if compat_errors and len(compat_errors) == len(download_methods):
            # Every mirror rejected the package as unsupported: surface the
            # clear error instead of a generic "no download" so the patch
            # source/config gets fixed.
            raise compat_errors[-1]
        # The newest version is often missing from mirrors for a day or two
        # after its release. Try the next patch-compatible versions, but only
        # ones newer than what is already published: an older build would
        # downgrade the release. Otherwise stop; run_build()'s release
        # fallback may still retry against an older patch release.
        previous = _previously_published_version(app_name, source)
        if floor:
            # Already limited to pairs newer than the published one above.
            fallbacks = versions_to_try[1:1 + DOWNLOAD_FALLBACK_VERSIONS]
        else:
            fallbacks = select_download_fallbacks(versions_to_try, previous)
        if not fallbacks:
            logging.info(
                f"No older compatible version of {app_name} is newer than the "
                f"published one ({previous or 'unknown'}); skipping it until the "
                f"newest version is downloadable"
            )
        for fallback_ver in fallbacks:
            logging.warning(
                f"{app_name} v{version} is not downloadable yet; trying v{fallback_ver} "
                f"(published: {previous})"
            )
            input_apk, used_method, compat_errors = _download_version(fallback_ver)
            if input_apk is not None:
                pending_app_version = version
                version = fallback_ver
                versions_to_try = versions_to_try[versions_to_try.index(fallback_ver):]
                break
        if input_apk is None:
            raise _PatchReleaseExhausted(
                f"Could not download {app_name} v{version} from any configured mirror"
            )

    # Record how the version was chosen (latest store vs patch-declared)
    # while it is still known; build records persist it for the planner.
    _write_build_meta(downloader.get_version_mode(), build_started_at, pending_app_version,
                      tool=build_report._cli_text(current_tool) if current_tool else "")

    exclude_patches = []
    include_patches = []

    patches_path = Path("patches") / f"{app_name}-{source}.txt"
    if patches_path.exists():
        with patches_path.open('r') as patches_file:
            for line in patches_file:
                line = line.strip()
                if line.startswith('-'):
                    exclude_patches.extend(["-d", line[1:].strip()])
                elif line.startswith('+'):
                    # Inline patch options: + Patch name {key=value, key2=value2}
                    # become: -e "Patch name" -Okey=value -Okey2=value2
                    name_opts = line[1:].strip()
                    opts: list[str] = []
                    if "{" in name_opts and name_opts.rstrip().endswith("}"):
                        name_part, opts_part = name_opts.split("{", 1)
                        name_opts = name_part.strip()
                        for opt in opts_part.rstrip("}").split(","):
                            opt = opt.strip()
                            if opt:
                                opts.append(f"-O{opt}")
                    include_patches.extend(["-e", name_opts, *opts])

    for attempt_idx, ver in enumerate(versions_to_try):
        if attempt_idx > 0:
            logging.warning(
                f"Retrying {app_name}/{source}/{arch} with "
                + (f"another build of v{ver}" if ver == version else f"older version {ver}")
                + " due to patch failure..."
            )
            # Cleanup any previous attempt artifacts.
            try:
                input_apk.unlink(missing_ok=True)
            except Exception:
                pass

            input_apk, used_method, retry_compat_errors = _download_version(ver)
            if input_apk is None:
                # Unavailable on every mirror, not just the one that worked
                # before. Per the download-failure rule above, this is not
                # evidence the patches don't support this version, so it is
                # not worth checking yet another older version just to find
                # out it is unavailable too: stop this release attempt here.
                if retry_compat_errors and len(retry_compat_errors) == len(download_methods):
                    raise retry_compat_errors[-1]
                raise _PatchReleaseExhausted(
                    f"Could not download {app_name} v{ver} from any configured mirror"
                )
            version = ver

        # --- Normalize/merge input into .apk when needed ---
        if input_apk.suffix != ".apk":
            # Check if it is a split bundle (contains multiple .apk files or is .apkm/.xapk/.apks)
            is_bundle = False
            try:
                import zipfile
                if zipfile.is_zipfile(input_apk):
                    with zipfile.ZipFile(input_apk, "r") as z:
                        namelist = z.namelist()
                        has_split_apks = any(n.endswith(".apk") for n in namelist)
                        is_bundle = has_split_apks or input_apk.suffix.lower() in [".apkm", ".xapk", ".apks", ".zip"]
            except Exception as e:
                logging.debug(f"Zip inspection failed for {input_apk}: {e}")

            target_apk = input_apk.with_name(f"{input_apk.stem}.apk" if not input_apk.name.endswith(".apk") else input_apk.name)

            if is_bundle:
                logging.info(f"Input file is a bundle ({input_apk.name}), using APKEditor to merge")
                apk_editor = downloader.download_apkeditor()
                merged_apk = input_apk.with_suffix(".apk")
                merged_apk.unlink(missing_ok=True)

                try:
                    utils.run_process([
                        "java", "-jar", str(apk_editor), "m",
                        "-f",
                        "-i", str(input_apk),
                        "-o", str(merged_apk)
                    ], silent=True, check=True)
                    input_apk.unlink(missing_ok=True)
                    input_apk = merged_apk
                except Exception as e:
                    logging.warning(f"APKEditor merge failed ({e}); checking if file can be used as standalone APK")
                    if input_apk.exists():
                        target_apk.unlink(missing_ok=True)
                        os.replace(input_apk, target_apk)
                        input_apk = target_apk
            else:
                logging.info(f"Normalizing standalone APK filename to {target_apk.name}")
                if input_apk != target_apk:
                    target_apk.unlink(missing_ok=True)
                    os.replace(input_apk, target_apk)
                    input_apk = target_apk

            if not input_apk.exists():
                logging.error("Processed APK file not found")
                raise RuntimeError("Processed APK file not found")

            # Clean up filename: remove build number like (1575420) and -1575420.
            # Only strip 6+ digit build-number tokens so legitimate short version
            # segments (e.g. "app-2_0") are not mangled.
            clean_name = re.sub(r'\(\d+\)', '', input_apk.name)  # Remove (1575420)
            clean_name = re.sub(r'-\d{6,}_', '_', clean_name)  # Remove -1575420_ -> _
            if clean_name != input_apk.name:
                clean_apk = input_apk.with_name(clean_name)
                clean_apk.unlink(missing_ok=True)
                os.replace(input_apk, clean_apk)
                input_apk = clean_apk

            logging.info(f"Normalized APK file: {input_apk}")

        # Inspect native ABIs before patching without mutating input_apk (rewriting
        # a signed standalone APK here would strip its signing block and break
        # patches such as SpoofSignature that read stockSigningCertificate()).
        merged_abis = utils.download_abis(input_apk)
        if merged_abis:
            if arch == "universal" and "arm64-v8a" not in merged_abis:
                logging.error(
                    f"Universal build for {app_name} v{version} contains only "
                    f"{sorted(merged_abis)} native libraries; refusing to ship "
                    f"a build that 64-bit-only devices cannot install"
                )
                downloader.record_rejected_abis(merged_abis)
                input_apk.unlink(missing_ok=True)
                continue
            if arch != "universal" and arch not in merged_abis:
                logging.error(
                    f"Build for {app_name} v{version} contains only "
                    f"{sorted(merged_abis)} native libraries, not {arch}; "
                    f"refusing to ship it under the {arch} label"
                )
                downloader.record_rejected_abis(merged_abis)
                input_apk.unlink(missing_ok=True)
                continue

        # Validate APK integrity (safety net: downloads were already validated,
        # but bundle merging / arch stripping can corrupt the file).
        # Note: Only check integrity here, NOT signature. Merged bundles are
        # unsigned (APKEditor doesn't sign); the APK gets signed after patching.
        logging.info("Checking APK integrity...")
        if not utils.check_apk_integrity(input_apk):
            logging.error(f"APK for {app_name} v{version} is corrupt and could not be repaired; trying next version")
            continue

        # Include architecture in output filename
        output_apk = Path(f"{app_name}-{arch}-patch-v{version}.apk")

        cli_output = None
        try:
            # USE DIFFERENT COMMANDS BASED ON SOURCE TYPE
            if is_morphe:
                logging.info("🔧 Using Morphe patching system...")
                morphe_cmd = [
                    "java", "-jar", str(cli),
                    "patch", "--patches", str(patches),
                    "--out", str(output_apk), str(input_apk),
                    *exclude_patches, *include_patches
                ]
                cli_output = utils.run_process(morphe_cmd, capture=True, stream=True)
                if _should_force_build_suffix_match(cli_output, version):
                    logging.info(
                        f"Retrying Morphe patch with -f because APK manifest appends a build suffix to {version}"
                    )
                    output_apk.unlink(missing_ok=True)
                    cli_output = utils.run_process([*morphe_cmd, "-f"], capture=True, stream=True)
            else:
                logging.info("🔧 Using ReVanced patching system...")
                cli_name = Path(cli).name.lower()
                is_revanced_v6_or_newer = utils.is_revanced_cli_v6_or_newer(cli_name)

                if is_revanced_v6_or_newer:
                    cli_output = utils.run_process([
                        "java", "-jar", str(cli),
                        "patch", "-p", str(patches), "-b",
                        "--out", str(output_apk), str(input_apk),
                        *exclude_patches, *include_patches
                    ], capture=True, stream=True)
                else:
                    cli_output = utils.run_process([
                        "java", "-jar", str(cli),
                        "patch", "--patches", str(patches),
                        "--out", str(output_apk), str(input_apk),
                        *exclude_patches, *include_patches
                    ], capture=True, stream=True)

        except subprocess.CalledProcessError as e:
            # Remove temp input apk; we'll re-download if retrying.
            input_apk.unlink(missing_ok=True)
            output_apk.unlink(missing_ok=True)

            patch_output = getattr(e, "output", None) or ""
            previous_code = utils.preferred_version_code(arch, ver)
            required_code = utils.remember_patch_required_version_code(
                patch_output, ver, arch
            )
            if required_code is not None and required_code != previous_code:
                logging.warning(
                    f"Patch metadata requires {app_name} v{ver} APK versionCode "
                    f"{required_code}; cached/selected build was {previous_code or 'not pinned'}. "
                    "Discarding stale cache and retrying this exact app version."
                )
                download_cache.discard_apk(app_name, ver, arch, previous_code)
                download_cache.discard_apk(app_name, ver, arch, None)
                # Insert the same app version immediately after this attempt.
                # The version-scoped pin makes the next download exact and
                # does not leak this versionCode into older candidate versions.
                versions_to_try.insert(attempt_idx + 1, ver)
                continue

            if _should_retry_with_older_version(getattr(e, "output", None)):
                if _try_another_build(ver):
                    _journal("patch", version, getattr(e, "output", None), remembered=False)
                    versions_to_try.insert(attempt_idx + 1, ver)
                    continue
                remembered = _remember_failed_pair(
                    version, "patch failed: " + _failure_summary(getattr(e, "output", None)),
                )
                _journal("patch", version, getattr(e, "output", None), remembered=remembered)
                if attempt_idx < len(versions_to_try) - 1:
                    continue
                # Every candidate version of this release failed to patch
                # for a version-compatibility-shaped reason. This release
                # itself may simply be broken (not any one app version);
                # run_build()'s release-fallback can still retry an older
                # release of the same patch repo.
                raise _PatchReleaseExhausted(
                    f"All {len(versions_to_try)} candidate versions of {app_name} "
                    f"failed to patch against this release"
                ) from e
            # Not a version-compatibility-shaped failure (a tooling crash,
            # disk/Java problem, etc.) -- retrying with a different app
            # version or an older patch release would not help either, so
            # fail loudly and immediately as before.
            _journal("other", version, getattr(e, "output", None),
                     error=f"patch tool exited with code {e.returncode}")
            raise

        rejection = _unpatched_build_reason(cli_output, version)
        if rejection:
            logging.error(f"❌ {rejection}")
            if _try_another_build(ver):
                _journal("patch", version, error=rejection, remembered=False)
                input_apk.unlink(missing_ok=True)
                output_apk.unlink(missing_ok=True)
                versions_to_try.insert(attempt_idx + 1, ver)
                continue
            remembered = _remember_failed_pair(version, rejection)
            _journal("patch", version, error=rejection, remembered=remembered)
            input_apk.unlink(missing_ok=True)
            output_apk.unlink(missing_ok=True)
            if attempt_idx < len(versions_to_try) - 1:
                continue
            raise _PatchReleaseExhausted(rejection)

        # Patch succeeded -> cleanup input and sign.
        input_apk.unlink(missing_ok=True)
        _record_applied_patches(cli_output)

        # Optional second pass: extra patch bundles requested for this build
        # (EXTRA_PATCH_SOURCES, set by the manual workflow updater switch). A no-op
        # otherwise (the daily automatic build never requests any).
        applied_extras = extra_patches.apply_extra_patches(
            output_apk, app_name, source, arch,
            env_channel(),
        )
        _record_extra_patches(applied_extras or [])

        
        # Extract the patch bundle version from the downloaded patches
        # filename (Morphe .mpp, ReVanced .rvp, or legacy ReVanced .jar).
        patch_version = utils.extract_patch_bundle_version(Path(patches).name)

        if patch_version == "unknown":
            logging.warning(
                f"Could not detect patch version from: {patches}"
            )

        # Use one filename convention for every patch source. Keep the app
        # version first (before the source and patch version), matching the
        # established Anddea-style naming convention.
        channel = env_channel()
        signed_apk = Path(
            apk_filename(app_name, version, source, patch_version, channel)
        )

        apksigner = utils.find_apksigner()
        if not apksigner:
            raise RuntimeError("apksigner not found")

        # --- ARCHITECTURE-SPECIFIC LIB STRIPPING (POST-PATCH, PRE-SIGN) ---
        # Strip excluded ABIs on output_apk after patching succeeds so input_apk
        # retains its stock developer signature for patches that inspect it.
        strip_patterns = {
            "arm64-v8a": ["lib/x86/*", "lib/x86_64/*", "lib/armeabi-v7a/*"],
            "armeabi-v7a": ["lib/x86/*", "lib/x86_64/*", "lib/arm64-v8a/*"],
        }.get(arch, ["lib/x86/*", "lib/x86_64/*"])
        stripped = utils.strip_zip_entries(output_apk, strip_patterns)

        if app_name in ("tiktok", "twitter", "x-new"):
            from src.play_updates import disable_play_store_updates
            disable_play_store_updates(output_apk)

        # Capture the patched APK baseline after all existing transformations.
        # The universal versionName rewrite must be the final manifest mutation
        # before zipaligning and signing.
        try:
            original_metadata = version_name.read_metadata(output_apk)
        except RuntimeError as e:
            # A patched APK can be produced successfully but contain an
            # invalid resource table for a particular app version. Treat an
            # aapt inspection failure like a version-compatibility failure so
            # the next compatible APK, then the next patch release, gets a
            # chance instead of aborting the whole manual build immediately.
            if "aapt failed" not in str(e).lower():
                raise
            logging.warning(
                f"{app_name} v{version}: patched APK failed aapt validation; "
                "trying the next compatible version"
            )
            output_apk.unlink(missing_ok=True)
            _journal("patch", version, error=str(e))
            if attempt_idx < len(versions_to_try) - 1:
                continue
            raise _PatchReleaseExhausted(
                f"All {len(versions_to_try)} candidate versions of {app_name} "
                "failed APK validation against this patch release"
            ) from e
        if not original_metadata["version_name"]:
            raise RuntimeError(f"APK for {app_name} has an empty original versionName")
        # Deliberately shorter than the GitHub release title: no app label.
        expected_version_name = version_name.build_version_name(
            app_version=original_metadata["version_name"],
            patch_version=patch_version,
        )
        metadata_snapshot = output_apk.with_name(output_apk.name + ".metadata.json")
        version_name.save_snapshot(output_apk, metadata_snapshot)
        logging.info(
            "Updating APK versionName: %r -> %r",
            original_metadata["version_name"], expected_version_name
        )
        version_name.set_version_name(output_apk, expected_version_name)

        # Rewriting AndroidManifest.xml changes ZIP offsets. Every APK must be
        # zipaligned after this rewrite and before its final signature.
        zipalign = shutil.which("zipalign")
        if not zipalign:
            for cand in (
                Path(apksigner).with_name("zipalign"),
                Path(apksigner).with_name("zipalign.exe"),
            ):
                if cand.exists():
                    zipalign = str(cand)
                    break
        if not zipalign:
            metadata_snapshot.unlink(missing_ok=True)
            raise RuntimeError("zipalign not found; refusing to sign an unaligned APK")
        aligned_apk = output_apk.with_suffix(".aligned.apk")
        utils.run_process([
            zipalign, "-f", "-P", "16", "4", str(output_apk), str(aligned_apk)
        ])
        aligned_apk.replace(output_apk)

        try:
            utils.run_process([
                str(apksigner), "sign", "--verbose",
                "--ks", "keystore/public.jks",
                "--ks-pass", "pass:public",
                "--key-pass", "pass:public",
                "--ks-key-alias", "public",
                "--in", str(output_apk), "--out", str(signed_apk)
            ], capture=True, stream=True)
        except Exception as e:
            logging.warning(f"Standard signing failed: {e}")
            logging.info("Trying alternative signing method...")

            utils.run_process([
                str(apksigner), "sign", "--verbose",
                "--min-sdk-version", "21",
                "--ks", "keystore/public.jks",
                "--ks-pass", "pass:public",
                "--key-pass", "pass:public",
                "--ks-key-alias", "public",
                "--in", str(output_apk), "--out", str(signed_apk)
            ], capture=True, stream=True)

        try:
            utils.run_process([
                sys.executable, "scripts/verify_version_name.py",
                "--before", str(metadata_snapshot),
                "--apk", str(signed_apk),
                "--expected", expected_version_name,
                "--apksigner", str(apksigner),
                "--zipalign", str(zipalign),
            ], capture=True, stream=True)
        finally:
            metadata_snapshot.unlink(missing_ok=True)

        output_apk.unlink(missing_ok=True)
        print(f"✅ APK built: {signed_apk.name}")
        build_report.note_used(version, bundle_version, current_tool)
        return str(signed_apk)

    # If we got here, every candidate version failed (e.g. integrity-check
    # or ABI-mismatch `continue`s above ran out the loop without an
    # explicit raise). Same as the other exhaustion points: let run_build()
    # decide whether an older patch release is worth trying.
    raise _PatchReleaseExhausted(
        f"No candidate version of {app_name} could be built from this release"
    )

def newest_patch_file(files: list, chosen: Path) -> Path:
    """Some patch releases also carry older bundles (patches-0.11.0-dev.6.mpp
    next to patches-0.11.0-dev.7.mpp). Use the newest one, not the first in
    the release's asset order."""
    same = [Path(f) for f in files
            if Path(f).suffix == Path(chosen).suffix and "patches" in Path(f).name.lower()]
    best = Path(chosen)
    for f in same:
        cmp = release_floor.compare_patch_versions(
            utils.extract_patch_bundle_version(f.name),
            utils.extract_patch_bundle_version(best.name))
        if cmp and cmp > 0:
            best = f
    if best != Path(chosen):
        logging.info(f"Several patch bundles in this release; using the newest: {best.name}")
    return best


def run_build(app_name: str, source: str, arch: str = "universal") -> str | None:
    """Build APK for specific architecture.

    Tries the source's newest patch release first. If every supported app
    version fails to patch against it (_PatchReleaseExhausted), retries
    against the next older release of the same patch repo -- dev builds
    included -- up to downloader.MAX_PATCH_RELEASES releases total, instead
    of giving up the moment the newest release turns out broken. Sources
    pinned to an exact tag (or "latest") are unaffected: for those,
    downloader.get_patch_release_candidates() returns a single [None]
    release, so this is exactly one attempt, identical to before.
    """
    downloader.reset_platform_breaker()
    floor = release_floor.current_floor()
    limit = downloader.MAX_PATCH_RELEASES_AUTO if floor else downloader.MAX_PATCH_RELEASES
    releases = downloader.get_patch_release_candidates(source, limit=limit)
    if releases and releases[0]:
        build_report.note_newest(patch_version=str(releases[0].get("tag_name") or ""))
    if floor and floor.app_version:
        # Patch releases below the published one are never used; drop them by
        # tag before anything is downloaded.
        kept = [r for r in releases
                if r is None or floor.patch_allowed(str(r.get("tag_name") or ""))]
        if len(kept) < len(releases):
            logging.info(
                f"Leaving out {len(releases) - len(kept)} patch release(s) older than "
                f"the published patches v{floor.patch_version}"
            )
        releases = kept or [None]

    last_exhausted: _PatchReleaseExhausted | None = None
    for release_idx, patch_release in enumerate(releases):
        if release_idx > 0:
            tag = (patch_release or {}).get("tag_name", "unknown")
            logging.warning(
                f"Every supported version of {app_name} failed to patch "
                f"against the previous patch release; retrying against "
                f"release {tag} ({release_idx + 1}/{len(releases)})..."
            )
        try:
            return _run_build_once(app_name, source, arch, patch_release=patch_release)
        except _PatchReleaseExhausted as e:
            logging.warning(f"{app_name}: exhausted candidate versions for this patch release: {e}")
            last_exhausted = e
            continue

    if last_exhausted:
        raise last_exhausted
    return None


def _build_arches_with_fallback(app_name: str, source: str, arches: list[str]) -> list[str]:
    """Build the requested architectures, degrading to the next best ABI on failure.

    Every app follows the same preference order: universal -> arm64-v8a ->
    armeabi-v7a. If a requested target cannot be produced (typically because the
    only downloadable APK for that version is a lower-ABI split), the next best
    ABI is attempted instead of shipping the lower-ABI build as "universal" or
    failing outright. Once a target in a fallback chain succeeds, the chain
    stops: a universal build that degrades to arm64-v8a does not also produce
    an armeabi-v7a APK. Explicitly requested architectures are still all built
    (for example an app configured for both arm64-v8a and armeabi-v7a).
    """
    downloader.clear_rejected_abis()
    built_apks: list[str] = []
    attempted: set[str] = set()

    for requested in arches:
        chain = [downloader.normalize_arch(requested), *downloader.fallback_arches(requested)]
        for arch in chain:
            if arch in attempted:
                continue
            attempted.add(arch)
            logging.info(f"🔨 Building {app_name} for {arch} architecture...")
            # A raised error means the APK was produced but patching/merging
            # failed; retrying another ABI would re-download the same app build
            # and fail the same way. Only a None return (no usable download for
            # this ABI) is worth retrying with the next ABI.
            apk_path = run_build(app_name, source, arch)
            if apk_path:
                built_apks.append(apk_path)
                print(f"✅ Built {arch} version: {Path(apk_path).name}")
                break
            further = [a for a in downloader.fallback_arches(arch) if a not in attempted]
            if further:
                logging.warning(
                    f"{arch} build for {app_name} produced no APK; falling back to "
                    f"{', '.join(further)} (preference: {' -> '.join(downloader.ARCH_PRIORITY)})"
                )
    return built_apks


def _report_skip(app_name: str, source: str, reason: str) -> None:
    floor = release_floor.current_floor()
    published = floor.describe() if floor else "unknown"
    message = (
        f"{app_name}/{source}: nothing new to publish, release left as is "
        f"(published {published}). Last reason: {reason}. "
        f"The next scheduled run tries again."
    )
    print(f"::notice title=Skipped {app_name}/{source}::{message}")
    summary = getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write(f"- ⏭ **{app_name}/{source}**: {message}\n")


def _build_and_maybe_skip(app_name: str, source: str, arches: list[str]) -> list[str]:
    """Build, but under a RELEASE_POLICY treat "no newer pair worked" as a skip.

    The automatic build must not fail an app just because nothing newer than
    its current release can be built today (the newest app is not on the
    mirrors yet, the new patches do not apply, or nothing changed at all):
    the release stays as it is and tomorrow's run tries again. Tool crashes
    and other errors still fail the job.
    """
    try:
        built = _build_arches_with_fallback(app_name, source, arches)
    except _PatchReleaseExhausted as e:
        if release_floor.current_floor() is None:
            raise
        _report_skip(app_name, source, str(e))
        # Green either way; "failed" when something really broke on the way.
        build_report.finish(app_name, source,
                            "failed" if build_failures.has_entries(app_name, source)
                            else "skipped")
        exit(0)
    except Exception as e:
        if not build_failures.has_entries(app_name, source):
            build_failures.record(app_name, source, "other",
                                  error=f"{type(e).__name__}: {e}")
        build_report.finish(app_name, source, "failed")
        raise
    build_report.finish(app_name, source, "published" if built else "failed")
    if built:
        # The page lists builds that did not publish; attempts that failed on
        # the way to a working build are not errors of this run.
        build_failures.discard(app_name, source)
    else:
        build_failures.record(app_name, source, "other", error="no APK was built")
    return built


def _patch_repo(source: str) -> str:
    """owner/repo of the source's patch entry, or "" (for cache pruning)."""
    path = utils.find_config_file(Path("sources"), source)
    try:
        entries = json.loads(path.read_text(encoding="utf-8")) if path else []
    except Exception:
        return ""
    for entry in entries[1:] if isinstance(entries, list) else []:
        if isinstance(entry, dict) and entry.get("user") and entry.get("repo") \
                and not downloader._is_tool_entry(entry):
            return f"{entry['user']}/{entry['repo']}"
    return ""


def main():
    download_cache.prune_resources()
    app_name = getenv("APP_NAME")
    source = getenv("SOURCE")
    floor = release_floor.current_floor()
    if floor and floor.app_version and app_name and source:
        download_cache.prune_below_published(
            app_name, floor.app_version, _patch_repo(source), floor.patch_version)

    if not app_name or not source:
        logging.error("APP_NAME and SOURCE environment variables must be set")
        exit(1)

    # Read arch-config.json
    arch_config_path = Path("arch-config.json")
    if arch_config_path.exists():
        with open(arch_config_path) as f:
            arch_config = json.load(f)
        
        # Find arches for this app
        arches = [(getenv("ARCH") or "universal").strip()]
        for config in arch_config:
            if not getenv("ARCH") and config["app_name"] == app_name and config["source"] == source:
                arches = config["arches"]
                break
        
        built_apks = _build_and_maybe_skip(app_name, source, arches)
        
        # Summary
        print(f"\n🎯 Built {len(built_apks)} APK(s) for {app_name}:")
        for apk in built_apks:
            print(f"  📱 {Path(apk).name}")
        if not built_apks:
            logging.error(f"❌ No APKs built for {app_name}; failing the job.")
            exit(1)
        
    else:
        # Fallback to universal (and per-ABI variants if universal rejects single-ABI downloads)
        logging.warning("arch-config.json not found, building universal only")
        built_apks = _build_and_maybe_skip(app_name, source, ["universal"])
        if built_apks:
            for apk in built_apks:
                print(f"🎯 Final APK path: {apk}")
        else:
            logging.error(f"❌ No APK built for {app_name}; failing the job.")
            exit(1)

if __name__ == "__main__":
    main()
