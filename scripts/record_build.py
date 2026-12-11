#!/usr/bin/env python3
"""Record per-build APK filenames into manifest entries (one entry per built APK).

Used inside the build-apps matrix job: after a successful build, run this with
APP_NAME, SOURCE, ARCH, APK_PATH set so we can write a tiny per-build JSON that
the release job will merge into the final manifest.json.

Output file: ./build_records/<app>__<source>__<arch>.json
Content:    {"key": "app|source|arch", "apk": "<filename>",
             "resolved_version": "<version>", "app_name","source","arch"}
"""
import os
import re
import sys
import json
import subprocess
import shutil
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

REC_DIR = Path("build_records")

# Known architecture tokens that may appear in the APK filename
KNOWN_ARCHES = ("arm64-v8a", "armeabi-v7a", "x86_64", "x86", "universal")


def detect_arch_from_filename(apk_name: str, default: str = "universal") -> str:
    """APK files are named like {app}-{arch}-{name}-v{version}.apk.
    Try to detect the arch token from the filename."""
    if not apk_name:
        return default
    base = apk_name.lower()

    # Check for specific arch tokens in the filename
    # Order matters: check more specific ones first
    if "arm64-v8a" in base:
        return "arm64-v8a"
    if "armeabi-v7a" in base:
        return "armeabi-v7a"
    if "x86_64" in base:
        return "x86_64"
    if "x86" in base:
        return "x86"
    if "universal" in base:
        return "universal"

    return default


def _slug(app: str, source: str) -> str:
    """Public name of the pair (src/channel.py slug_for), the app name without it."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from src.channel import slug_for
        return slug_for(app, source)
    except Exception:
        return (app or "").lower()


def extract_version_from_filename(apk_name: str, app_name: str = "", source: str = "") -> str:
    """Extract the app version from the APK filename.

    APKs are named ``{app}-{arch}-{name}-v{version}.apk``, e.g.
    ``instagram-arm64-v8a-piko-v430.0.0.53.80.apk`` -> ``430.0.0.53.80``.

    The version marker is the rightmost ``-v`` immediately followed by a dotted
    version (``-v<digit>.<digit>...``). We require the dotted shape because
    architecture tokens also contain ``-v<digit>``: ``arm64-v8a`` and
    ``armeabi-v7a``. A naive ``-v\\d`` match grabs ``8a-...`` / ``7a-...`` from
    those arch tokens instead of the real version. Real app versions in this
    project always contain a dot (e.g. ``430.0.0.53.80``), and build/release
    suffixes like ``(1575420)``, ``build 002`` or ``-release`` are still captured
    by the trailing character class after the required ``\\d+.\\d`` prefix.

    This mirrors the identity-prefix logic in cleanup_old_apks.py (which uses the
    same rightmost ``-v`` marker to split identity from version) so the two
    scripts always agree on where the version begins.

    Returns '' if no version marker is found.
    """
    if not apk_name:
        return ""
    stem = apk_name[:-4] if apk_name.lower().endswith(".apk") else apk_name
    if app_name and source:
        # Older names: {app}-v{app_version}-{source}-v{patch_version}.apk
        unified = re.match(
            rf"^{re.escape(app_name)}-v(.+?)-{re.escape(source)}-v",
            stem,
            flags=re.IGNORECASE,
        )
        if unified:
            return unified.group(1).strip()
        # Current names: {slug}-v{app_version}-v{patch_version}[-dev].apk
        current = re.match(rf"^{re.escape(_slug(app_name, source))}-v(\d.*?)-v\d", stem, flags=re.IGNORECASE)
        if current:
            return current.group(1).strip()
    # Current unified names put the app version first:
    # {app}-v{app_version}-{source}-v{patch_version}.apk
    # Legacy RVX names put the app version last, so preserve their old parsing.
    # The dotted-shape requirement excludes ABI fragments such as arm64-v8a.
    matches = list(re.finditer(r"-v(\d+\.\d[\w.+\-() ]*)", stem))
    if not matches:
        return ""
    if "-rvx-patches-" in stem.lower():
        return matches[-1].group(1).strip()
    return matches[0].group(1).strip()


def is_app_build_output(apk_name: str, app: str, source: str = "") -> bool:
    """True when ``apk_name`` is a build output of ``app``.

    The build writes ``{app}-{arch}-{name}-v{version}.apk`` (for example
    ``instagram-arm64-v8a-piko-v430.0.0.53.80.apk``). Downloads that arrive with
    a patch source, such as ``hush-unpacker-0.25.0.apk`` or a mirror's
    ``google-news-5-172-0-1024046478.apk``, share the working directory but are
    not build outputs; recording them would publish a tool APK as the app's
    build and overwrite its manifest entry.
    """
    if not apk_name or not app:
        return False
    prefixes = {f"{app.lower()}-", f"{_slug(app, source)}-"}
    return (
        any(apk_name.lower().startswith(p) for p in prefixes)
        and extract_version_from_filename(apk_name) != ""
    )



def find_aapt() -> str | None:
    """Find Android's aapt executable from PATH or an installed SDK."""
    on_path = shutil.which("aapt")
    if on_path:
        return on_path

    sdk_roots = [
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        "/usr/local/lib/android/sdk",  # GitHub-hosted Ubuntu runner
    ]
    for root in sdk_roots:
        if not root:
            continue
        build_tools = Path(root) / "build-tools"
        if not build_tools.is_dir():
            continue
        for version_dir in sorted(build_tools.iterdir(), reverse=True):
            candidate = version_dir / "aapt"
            if candidate.is_file():
                return str(candidate)
    return None


def parse_version_code(badging_output: str) -> int:
    """Parse the versionCode from the package line emitted by aapt."""
    match = re.search(r"(?m)^package:.*?\bversionCode='(\d+)'", badging_output or "")
    if not match:
        raise RuntimeError("No versionCode found in aapt badging output")
    return int(match.group(1))


def extract_version_code(apk_path: str | Path) -> int:
    """Read the actual versionCode from the final APK's compiled manifest."""
    apk = Path(apk_path)
    if not apk.is_file():
        raise RuntimeError(f"APK does not exist: {apk}")
    aapt = find_aapt()
    if not aapt:
        raise RuntimeError("Android aapt was not found; cannot determine APK versionCode.")
    result = subprocess.run(
        [aapt, "dump", "badging", str(apk)],
        capture_output=True, text=True, errors="replace", timeout=60, check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "no diagnostic output").strip()
        raise RuntimeError(f"aapt could not inspect {apk.name}: {detail}")
    return parse_version_code(result.stdout)


def extract_package_id(apk_path: str | Path) -> str:
    """Read the actual applicationId from the final APK's compiled manifest.

    This deliberately does not infer package IDs from app names or patch
    configuration. A missing parser or an unreadable manifest is a hard error:
    publishing an incorrect Obtainium ID is worse than stopping the sync.
    """
    apk = Path(apk_path)
    if not apk.is_file():
        raise RuntimeError(f"APK does not exist: {apk}")

    aapt = find_aapt()
    if not aapt:
        raise RuntimeError(
            "Android aapt was not found. Install Android SDK build-tools; "
            "cannot safely determine the APK Package ID."
        )

    result = subprocess.run(
        [aapt, "dump", "badging", str(apk)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=60,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "no diagnostic output").strip()
        raise RuntimeError(f"aapt could not inspect {apk.name}: {detail}")

    match = re.search(r"(?m)^package:\s+name='([^']+)'", result.stdout)
    if not match:
        raise RuntimeError(f"No package name found in AndroidManifest.xml: {apk.name}")

    package_id = match.group(1).strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+", package_id):
        raise RuntimeError(f"Invalid Android Package ID {package_id!r} in {apk.name}")
    return package_id


def main() -> int:
    app = os.environ.get("APP_NAME", "").strip()
    src = os.environ.get("SOURCE", "").strip()
    apk_path = os.environ.get("APK_PATH", "").strip()
    arch_env = os.environ.get("ARCH", "").strip()

    if not app or not src:
        print("APP_NAME / SOURCE missing; skipping manifest record")
        return 0

    apk_name = Path(apk_path).name if apk_path else ""

    if apk_name and not is_app_build_output(apk_name, app, src):
        print(f"Skipping {apk_name!r}: not an output of the {app} build")
        return 0

    # Prefer explicit ARCH env, otherwise detect from filename, fallback universal
    arch = arch_env or detect_arch_from_filename(apk_name) or "universal"

    # Read the real Package ID from the final signed APK. This is the source
    # of truth used later by Obtainium; never infer it from app_name.
    package_id = extract_package_id(apk_path) if apk_path else ""
    version_code = extract_version_code(apk_path) if apk_path else None

    # Extract the resolved app version from the filename so the manifest can
    # compare it on the next run and detect when a newer version is available
    # (or when patches add support for a new version). Without this, the manifest
    # only ever stored the (often empty) config 'version' field, so apps pinned
    # to "latest" never triggered a rebuild when a new APK version shipped.
    # Unified output names are {app}-v{app_version}-{source}-v{patch_version}.apk.
    # Extract only the app version; the source and patch version must not leak
    # into the installed-version comparison stored in the shared manifest.
    resolved_version = extract_version_from_filename(apk_name, app, src)

    REC_DIR.mkdir(parents=True, exist_ok=True)
    # build_meta.json is written by src/__main__.py right after the download:
    # it records whether the version came from the store's "latest" (patches are
    # version-agnostic) or from patch-declared compatibility. The planner needs
    # that distinction to rebuild on app updates without looping on pinned apps.
    version_agnostic = False
    version_mode = ""
    pending_app_version = ""
    extra_patches: list[str] = []
    applied_patches = None
    meta = {}
    try:
        meta = json.loads((Path("build_meta.json")).read_text(encoding="utf-8"))
        version_mode = str(meta.get("version_mode") or "")
        version_agnostic = bool(meta.get("version_agnostic"))
        pending_app_version = str(meta.get("pending_app_version") or "")
        extra_patches = [str(x) for x in (meta.get("extra_patches") or []) if str(x).strip()]
        if isinstance(meta.get("applied_patches"), list):
            applied_patches = [str(x) for x in meta["applied_patches"] if str(x).strip()]
    except Exception:
        pass
    kyiv_now = datetime.now(ZoneInfo("Europe/Kyiv")).strftime("%Y-%m-%d %H:%M:%S")
    dates = meta.get("dates") if isinstance(meta.get("dates"), dict) else {}
    build_dates = dates.get("build") if isinstance(dates.get("build"), dict) else {}
    build_dates["completed_at"] = kyiv_now
    dates["build"] = build_dates

    record = {
        "key": f"{app}|{src}|{arch}",
        "apk": apk_name,
        "package_id": package_id,
        "built_version_code": version_code,
        "built_at": kyiv_now,
        "timezone": "Europe/Kyiv",
        "dates": dates,
        "resolved_version": resolved_version,
        "app_name": app,
        "source": src,
        "arch": arch,
        "version_mode": version_mode,
        "version_agnostic": version_agnostic,
        "pending_app_version": pending_app_version,
        # Extra patch bundles applied on top (e.g. the in-app updater), so a
        # later automatic rebuild of this app applies the same ones.
        "extra_patches": extra_patches,
    }
    if isinstance(meta, dict) and meta.get("tool"):
        record["tool"] = str(meta["tool"])
    details = meta.get("extra_patch_details") if isinstance(meta, dict) else None
    if isinstance(details, list) and details:
        record["extra_patch_details"] = [d for d in details if isinstance(d, dict)]
    if applied_patches is not None:
        # What the patch CLI applied (src/applied_patches.py): the site shows
        # a patch that is on but missing here as skipped.
        record["applied_patches"] = applied_patches

    safe = f"{app}__{src}__{arch}".replace("/", "_")
    fp = REC_DIR / f"{safe}.json"
    with fp.open("w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)
    print(f"Recorded build: {fp} -> {record}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
