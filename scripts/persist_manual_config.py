#!/usr/bin/env python3
"""Hand the new app configuration of a Manual Updater build to a separate job.

The build job runs third-party patch tools, so it gets a read-only token and
cannot push. It only EXPORTS the files the preparation step created:

  python scripts/persist_manual_config.py export --out manual-config

A separate job (write access, no third-party code) downloads that folder,
validates it and puts it into the checkout; the workflow then commits it:

  python scripts/persist_manual_config.py persist --src manual-config \
      --app A --source S --arch universal

Only a fixed set of paths is accepted (never workflows, src/ or scripts/);
existing files are never overwritten; site/meta.json only gets the app's own
new key; arch-config.json is edited here, not taken from the build.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

REPORT = "manual-updater-test-preparation.json"
PLATFORMS = "apkmirror|apkpure|aptoide|uptodown|apkcombo|apkfab|androidapksbox|github|codeberg"
NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*"
ALLOWED = {
    "source_config": re.compile(rf"^sources/{NAME}\.json$"),
    "app_config": re.compile(rf"^apps/(?:{PLATFORMS})/{NAME}\.json$"),
    "patch_selection": re.compile(rf"^patches/{NAME}\.txt$"),
    "site_meta_config": re.compile(r"^site/meta\.json$"),
}
ARCHES = {"arm64-v8a", "armeabi-v7a", "universal"}
APP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


def _safe(field: str, value) -> str:
    value = str(value or "")
    if ".." in value.split("/") or not ALLOWED[field].match(value):
        raise SystemExit(f"Refusing {field}={value!r}: not an allowed configuration path")
    return value


def export_config(src: Path, out: Path) -> list[str]:
    """Copy the report and the files it names into ``out`` (same relative paths)."""
    data = json.loads((src / REPORT).read_text(encoding="utf-8"))
    if not data.get("compatibility_validated"):
        raise SystemExit("Morphe compatibility was not validated; refusing to export configuration")
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src / REPORT, out / REPORT)
    exported = []
    for field in ALLOWED:
        rel = _safe(field, data.get(field))
        if not (src / rel).is_file():
            raise SystemExit(f"Generated configuration file is missing: {rel}")
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / rel, out / rel)
        exported.append(rel)
    return exported


def persist(src: Path, repo: Path, app: str, source: str, arch: str) -> list[str]:
    """Validate the exported configuration and apply it to ``repo``.
    Returns the repository-relative paths changed (for ``git add``)."""
    if not APP_RE.match(app) or not APP_RE.match(source):
        raise SystemExit(f"Refusing app/source name: {app!r}/{source!r}")
    if arch not in ARCHES:
        raise SystemExit(f"Refusing architecture {arch!r}")
    report = src / REPORT
    if not report.is_file():
        raise SystemExit("Preparation report is missing; refusing to persist configuration")
    data = json.loads(report.read_text(encoding="utf-8"))
    if not data.get("compatibility_validated"):
        raise SystemExit("Morphe compatibility was not validated; refusing to persist configuration")

    changed: list[str] = []
    for field in ("source_config", "app_config", "patch_selection"):
        rel = _safe(field, data.get(field))
        source_file, target = src / rel, repo / rel
        if not source_file.is_file():
            raise SystemExit(f"Generated configuration file is missing: {rel}")
        if rel.endswith(".json"):
            json.loads(source_file.read_text(encoding="utf-8"))  # must be valid JSON
        if target.exists():
            continue  # an existing configuration is never overwritten
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_file, target)
        changed.append(rel)

    meta_rel = _safe("site_meta_config", data.get("site_meta_config"))
    built_meta = json.loads((src / meta_rel).read_text(encoding="utf-8"))
    meta_path = repo / meta_rel
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    if app not in meta and isinstance(built_meta.get(app), dict):
        meta[app] = built_meta[app]  # only this app's own new entry
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        changed.append(meta_rel)

    arch_path = repo / "arch-config.json"
    arch_data = json.loads(arch_path.read_text(encoding="utf-8")) if arch_path.is_file() else []
    if not isinstance(arch_data, list):
        raise SystemExit("arch-config.json must be a JSON array")
    arch_data = [i for i in arch_data if not (i.get("app_name") == app and i.get("source") == source)]
    arch_data.append({"app_name": app, "source": source, "arches": [arch]})
    arch_path.write_text(json.dumps(arch_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    changed.append("arch-config.json")
    return changed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    exp = sub.add_parser("export")
    exp.add_argument("--out", type=Path, required=True)
    per = sub.add_parser("persist")
    per.add_argument("--src", type=Path, required=True)
    per.add_argument("--app", required=True)
    per.add_argument("--source", required=True)
    per.add_argument("--arch", required=True)
    args = parser.parse_args(argv)
    if args.command == "export":
        files = export_config(Path("."), args.out)
    else:
        files = persist(args.src, Path("."), args.app, args.source, args.arch)
    print("\n".join(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
