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
)
from src.channel import apk_filename, normalize_channel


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
                      pending_app_version: str = "") -> None:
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


# Mirrors in the order they are asked for an APK. Looked up by name on every
# build (not bound at import time) so tests can patch the downloader module.
_DOWNLOAD_METHOD_NAMES = (
    "download_apkmirror",
    "download_apkpure",
    "download_aptoide",
    "download_uptodown",
    "download_apkfab",
    "download_androidapksbox",
    "download_github",
    "download_codeberg",
    "download_apkcombo",
)

# Native library folders removed from the patched APK per target ABI.
_STRIP_PATTERNS = {
    "arm64-v8a": ["lib/x86/*", "lib/x86_64/*", "lib/armeabi-v7a/*"],
    "armeabi-v7a": ["lib/x86/*", "lib/x86_64/*", "lib/arm64-v8a/*"],
}
_DEFAULT_STRIP_PATTERNS = ["lib/x86/*", "lib/x86_64/*"]

# Apps whose patched build must stop Google Play from replacing it.
_DISABLE_PLAY_UPDATES = ("tiktok", "twitter", "x-new")

_BUNDLE_SUFFIXES = (".apkm", ".xapk", ".apks", ".zip")

_KEYSTORE_ARGS = [
    "--ks", "keystore/public.jks",
    "--ks-pass", "pass:public",
    "--key-pass", "pass:public",
    "--ks-key-alias", "public",
]


def _download_methods() -> list:
    return [getattr(downloader, name) for name in _DOWNLOAD_METHOD_NAMES]


def _current_channel() -> str:
    return normalize_channel(getenv("CHANNEL", "auto"))


def _detect_morphe(download_files: list[Path], source: str) -> bool:
    """True for a Morphe source, False for ReVanced: by CLI name, then by
    patch file extension, then by the source name."""
    for file in download_files:
        name = file.name.lower()
        if "morphe-cli" in name:
            return True
        if "revanced-cli" in name:
            return False
    for file in download_files:
        if file.suffix == ".mpp":
            return True
        if file.suffix in (".rvp", ".jar") and "patches" in file.name.lower():
            return False
    return "morphe" in source.lower() or "custom" in source.lower()


def _find_tools(download_files: list[Path], is_morphe: bool) -> tuple[Path | None, Path | None]:
    """The patch CLI and the patch bundle among the downloaded files."""
    find = utils.find_file
    if is_morphe:
        cli = (find(download_files, contains="morphe-cli", suffix=".jar", exclude=["dev"])
               or find(download_files, contains="morphe", suffix=".jar")
               or find(download_files, suffix=".jar"))
        patches = (find(download_files, contains="patches", suffix=".mpp")
                   or find(download_files, suffix=".mpp"))
    else:
        cli = find(download_files, contains="revanced-cli", suffix=".jar")
        patches = (find(download_files, contains="patches", suffix=".rvp")
                   or find(download_files, contains="patches", suffix=".jar"))
    return cli, patches


class _Build:
    """One build attempt of an app against one patch release: the tools, the
    release floor and the bookkeeping shared by every step."""

    def __init__(self, app_name: str, source: str, arch: str, cli: Path, patches: Path,
                 is_morphe: bool, floor):
        self.app_name = app_name
        self.source = source
        self.arch = arch
        self.cli = cli
        self.patches = patches
        self.is_morphe = is_morphe
        self.floor = floor
        self.bundle_version = utils.extract_patch_bundle_version(Path(patches).name)
        self.current_tool = release_floor.tool_file_version(cli.name)
        self.channel = _current_channel()
        self.download_methods = _download_methods()

    # -- bookkeeping ---------------------------------------------------------

    def remember_failed_pair(self, version: str, reason: str) -> bool:
        # The published pair already patched once (with an older tool); a
        # failure with a newer tool must not block it for later tool updates.
        floor = self.floor
        if (floor and floor.app_version == version
                and release_floor.compare_patch_versions(self.bundle_version,
                                                         floor.patch_version) == 0):
            logging.info(f"Not remembering the published pair {version} + patches "
                         f"v{self.bundle_version} as failed")
            return False
        failed_pairs.record(self.app_name, self.source, self.channel, version,
                            self.bundle_version, reason, tool=self.current_tool)
        return failed_pairs.is_active()

    def journal(self, kind: str, version: str, output: str | None = None, error: str = "",
                remembered: bool = False) -> None:
        names, parsed = build_failures.parse_patch_output(output) if output else ([], "")
        build_report.note(
            version, self.bundle_version,
            {"patch": "patch-failed", "download": "download-failed"}.get(kind, "other"),
            failed_patches=names, error=parsed or error,
        )
        build_failures.record(
            self.app_name, self.source, kind, channel=self.channel,
            app_version=version, patch_version=self.bundle_version, failed_patches=names,
            error=parsed or error, remembered=remembered,
        )

    def all_mirrors_rejected(self, compat_errors: list[Exception]) -> bool:
        return bool(compat_errors) and len(compat_errors) == len(self.download_methods)

    # -- candidate versions --------------------------------------------------

    def candidate_versions(self) -> list[str]:
        """Patch-compatible app versions to try, newest first, after the release floor.

        Resolved ONCE, so every mirror gets a turn at the newest version
        before any mirror gets a second turn at an older one. Each mirror
        resolving (and separately exhausting) its own full version list meant
        a single mirror rejecting every request (e.g. APKMirror answering
        HTTP 403 on everything) was retried against every candidate version
        before the build ever reached a mirror that might have had the file.
        """
        platform_names = [m.__name__.replace("download_", "") for m in self.download_methods]
        candidates, version_mode = downloader.get_candidate_versions(
            self.app_name, str(self.cli), str(self.patches), platform_names
        )
        downloader.set_version_mode(version_mode)
        newest_app = ""
        for v in candidates:
            if not newest_app or (release_floor.compare_app_versions(v, newest_app) or 0) > 0:
                newest_app = v
        build_report.note_newest(app_version=newest_app, patch_version=self.bundle_version,
                                 tool=self.current_tool)
        if self.floor:
            candidates = self._apply_floor(candidates)
        return list(candidates)

    def _apply_floor(self, candidates: list[str]) -> list[str]:
        floor, bundle, tool = self.floor, self.bundle_version, self.current_tool
        known_bad = [v for v in candidates
                     if failed_pairs.is_failed(self.app_name, self.source, self.channel,
                                               v, bundle, tool)]
        if known_bad:
            logging.info(
                f"Not trying {', '.join(known_bad)} with patches v{bundle}: "
                f"this pair already failed to patch with {tool or 'this tool'} "
                f"(failed-pairs.json)"
            )
        for v in known_bad:
            build_report.note(v, bundle, "pair-remembered",
                              detail=f"already failed with {tool or 'this tool'}")
        candidates = [v for v in candidates if v not in known_bad]
        allowed = [v for v in candidates if floor.pair_allowed(v, bundle)]
        dropped = [v for v in candidates if v not in allowed]
        for v in dropped:
            build_report.note(v, bundle, "floor",
                              detail=f"not newer than the published {floor.describe()}")
        if dropped:
            logging.info(
                f"Not trying {', '.join(dropped)} with patches v{bundle}: "
                f"not newer than the published {floor.describe()}"
                + ("" if floor.force or floor.tool_upgraded
                   else " (same pair is published only when forced or with a newer build tool)")
            )
        if not allowed:
            raise _NothingNewToPublish(
                f"patches v{bundle} support nothing newer than the "
                f"published {floor.describe()}"
            )
        return allowed

    # -- downloading ---------------------------------------------------------

    def download_version(self, ver: str) -> tuple[Path | None, object | None, list[Exception]]:
        """Try every mirror for exactly one app version. Returns the usable
        APK and the method that produced it, or (None, None, compat_errors)
        if no mirror had a usable copy of this version."""
        app_name, arch = self.app_name, self.arch
        compat_errors: list[Exception] = []
        # A download of the right version name but another build (versionCode)
        # than the patches declare: kept only in case no mirror has the declared one.
        other_build: tuple[Path, object] | None = None
        wanted_code = utils.preferred_version_code(arch)
        cached, cached_meta = download_cache.get_apk(app_name, ver, arch, wanted_code)
        if cached is not None:
            downloader.set_apk_metadata(cached_meta)
            return cached, "cache", compat_errors
        for method in self.download_methods:
            try:
                apk_path, got_ver, _ = method(app_name, str(self.cli), str(self.patches), arch,
                                              override_version=ver)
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
            # libraries) is not a rejection; the post-merge guard is the backstop.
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
                if got_code is not None and got_code != wanted_code:
                    logging.warning(
                        f"{method.__name__} served versionCode {got_code}, the patches declare "
                        f"{wanted_code}; trying the next source for that build"
                    )
                    if other_build is None:
                        kept = apk_path.with_name(f"other-build-{got_code}-{apk_path.name}")
                        apk_path.replace(kept)
                        other_build = (kept, method)
                    else:
                        apk_path.unlink(missing_ok=True)
                    continue
                if got_code == wanted_code:
                    logging.info(f"✓ {method.__name__} served the declared versionCode {wanted_code}")
            if other_build is not None:
                other_build[0].unlink(missing_ok=True)
            download_cache.put_apk(app_name, ver, arch, wanted_code, apk_path,
                                   downloader.get_apk_metadata())
            return apk_path, method, compat_errors
        if other_build is not None:
            logging.warning(
                f"No source had versionCode {wanted_code}; using {other_build[0].name} "
                f"from {other_build[1].__name__}"
            )
            original = other_build[0].with_name(other_build[0].name.split("-", 3)[3])
            other_build[0].replace(original)
            # Not cached: a later run should look for the declared build again.
            return original, other_build[1], compat_errors
        return None, None, compat_errors

    def download_first(self, versions: list[str]) -> tuple[Path, str, list[str], str]:
        """Download the newest candidate, or an allowed older one when the
        newest is not on any mirror yet.

        Returns (apk, version, versions still worth trying from that one on,
        newest version that could not be downloaded or "").
        """
        app_name = self.app_name
        version = versions[0]
        input_apk, _, compat_errors = self.download_version(version)
        if input_apk is not None:
            return input_apk, version, versions, ""

        logging.error(f"❌ Failed to download {app_name} v{version} from any mirror")
        self.journal("download", version, error="no mirror had this app version")
        if self.all_mirrors_rejected(compat_errors):
            # Every mirror rejected the package as unsupported: surface the
            # clear error instead of a generic "no download" so the patch
            # source/config gets fixed.
            raise compat_errors[-1]
        # The newest version is often missing from mirrors for a day or two
        # after its release. Try the next patch-compatible versions, but only
        # ones newer than what is already published: an older build would
        # downgrade the release. Otherwise stop; run_build()'s release
        # fallback may still retry against an older patch release.
        previous = _previously_published_version(app_name, self.source)
        if self.floor:
            # Already limited to pairs newer than the published one.
            fallbacks = versions[1:1 + DOWNLOAD_FALLBACK_VERSIONS]
        else:
            fallbacks = select_download_fallbacks(versions, previous)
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
            input_apk, _, _ = self.download_version(fallback_ver)
            if input_apk is not None:
                return (input_apk, fallback_ver,
                        versions[versions.index(fallback_ver):], version)
        raise _PatchReleaseExhausted(
            f"Could not download {app_name} v{version} from any configured mirror"
        )

    def redownload(self, ver: str) -> Path:
        """Download an older candidate after a patch failure, or end this release."""
        input_apk, _, compat_errors = self.download_version(ver)
        if input_apk is not None:
            return input_apk
        # Unavailable on every mirror, not just the one that worked before.
        # Not evidence the patches don't support this version, so it is not
        # worth checking yet another older version just to find out it is
        # unavailable too: stop this release attempt here.
        if self.all_mirrors_rejected(compat_errors):
            raise compat_errors[-1]
        raise _PatchReleaseExhausted(
            f"Could not download {self.app_name} v{ver} from any configured mirror"
        )

    # -- patching ------------------------------------------------------------

    def abi_mismatch(self, input_apk: Path, version: str) -> bool:
        """True (and the APK deleted) when its native libraries cannot serve
        the target ABI. Inspects without rewriting the APK, so its stock
        signing block survives for patches such as SpoofSignature."""
        merged_abis = utils.download_abis(input_apk)
        if not merged_abis:
            return False
        arch = self.arch
        if arch == "universal" and "arm64-v8a" not in merged_abis:
            logging.error(
                f"Universal build for {self.app_name} v{version} contains only "
                f"{sorted(merged_abis)} native libraries; refusing to ship "
                f"a build that 64-bit-only devices cannot install"
            )
        elif arch != "universal" and arch not in merged_abis:
            logging.error(
                f"Build for {self.app_name} v{version} contains only "
                f"{sorted(merged_abis)} native libraries, not {arch}; "
                f"refusing to ship it under the {arch} label"
            )
        else:
            return False
        downloader.record_rejected_abis(merged_abis)
        input_apk.unlink(missing_ok=True)
        return True

    def run_patcher(self, input_apk: Path, output_apk: Path, version: str,
                    selection: list[str]) -> str | None:
        """Run the patch CLI; returns its output. Raises CalledProcessError."""
        cli, patches = str(self.cli), str(self.patches)
        io_args = ["--out", str(output_apk), str(input_apk), *selection]
        if self.is_morphe:
            logging.info("🔧 Using Morphe patching system...")
            cmd = ["java", "-jar", cli, "patch", "--patches", patches, *io_args]
            output = utils.run_process(cmd, capture=True, stream=True)
            if _should_force_build_suffix_match(output, version):
                logging.info(
                    f"Retrying Morphe patch with -f because APK manifest appends a build suffix to {version}"
                )
                output_apk.unlink(missing_ok=True)
                output = utils.run_process([*cmd, "-f"], capture=True, stream=True)
            return output
        logging.info("🔧 Using ReVanced patching system...")
        if utils.is_revanced_cli_v6_or_newer(Path(cli).name.lower()):
            cmd = ["java", "-jar", cli, "patch", "-p", patches, "-b", *io_args]
        else:
            cmd = ["java", "-jar", cli, "patch", "--patches", patches, *io_args]
        return utils.run_process(cmd, capture=True, stream=True)

    def finish_apk(self, output_apk: Path, version: str) -> Path:
        """Strip ABIs, rewrite versionName, zipalign, sign and verify the patched APK."""
        app_name = self.app_name
        patch_version = self.bundle_version
        if patch_version == "unknown":
            logging.warning(f"Could not detect patch version from: {self.patches}")
        # One filename convention for every patch source, app version first.
        signed_apk = Path(apk_filename(app_name, version, self.source, patch_version,
                                       self.channel))

        apksigner = utils.find_apksigner()
        if not apksigner:
            raise RuntimeError("apksigner not found")

        # Strip excluded ABIs after patching so input_apk kept its stock
        # developer signature for patches that inspect it.
        utils.strip_zip_entries(output_apk, _STRIP_PATTERNS.get(self.arch, _DEFAULT_STRIP_PATTERNS))

        if app_name in _DISABLE_PLAY_UPDATES:
            from src.play_updates import disable_play_store_updates
            disable_play_store_updates(output_apk)

        # The universal versionName rewrite must be the final manifest
        # mutation before zipaligning and signing.
        original_metadata = version_name.read_metadata(output_apk)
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

        # Rewriting AndroidManifest.xml changes ZIP offsets: zipalign before signing.
        zipalign = _find_zipalign(apksigner)
        if not zipalign:
            metadata_snapshot.unlink(missing_ok=True)
            raise RuntimeError("zipalign not found; refusing to sign an unaligned APK")
        aligned_apk = output_apk.with_suffix(".aligned.apk")
        utils.run_process([zipalign, "-f", "-P", "16", "4", str(output_apk), str(aligned_apk)])
        aligned_apk.replace(output_apk)

        _sign_apk(apksigner, output_apk, signed_apk)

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
        return signed_apk


def _read_patch_selection(app_name: str, source: str) -> list[str]:
    """CLI arguments from patches/<app>-<source>.txt.

    ``-Name`` disables a patch; ``+Name`` enables one, with inline options
    ``+ Patch name {key=value, key2=value2}`` becoming
    ``-e "Patch name" -Okey=value -Okey2=value2``. Disables come first.
    """
    exclude: list[str] = []
    include: list[str] = []
    path = Path("patches") / f"{app_name}-{source}.txt"
    if not path.exists():
        return []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line.startswith("-"):
            exclude.extend(["-d", line[1:].strip()])
        elif line.startswith("+"):
            name = line[1:].strip()
            opts: list[str] = []
            if "{" in name and name.rstrip().endswith("}"):
                name_part, opts_part = name.split("{", 1)
                name = name_part.strip()
                opts = [f"-O{o.strip()}" for o in opts_part.rstrip("}").split(",") if o.strip()]
            include.extend(["-e", name, *opts])
    return [*exclude, *include]


def _normalize_input_apk(input_apk: Path) -> Path:
    """Turn a downloaded bundle (.apkm/.xapk/.apks) into one .apk, or give a
    standalone APK an .apk name, and drop build numbers from the filename."""
    if input_apk.suffix == ".apk":
        return input_apk

    is_bundle = False
    try:
        import zipfile
        if zipfile.is_zipfile(input_apk):
            with zipfile.ZipFile(input_apk, "r") as z:
                has_split_apks = any(n.endswith(".apk") for n in z.namelist())
            is_bundle = has_split_apks or input_apk.suffix.lower() in _BUNDLE_SUFFIXES
    except Exception as e:
        logging.debug(f"Zip inspection failed for {input_apk}: {e}")

    target_apk = input_apk.with_name(f"{input_apk.stem}.apk")

    if is_bundle:
        logging.info(f"Input file is a bundle ({input_apk.name}), using APKEditor to merge")
        apk_editor = downloader.download_apkeditor()
        merged_apk = input_apk.with_suffix(".apk")
        merged_apk.unlink(missing_ok=True)
        try:
            utils.run_process([
                "java", "-jar", str(apk_editor), "m", "-f",
                "-i", str(input_apk), "-o", str(merged_apk),
            ], silent=True, check=True)
            input_apk.unlink(missing_ok=True)
            input_apk = merged_apk
        except Exception as e:
            logging.warning(f"APKEditor merge failed ({e}); checking if file can be used as standalone APK")
            if input_apk.exists():
                input_apk = _move(input_apk, target_apk)
    else:
        logging.info(f"Normalizing standalone APK filename to {target_apk.name}")
        if input_apk != target_apk:
            input_apk = _move(input_apk, target_apk)

    if not input_apk.exists():
        logging.error("Processed APK file not found")
        raise RuntimeError("Processed APK file not found")

    # Remove build numbers like (1575420) and -1575420_. Only 6+ digit tokens,
    # so legitimate short version segments (e.g. "app-2_0") are not mangled.
    clean_name = re.sub(r'\(\d+\)', '', input_apk.name)
    clean_name = re.sub(r'-\d{6,}_', '_', clean_name)
    if clean_name != input_apk.name:
        input_apk = _move(input_apk, input_apk.with_name(clean_name))

    logging.info(f"Normalized APK file: {input_apk}")
    return input_apk


def _move(src: Path, dst: Path) -> Path:
    dst.unlink(missing_ok=True)
    os.replace(src, dst)
    return dst


def _find_zipalign(apksigner: str) -> str | None:
    """zipalign on PATH, or next to apksigner in the build-tools folder."""
    found = shutil.which("zipalign")
    if found:
        return found
    for cand in (Path(apksigner).with_name("zipalign"), Path(apksigner).with_name("zipalign.exe")):
        if cand.exists():
            return str(cand)
    return None


def _sign_apk(apksigner: str, unsigned: Path, signed: Path) -> None:
    """Sign with the public keystore; retry with --min-sdk-version 21 on failure."""
    base = [str(apksigner), "sign", "--verbose"]
    io_args = ["--in", str(unsigned), "--out", str(signed)]
    try:
        utils.run_process([*base, *_KEYSTORE_ARGS, *io_args], capture=True, stream=True)
    except Exception as e:
        logging.warning(f"Standard signing failed: {e}")
        logging.info("Trying alternative signing method...")
        utils.run_process([*base, "--min-sdk-version", "21", *_KEYSTORE_ARGS, *io_args],
                          capture=True, stream=True)


def _prepare_build(app_name: str, source: str, arch: str,
                   patch_release: dict | None) -> "_Build | None":
    """Download the tools of one patch release and check it against the floor."""
    download_files, _ = downloader.download_required(source, patch_release=patch_release)

    logging.info(f"📦 Downloaded {len(download_files)} files for {source}:")
    for file in download_files:
        logging.info(f"  - {file.name} ({file.stat().st_size} bytes)")

    is_morphe = _detect_morphe(download_files, source)
    logging.info(f"🔍 Detected: {'Morphe' if is_morphe else 'ReVanced'} source type")

    cli, patches = _find_tools(download_files, is_morphe)
    for label, found in (("CLI", cli), ("Patches", patches)):
        if not found:
            logging.error(f"❌ {label} not found for source: {source}")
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
    build = _Build(app_name, source, arch, cli, patches, is_morphe, floor)
    if floor and not floor.patch_allowed(build.bundle_version):
        raise _NothingNewToPublish(
            f"patches v{build.bundle_version} are older than the published "
            f"{floor.describe()}"
        )
    return build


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
    build = _prepare_build(app_name, source, arch, patch_release)
    if build is None:
        return None

    versions = build.candidate_versions()
    if not versions:
        logging.error(f"❌ No candidate version available to build for {app_name}")
        return None

    input_apk, version, versions, pending_app_version = build.download_first(versions)

    # Record how the version was chosen (latest store vs patch-declared)
    # while it is still known; build records persist it for the planner.
    _write_build_meta(downloader.get_version_mode(), build_started_at, pending_app_version)

    selection = _read_patch_selection(app_name, source)

    for attempt_idx, ver in enumerate(versions):
        is_last = attempt_idx == len(versions) - 1
        if attempt_idx > 0:
            logging.warning(
                f"Retrying {app_name}/{source}/{arch} with older version {ver} due to patch failure..."
            )
            input_apk.unlink(missing_ok=True)
            input_apk = build.redownload(ver)
            version = ver

        input_apk = _normalize_input_apk(input_apk)
        if build.abi_mismatch(input_apk, version):
            continue

        # Integrity only, not signature: merged bundles are unsigned until
        # after patching; merging/stripping can corrupt the file.
        logging.info("Checking APK integrity...")
        if not utils.check_apk_integrity(input_apk):
            logging.error(f"APK for {app_name} v{version} is corrupt and could not be repaired; trying next version")
            continue

        output_apk = Path(f"{app_name}-{arch}-patch-v{version}.apk")
        try:
            cli_output = build.run_patcher(input_apk, output_apk, version, selection)
        except subprocess.CalledProcessError as e:
            # Remove temp input apk; we'll re-download if retrying.
            input_apk.unlink(missing_ok=True)
            output_apk.unlink(missing_ok=True)
            output = getattr(e, "output", None)
            if not _should_retry_with_older_version(output):
                # A tooling crash, disk/Java problem, etc.: another app
                # version or patch release would not help, so fail loudly.
                build.journal("other", version, output,
                              error=f"patch tool exited with code {e.returncode}")
                raise
            remembered = build.remember_failed_pair(
                version, "patch failed: " + _failure_summary(output))
            build.journal("patch", version, output, remembered=remembered)
            if not is_last:
                continue
            # Every candidate failed for a version-compatibility-shaped
            # reason; run_build() may still retry an older patch release.
            raise _PatchReleaseExhausted(
                f"All {len(versions)} candidate versions of {app_name} "
                f"failed to patch against this release"
            ) from e

        rejection = _unpatched_build_reason(cli_output, version)
        if rejection:
            logging.error(f"❌ {rejection}")
            remembered = build.remember_failed_pair(version, rejection)
            build.journal("patch", version, error=rejection, remembered=remembered)
            input_apk.unlink(missing_ok=True)
            output_apk.unlink(missing_ok=True)
            if not is_last:
                continue
            raise _PatchReleaseExhausted(rejection)

        input_apk.unlink(missing_ok=True)
        _record_applied_patches(cli_output)

        # Optional second pass: extra patch bundles requested for this build
        # (EXTRA_PATCH_SOURCES, set by the manual workflow updater switch).
        applied_extras = extra_patches.apply_extra_patches(
            output_apk, app_name, source, arch, build.channel,
        )
        _record_extra_patches(applied_extras or [])

        signed_apk = build.finish_apk(output_apk, version)
        print(f"✅ APK built: {signed_apk.name}")
        build_report.note_used(version, build.bundle_version, build.current_tool)
        return str(signed_apk)

    # Every candidate was skipped (integrity or ABI mismatch): let run_build()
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

    built_apks = _build_and_maybe_skip(app_name, source, _arches_for(app_name, source))
    print(f"\n🎯 Built {len(built_apks)} APK(s) for {app_name}:")
    for apk in built_apks:
        print(f"  📱 {Path(apk).name}")
    if not built_apks:
        logging.error(f"❌ No APKs built for {app_name}; failing the job.")
        exit(1)


def _arches_for(app_name: str, source: str) -> list[str]:
    """Architectures to build: $ARCH, else the app's arch-config.json entry,
    else universal (which still falls back to per-ABI builds)."""
    config_path = Path("arch-config.json")
    if not config_path.exists():
        logging.warning("arch-config.json not found, building universal only")
        return ["universal"]
    requested = (getenv("ARCH") or "").strip()
    if requested:
        return [requested]
    for config in json.loads(config_path.read_text(encoding="utf-8")):
        if config["app_name"] == app_name and config["source"] == source:
            return config["arches"]
    return ["universal"]


if __name__ == "__main__":
    main()
