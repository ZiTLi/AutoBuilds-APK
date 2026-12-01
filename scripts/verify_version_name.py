#!/usr/bin/env python3
"""Temporary post-signing verifier for the universal versionName change."""
import argparse
import json
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.version_name import _entry_hashes, read_metadata


def check(label, condition, detail=""):
    print(f"[{'PASS' if condition else 'FAIL'}] {label}" + (f": {detail}" if detail else ""), flush=True)
    if not condition:
        raise RuntimeError(label)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", required=True)
    parser.add_argument("--apk", required=True)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--apksigner", required=True)
    parser.add_argument("--zipalign", required=True)
    args = parser.parse_args()

    before = json.loads(Path(args.before).read_text(encoding="utf-8"))
    apk = Path(args.apk)
    current = read_metadata(apk)
    original = before["metadata"]

    check("Package ID unchanged", current["package_id"] == original["package_id"],
          f"{original['package_id']} -> {current['package_id']}")
    check("versionCode unchanged", current["version_code"] == original["version_code"],
          f"{original['version_code']} -> {current['version_code']}")
    check("versionName exact", current["version_name"] == args.expected,
          f"{current['version_name']!r} (expected {args.expected!r})")
    check("Application label unchanged", current["app_label"] == original["app_label"],
          f"{original['app_label']!r} -> {current['app_label']!r}")

    entries = _entry_hashes(apk)
    baseline_entries = before["entries"]
    if entries != baseline_entries:
        added = sorted(set(entries) - set(baseline_entries))
        removed = sorted(set(baseline_entries) - set(entries))
        changed = sorted(
            name for name in set(entries) & set(baseline_entries)
            if entries[name] != baseline_entries[name]
        )
        print(f"[DIAGNOSTIC] Added entries ({len(added)}): {added[:20]}", flush=True)
        print(f"[DIAGNOSTIC] Removed entries ({len(removed)}): {removed[:20]}", flush=True)
        print(f"[DIAGNOSTIC] Changed entries ({len(changed)}): {changed[:20]}", flush=True)
    check("All non-manifest APK entries unchanged", entries == baseline_entries,
          f"{len(entries)} final payloads; {len(baseline_entries)} baseline payloads")

    with zipfile.ZipFile(apk, "r") as archive:
        bad = archive.testzip()
    check("ZIP/APK integrity", bad is None, bad or "all entries readable")

    aligned = subprocess.run(
        [args.zipalign, "-c", "-P", "16", "4", str(apk)],
        capture_output=True, text=True, errors="replace", check=False,
    )
    check("ZIP alignment", aligned.returncode == 0, (aligned.stdout + aligned.stderr).strip())

    signed = subprocess.run(
        [args.apksigner, "verify", "--verbose", "--print-certs", str(apk)],
        capture_output=True, text=True, errors="replace", check=False,
    )
    check("APK signature", signed.returncode == 0, (signed.stdout + signed.stderr).strip())
    print("[PASS] All temporary versionName validation checks passed", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[FAIL] VersionName validation aborted: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
