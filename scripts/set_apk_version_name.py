#!/usr/bin/env python3
"""Update only AndroidManifest.xml versionName in an unsigned patched APK.

The original versionCode and package name are checked before and after the
rebuild. Resources and DEX files are kept in raw form by Apktool's
--only-manifest / --no-src modes.
"""
import argparse
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

ANDROID_NS = "http://schemas.android.com/apk/res/android"
ET.register_namespace("android", ANDROID_NS)


def find_aapt() -> str:
    candidate = shutil.which("aapt")
    if candidate:
        return candidate
    roots = [
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        "/usr/local/lib/android/sdk",
    ]
    for root in roots:
        if not root:
            continue
        tools = Path(root) / "build-tools"
        if tools.is_dir():
            for version in sorted(tools.iterdir(), reverse=True):
                candidate = version / "aapt"
                if candidate.is_file():
                    return str(candidate)
    raise RuntimeError("Android aapt was not found; cannot verify APK metadata")


def read_apk_metadata(aapt: str, apk: Path) -> tuple[str, str, str]:
    result = subprocess.run(
        [aapt, "dump", "badging", str(apk)],
        capture_output=True, text=True, errors="replace", timeout=60,
    )
    if result.returncode:
        raise RuntimeError(
            f"aapt failed to inspect {apk.name}: {(result.stderr or result.stdout).strip()}"
        )
    match = re.search(
        r"(?m)^package:\s+name='([^']+)'\s+versionCode='([^']+)'\s+versionName='([^']*)'",
        result.stdout,
    )
    if not match:
        raise RuntimeError(f"Could not read package/versionCode/versionName from {apk.name}")
    return match.group(1), match.group(2), match.group(3)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", required=True, type=Path)
    parser.add_argument("--version-name", required=True)
    args = parser.parse_args()

    apk = args.apk.resolve()
    version_name = args.version_name.strip()
    apktool_jar = os.environ.get("APKTOOL_JAR", "").strip()
    if not apk.is_file():
        raise RuntimeError(f"APK does not exist: {apk}")
    if not version_name:
        raise RuntimeError("Requested versionName is empty")
    if not apktool_jar or not Path(apktool_jar).is_file():
        raise RuntimeError("APKTOOL_JAR is missing; Apktool was not installed")

    aapt = find_aapt()
    package_before, code_before, _ = read_apk_metadata(aapt, apk)

    with tempfile.TemporaryDirectory(prefix="apk-version-name-") as temp:
        root = Path(temp)
        decoded = root / "decoded"
        rebuilt = root / "rebuilt.apk"

        subprocess.run(
            ["java", "-jar", apktool_jar, "d", "-f", "-s", "--only-manifest",
             "-o", str(decoded), str(apk)],
            check=True, timeout=600,
        )

        manifest = decoded / "AndroidManifest.xml"
        if not manifest.is_file():
            raise RuntimeError("Apktool did not decode AndroidManifest.xml")

        tree = ET.parse(manifest)
        app = tree.getroot()
        version_code = app.get(f"{{{ANDROID_NS}}}versionCode")
        if version_code is None:
            raise RuntimeError("AndroidManifest.xml has no android:versionCode")

        app.set(f"{{{ANDROID_NS}}}versionName", version_name)
        tree.write(manifest, encoding="utf-8", xml_declaration=True)

        subprocess.run(
            ["java", "-jar", apktool_jar, "b", str(decoded), "-o", str(rebuilt)],
            check=True, timeout=900,
        )
        if not rebuilt.is_file() or not zipfile.is_zipfile(rebuilt):
            raise RuntimeError("Apktool did not produce a valid rebuilt APK")

        package_after, code_after, name_after = read_apk_metadata(aapt, rebuilt)
        if package_after != package_before:
            raise RuntimeError(
                f"Package ID changed during manifest rebuild: {package_before} -> {package_after}"
            )
        if code_after != code_before:
            raise RuntimeError(
                f"versionCode changed during manifest rebuild: {code_before} -> {code_after}"
            )
        if name_after != version_name:
            raise RuntimeError(
                f"versionName verification failed: expected {version_name!r}, got {name_after!r}"
            )

        shutil.copy2(rebuilt, apk)

    print(
        f"Verified APK metadata: package={package_before}, "
        f"versionCode={code_before} (unchanged), versionName={version_name!r}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
