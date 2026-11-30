#!/usr/bin/env python3
"""Merge build records and re-read Package IDs from the final patched APKs."""
import json
import sys
from pathlib import Path

from record_build import extract_package_id


def main() -> int:
    new_manifest_path = Path("new_manifest.json")
    if not new_manifest_path.exists():
        print("No new_manifest.json found; nothing to merge")
        return 0

    with new_manifest_path.open("r", encoding="utf-8") as f:
        manifest = json.load(f)

    manifest["timezone"] = "Europe/Kyiv"
    entries = manifest.setdefault("entries", {})

    rec_dir = Path("build_records")
    apk_dir = Path("release-apks")
    rebuilt_pairs = set()
    recorded_keys = set()
    if rec_dir.exists():
        for rec_file in sorted(rec_dir.rglob("*.json")):
            try:
                with rec_file.open("r", encoding="utf-8") as f:
                    rec = json.load(f)
            except Exception as e:
                print(f"  skip bad record {rec_file}: {e}")
                continue
            key = rec.get("key")
            apk = rec.get("apk", "")
            if not key:
                continue

            # Re-inspect the exact APK copied into release-apks after patching,
            # signing and artifact download. This is the single source of truth
            # for the Package ID written into the release manifest.
            if apk:
                final_apk = apk_dir / Path(apk).name
                if not final_apk.is_file():
                    raise RuntimeError(
                        f"Build record {rec_file} references {apk!r}, "
                        f"but final APK is missing: {final_apk}"
                    )
                actual_package_id = extract_package_id(final_apk)
                recorded_package_id = str(rec.get("package_id") or "").strip()
                if recorded_package_id and recorded_package_id != actual_package_id:
                    print(
                        f"  Package ID changed between build record and final artifact "
                        f"for {final_apk.name}: {recorded_package_id} -> {actual_package_id}"
                    )
                rec["package_id"] = actual_package_id
                print(f"  Re-read final APK Package ID: {final_apk.name} -> {actual_package_id}")

            recorded_keys.add(key)
            rebuilt_pairs.add((
                str(rec.get("app_name", "")).strip().lower(),
                str(rec.get("source", "")).strip().lower(),
            ))
            entry = entries.get(key)
            if not entry:
                entry = {
                    "app_name": rec.get("app_name", ""),
                    "source": rec.get("source", ""),
                    "arch": rec.get("arch", "universal"),
                    "config_version": "",
                    "source_sig": "",
                    "apk": "",
                    "built_version": "",
                }
                entries[key] = entry
            if apk:
                entry["apk"] = Path(apk).name
            package_id = (rec.get("package_id") or "").strip()
            if not package_id:
                raise RuntimeError(f"Final APK Package ID is empty for {apk!r}")
            entry["package_id"] = package_id
            built_at = (rec.get("built_at") or "").strip()
            if built_at:
                entry["built_at"] = built_at
            dates = rec.get("dates")
            if isinstance(dates, dict):
                entry["dates"] = dates
            resolved_version = (rec.get("resolved_version") or "").strip()
            if resolved_version:
                entry["built_version"] = resolved_version
            if "version_agnostic" in rec:
                entry["version_agnostic"] = bool(rec.get("version_agnostic"))
            if rec.get("version_mode"):
                entry["version_mode"] = rec["version_mode"]
            pending_sig = entry.get("pending_source_sig", "")
            if pending_sig:
                entry["source_sig"] = pending_sig
                del entry["pending_source_sig"]
            print(f"  merged {key} -> apk={apk!r} package_id={package_id!r}")

    for key, entry in list(entries.items()):
        pair = (
            str(entry.get("app_name", "")).strip().lower(),
            str(entry.get("source", "")).strip().lower(),
        )
        if pair in rebuilt_pairs and key not in recorded_keys:
            entries.pop(key, None)
            print(f"  removed superseded architecture entry {key}")

    config = json.loads(Path("patch-config.json").read_text(encoding="utf-8"))
    for item in config.get("patch_list", []):
        app = str(item.get("app_name", "")).strip().lower()
        source = str(item.get("source", "")).strip().lower()
        matching = [
            entry for entry in entries.values()
            if str(entry.get("app_name", "")).strip().lower() == app
            and str(entry.get("source", "")).strip().lower() == source
        ]
        if not matching:
            raise RuntimeError(f"No manifest records for active app {app}/{source}")
        package_ids = {str(entry.get("package_id") or "").strip() for entry in matching}
        if "" in package_ids:
            raise RuntimeError(
                f"Missing Package ID for active app {app}/{source}; "
                "refusing to publish an incomplete manifest."
            )
        if len(package_ids) != 1:
            raise RuntimeError(
                f"Conflicting Package IDs for {app}/{source}: {sorted(package_ids)}"
            )
        print(f"  verified final APK Package ID for {app}/{source}: {next(iter(package_ids))}")

    for entry in entries.values():
        entry.pop("pending_source_sig", None)

    with open("manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print(f"Wrote manifest.json with {len(entries)} entries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
