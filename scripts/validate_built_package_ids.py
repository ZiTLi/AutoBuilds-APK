#!/usr/bin/env python3
"""Re-read Package IDs from every freshly built APK before publishing.

The APK itself is authoritative. record_build.py captures its Package ID at
build time; this gate independently re-reads the collected APK after artifact
download and refuses publication if the APK changed, the record is missing,
or architectures disagree. No manually maintained Package ID allow-list.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

PACKAGE_ID_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\\.[A-Za-z_][A-Za-z0-9_]*)+")


def find_aapt() -> str:
    candidate = shutil.which("aapt")
    if candidate:
        return candidate
    for root in (Path("/usr/local/lib/android/sdk"), Path.home() / "Android/Sdk"):
        build_tools = root / "build-tools"
        if build_tools.is_dir():
            for version in sorted(build_tools.iterdir(), reverse=True):
                candidate = version / "aapt"
                if candidate.is_file():
                    return str(candidate)
    raise RuntimeError("Android aapt not found; cannot verify APK Package IDs.")


def read_apk_package_id(apk: Path, aapt: str) -> str:
    result = subprocess.run(
        [aapt, "dump", "badging", str(apk)],
        capture_output=True, text=True, errors="replace", timeout=60,
    )
    if result.returncode:
        raise RuntimeError(
            f"aapt failed for {apk.name}: {(result.stderr or result.stdout).strip()}"
        )
    match = re.search(r"(?m)^package:\\s+name='([^']+)'", result.stdout)
    if not match:
        raise RuntimeError(f"Package ID missing in APK manifest: {apk.name}")
    package_id = match.group(1).strip()
    if not PACKAGE_ID_RE.fullmatch(package_id):
        raise RuntimeError(f"Invalid Package ID {package_id!r} in {apk.name}")
    return package_id


def load_configured_pairs(config_path: Path) -> set[tuple[str, str]]:
    data = json.loads(config_path.read_text(encoding="utf-8"))
    pairs = set()
    for item in data.get("patch_list", []):
        app = str(item.get("app_name") or "").strip().lower()
        source = str(item.get("source") or "").strip().lower()
        if not app or not source:
            raise RuntimeError(f"Invalid patch-config entry: {item!r}")
        pairs.add((app, source))
    return pairs


def validate(
    records_dir: Path,
    apks_dir: Path,
    aapt: str,
    config_path: Path = Path("patch-config.json"),
) -> dict[tuple[str, str], str]:
    configured = load_configured_pairs(config_path)
    records = sorted(records_dir.glob("*.json"))
    if not records:
        raise RuntimeError("No build records found; refusing to publish.")

    apk_files = {p.name for p in apks_dir.glob("*.apk") if p.is_file()}
    if not apk_files:
        raise RuntimeError("No APK files found in release directory; refusing to publish.")

    recorded_apks: set[str] = set()
    pair_ids: dict[tuple[str, str], set[str]] = {}
    checked = 0

    for record_path in records:
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(f"Invalid build record {record_path}: {exc}") from exc

        apk_name = str(record.get("apk") or "").strip()
        app = str(record.get("app_name") or "").strip().lower()
        source = str(record.get("source") or "").strip().lower()
        recorded_id = str(record.get("package_id") or "").strip()
        if not apk_name or not app or not source or not recorded_id:
            raise RuntimeError(f"Incomplete build record: {record_path}")
        if not PACKAGE_ID_RE.fullmatch(recorded_id):
            raise RuntimeError(f"Invalid recorded Package ID {recorded_id!r} in {record_path}")

        pair = (app, source)
        if pair not in configured:
            raise RuntimeError(
                f"Build record {record_path} refers to unconfigured app/source {app}/{source}"
            )
        if apk_name in recorded_apks:
            raise RuntimeError(f"Duplicate build records reference the same APK: {apk_name}")
        recorded_apks.add(apk_name)

        apk = apks_dir / apk_name
        if not apk.is_file():
            raise RuntimeError(f"Built APK referenced by {record_path} is missing: {apk}")

        # Re-read the final collected APK, not the original downloaded APK.
        actual_id = read_apk_package_id(apk, aapt)
        if actual_id != recorded_id:
            raise RuntimeError(
                f"Package ID changed after build for {app}/{source} in {apk.name}: "
                f"build record says {recorded_id}, final APK contains {actual_id}. "
                "Refusing to publish."
            )

        pair_ids.setdefault(pair, set()).add(actual_id)
        checked += 1

    unrecorded = sorted(apk_files - recorded_apks)
    missing_files = sorted(recorded_apks - apk_files)
    if unrecorded:
        raise RuntimeError(f"APK(s) have no build record: {', '.join(unrecorded)}")
    if missing_files:
        raise RuntimeError(f"Build record(s) reference missing APK(s): {', '.join(missing_files)}")

    for pair, ids in sorted(pair_ids.items()):
        if len(ids) != 1:
            raise RuntimeError(
                f"Different Package IDs across architectures for "
                f"{pair[0]}/{pair[1]}: {sorted(ids)}"
            )
        print(
            f"Verified {pair[0]}/{pair[1]}: {next(iter(ids))} "
            f"(actual final APK manifest)"
        )

    print(
        f"Verified Package IDs in {checked} freshly built APK(s). "
        "IDs were detected automatically; no manual allow-list is used."
    )
    return {pair: next(iter(ids)) for pair, ids in pair_ids.items()}


def main() -> int:
    records_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("build_records")
    apks_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("release-apks")
    config_path = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("patch-config.json")
    validate(records_dir, apks_dir, find_aapt(), config_path)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: pre-publication Package ID validation failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
