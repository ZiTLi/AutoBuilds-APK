#!/usr/bin/env python3
"""Validate final, patched APK Package IDs against an independent allow-list.

The expected IDs are the IDs Obtainium must install after patching. The
original/unpatched APK Package IDs are intentionally irrelevant here.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path


PACKAGE_ID_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+")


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
    match = re.search(r"(?m)^package:\s+name='([^']+)'", result.stdout)
    if not match:
        raise RuntimeError(f"Package ID missing in APK manifest: {apk.name}")
    package_id = match.group(1).strip()
    if not PACKAGE_ID_RE.fullmatch(package_id):
        raise RuntimeError(f"Invalid Package ID {package_id!r} in {apk.name}")
    return package_id


def load_expected_ids(expected_path: Path, config_path: Path) -> dict[tuple[str, str], str]:
    expected_data = json.loads(expected_path.read_text(encoding="utf-8"))
    configured_data = json.loads(config_path.read_text(encoding="utf-8"))
    expected_entries = expected_data.get("expected_package_ids")
    if not isinstance(expected_entries, list):
        raise RuntimeError(
            f"{expected_path} must contain an 'expected_package_ids' array"
        )

    expected: dict[tuple[str, str], str] = {}
    for item in expected_entries:
        if not isinstance(item, dict):
            raise RuntimeError(f"Invalid expected Package ID entry: {item!r}")
        app = str(item.get("app_name") or "").strip().lower()
        source = str(item.get("source") or "").strip().lower()
        package_id = str(item.get("package_id") or "").strip()
        if not app or not source or not PACKAGE_ID_RE.fullmatch(package_id):
            raise RuntimeError(f"Incomplete/invalid expected Package ID entry: {item!r}")
        key = (app, source)
        if key in expected:
            raise RuntimeError(f"Duplicate expected Package ID entry for {app}/{source}")
        expected[key] = package_id

    configured = set()
    for item in configured_data.get("patch_list", []):
        app = str(item.get("app_name") or "").strip().lower()
        source = str(item.get("source") or "").strip().lower()
        if not app or not source:
            raise RuntimeError(f"Invalid patch-config entry: {item!r}")
        configured.add((app, source))

    missing = sorted(configured - set(expected))
    if missing:
        pairs = ", ".join(f"{app}/{source}" for app, source in missing)
        raise RuntimeError(
            f"Expected post-patch Package ID is not configured for: {pairs}. "
            f"Update {expected_path} before building/publishing."
        )
    extra = sorted(set(expected) - configured)
    if extra:
        pairs = ", ".join(f"{app}/{source}" for app, source in extra)
        raise RuntimeError(
            f"{expected_path} contains entries not present in patch-config.json: {pairs}"
        )
    return expected


def validate(
    records_dir: Path,
    apks_dir: Path,
    aapt: str,
    expected_path: Path = Path("expected-package-ids.json"),
    config_path: Path = Path("patch-config.json"),
) -> dict[tuple[str, str], str]:
    expected_ids = load_expected_ids(expected_path, config_path)
    records = sorted(records_dir.glob("*.json"))
    if not records:
        raise RuntimeError("No build records found; refusing to publish.")

    pair_ids: dict[tuple[str, str], set[str]] = {}
    checked = 0
    for record_path in records:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        apk_name = str(record.get("apk") or "").strip()
        app = str(record.get("app_name") or "").strip().lower()
        source = str(record.get("source") or "").strip().lower()
        recorded_id = str(record.get("package_id") or "").strip()
        if not apk_name or not app or not source or not recorded_id:
            raise RuntimeError(f"Incomplete build record: {record_path}")

        pair = (app, source)
        if pair not in expected_ids:
            raise RuntimeError(
                f"Build record {record_path} refers to unconfigured app/source {app}/{source}"
            )
        apk = apks_dir / apk_name
        if not apk.is_file():
            raise RuntimeError(f"Built APK referenced by {record_path} is missing: {apk}")

        actual_id = read_apk_package_id(apk, aapt)
        if actual_id != recorded_id:
            raise RuntimeError(
                f"APK/build-record mismatch for {apk.name}: record says "
                f"{recorded_id}, actual APK contains {actual_id}"
            )

        expected_id = expected_ids[pair]
        if actual_id != expected_id:
            raise RuntimeError(
                f"Unexpected post-patch Package ID for {app}/{source} in {apk.name}: "
                f"expected {expected_id}, actual {actual_id}. "
                "The original APK ID is not checked; update expected-package-ids.json "
                "only when the intended post-patch ID has deliberately changed."
            )

        pair_ids.setdefault(pair, set()).add(actual_id)
        checked += 1

    for pair, ids in sorted(pair_ids.items()):
        if len(ids) != 1:
            raise RuntimeError(
                f"Different Package IDs across architectures for "
                f"{pair[0]}/{pair[1]}: {sorted(ids)}"
            )
        pair_record_count = 0
        for record_path in records:
            item = json.loads(record_path.read_text(encoding="utf-8"))
            item_pair = (
                str(item.get("app_name") or "").strip().lower(),
                str(item.get("source") or "").strip().lower(),
            )
            if item_pair == pair:
                pair_record_count += 1
        print(
            f"Verified {pair[0]}/{pair[1]}: {next(iter(ids))} "
            f"({pair_record_count} APK record(s))"
        )
    print(f"Verified expected post-patch Package IDs in {checked} freshly built APK(s).")
    return {pair: next(iter(ids)) for pair, ids in pair_ids.items()}


def main() -> int:
    records_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("build_records")
    apks_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("release-apks")
    expected_path = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("expected-package-ids.json")
    config_path = Path(sys.argv[4]) if len(sys.argv) > 4 else Path("patch-config.json")
    validate(records_dir, apks_dir, find_aapt(), expected_path, config_path)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: pre-publication Package ID validation failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
