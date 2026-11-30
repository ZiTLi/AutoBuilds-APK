#!/usr/bin/env python3
"""Verify the real Package ID of every freshly built APK before publishing.

Build records are created after compilation by record_build.py. This gate
independently inspects each final APK again, checks the recorded ID, and
requires all architectures of the same app/source pair to have one ID.
It deliberately does not enforce a hard-coded/previous Package ID: the
compiled APK is the source of truth for the next Obtainium manifest.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path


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
        raise RuntimeError(f"aapt failed for {apk.name}: {(result.stderr or result.stdout).strip()}")
    match = re.search(r"(?m)^package:\s+name='([^']+)'", result.stdout)
    if not match:
        raise RuntimeError(f"Package ID missing in APK manifest: {apk.name}")
    package_id = match.group(1).strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+", package_id):
        raise RuntimeError(f"Invalid Package ID {package_id!r} in {apk.name}")
    return package_id


def validate(records_dir: Path, apks_dir: Path, aapt: str) -> dict[tuple[str, str], str]:
    records = sorted(records_dir.glob("*.json"))
    if not records:
        raise RuntimeError("No build records found; refusing to publish.")
    pair_ids: dict[tuple[str, str], set[str]] = {}
    checked = 0
    for record_path in records:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        apk_name = str(record.get("apk") or "").strip()
        app = str(record.get("app_name") or "").strip()
        source = str(record.get("source") or "").strip()
        recorded_id = str(record.get("package_id") or "").strip()
        if not apk_name or not app or not source or not recorded_id:
            raise RuntimeError(f"Incomplete build record: {record_path}")
        apk = apks_dir / apk_name
        if not apk.is_file():
            raise RuntimeError(f"Built APK referenced by {record_path} is missing: {apk}")
        actual_id = read_apk_package_id(apk, aapt)
        if actual_id != recorded_id:
            raise RuntimeError(
                f"Package ID mismatch for {apk.name}: build record says "
                f"{recorded_id}, actual APK contains {actual_id}"
            )
        pair_ids.setdefault((app, source), set()).add(actual_id)
        checked += 1

    result = {}
    for pair, ids in sorted(pair_ids.items()):
        if len(ids) != 1:
            raise RuntimeError(
                f"Different Package IDs across architectures for {pair[0]}/{pair[1]}: {sorted(ids)}"
            )
        result[pair] = next(iter(ids))
        print(f"Verified {pair[0]}/{pair[1]}: {result[pair]} ({sum(1 for r in records if json.loads(r.read_text(encoding='utf-8')).get('app_name') == pair[0] and json.loads(r.read_text(encoding='utf-8')).get('source') == pair[1])} APK record(s))")
    print(f"Verified actual Package IDs in {checked} freshly built APK(s).")
    return result


def main() -> int:
    records_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("build_records")
    apks_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("release-apks")
    validate(records_dir, apks_dir, find_aapt())
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: pre-publication Package ID validation failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
