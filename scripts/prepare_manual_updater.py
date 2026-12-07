#!/usr/bin/env python3
"""Prepare an isolated Manual Updater target without changing tracked configs.

New targets may provide a GitHub Morphe patch repository and Android package ID.
Generated source/provider/patch-selection files exist only in the workflow
workspace; the test workflow never commits them.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import downloader, utils  # noqa: E402

APP_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
PROVIDERS = (
    "apkmirror", "apkpure", "uptodown", "aptoide",
    "github", "apkcombo", "apkfab", "androidapksbox",
)


def parse_github_repo(value: str) -> tuple[str, str]:
    raw = (value or "").strip()
    if not raw:
        raise ValueError("A new patch source requires source_repo (GitHub owner/repository or URL)")
    if "://" in raw:
        parsed = urlparse(raw)
        if parsed.hostname not in {"github.com", "www.github.com"}:
            raise ValueError("Only GitHub patch repositories are supported by this test workflow")
        parts = [part for part in parsed.path.strip("/").split("/") if part]
    else:
        parts = raw.strip("/").split("/")
    if len(parts) != 2 or not all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in parts):
        raise ValueError(f"Invalid GitHub repository: {value!r}; expected owner/repository")
    parts[1] = parts[1].removesuffix(".git")
    return parts[0], parts[1]


def find_app_config(app: str) -> tuple[str, Path, dict] | None:
    for provider in PROVIDERS:
        path = utils.find_config_file(Path("apps") / provider, app)
        if path is not None:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"App config must be a JSON object: {path}")
            return provider, path, data
    return None


def _write_new_json(path: Path, data: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite existing configuration: {path}")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prepare_target(
    app: str,
    source: str,
    package_id: str,
    source_repo: str = "",
    app_store_slug: str = "",
) -> dict:
    app = app.strip().lower()
    source = source.strip().lower()
    package_id = package_id.strip()
    source_repo = source_repo.strip()
    app_store_slug = (app_store_slug or app).strip().lower()

    if not APP_RE.fullmatch(app):
        raise ValueError(f"Invalid app slug: {app!r}")
    if not APP_RE.fullmatch(source):
        raise ValueError(f"Invalid source slug: {source!r}")
    if package_id and not PACKAGE_RE.fullmatch(package_id):
        raise ValueError(f"Invalid Android package ID: {package_id!r}")
    existing_app_config = find_app_config(app)
    if existing_app_config is not None:
        existing_package = str(existing_app_config[2].get("package") or "").strip()
        if not existing_package:
            raise ValueError(f"Existing {existing_app_config[0]} config has no package ID: {existing_app_config[1]}")
        if package_id and existing_package.lower() != package_id.lower():
            raise ValueError(
                f"Package ID mismatch: {existing_app_config[1]} contains {existing_package!r}, "
                f"but package_id input is {package_id!r}. Existing config was not changed."
            )
        package_id = existing_package
    if not SLUG_RE.fullmatch(app_store_slug):
        raise ValueError(f"Invalid APKPure app slug: {app_store_slug!r}")

    created: list[str] = []
    source_path = utils.find_config_file(Path("sources"), source)
    if source_path is None:
        if not package_id:
            raise ValueError("package_id is required when no APK provider config exists")
        owner, repo = parse_github_repo(source_repo)
        source_path = Path("sources") / f"{source}.json"
        source_data = [
            {"name": app},
            {"user": "MorpheApp", "repo": "morphe-cli", "tag": "latest", "role": "tool"},
            {"user": owner, "repo": repo, "tag": ""},
        ]
        _write_new_json(source_path, source_data)
        created.append(str(source_path))
        print(f"Created temporary Morphe source config: {source_path}")
    else:
        source_data = json.loads(source_path.read_text(encoding="utf-8"))
        if not isinstance(source_data, (list, dict)):
            raise ValueError(f"Unsupported source configuration format: {source_path}")
        if source_repo:
            owner, repo = parse_github_repo(source_repo)
            entries = source_data if isinstance(source_data, list) else []
            patch_repos = {
                (str(item.get("user", "")).lower(), str(item.get("repo", "")).lower())
                for item in entries[1:]
                if isinstance(item, dict) and item.get("repo")
                and not downloader._is_tool_entry(item)
            }
            if (owner.lower(), repo.lower()) not in patch_repos:
                raise ValueError(
                    f"Existing source {source!r} points to a different patch repository; "
                    "the test workflow will not overwrite it"
                )
        print(f"Using existing source config unchanged: {source_path}")

    app_config = existing_app_config
    if app_config is None:
        if not package_id:
            raise ValueError("package_id is required when no APK provider config exists")
        app_path = Path("apps/apkpure") / f"{app}.json"
        app_data = {"name": app_store_slug, "package": package_id, "version": ""}
        _write_new_json(app_path, app_data)
        created.append(str(app_path))
        print(f"Created temporary APKPure config: {app_path}")
    else:
        provider, app_path, app_data = app_config
        print(f"Using existing {provider} app config unchanged: {app_path}")

    patch_selection = Path("patches") / f"{app}-{source}.txt"
    if not patch_selection.exists():
        patch_selection.parent.mkdir(parents=True, exist_ok=True)
        patch_selection.write_text(
            "# Generated by test — Manual Updater.\n"
            "# No explicit overrides: Morphe CLI default patch selection is used.\n",
            encoding="utf-8",
        )
        created.append(str(patch_selection))
        print(f"Created temporary default patch-selection config: {patch_selection}")
    else:
        print(f"Using existing patch selection unchanged: {patch_selection}")

    return {
        "app": app,
        "source": source,
        "package_id": package_id,
        "source_config": str(source_path),
        "app_config": str(app_path),
        "patch_selection": str(patch_selection),
        "created": created,
    }


def validate_patch_compatibility(package_id: str, source: str) -> list[str]:
    print(f"Downloading Morphe CLI and patch bundle for source {source}...")
    files, _tool_version = downloader.download_required(source)
    cli = (
        utils.find_file(files, contains="morphe-cli", suffix=".jar", exclude=["dev"])
        or utils.find_file(files, contains="morphe", suffix=".jar")
    )
    bundle = utils.find_file(files, suffix=".mpp")
    if cli is None or bundle is None:
        raise RuntimeError(
            "The selected source did not provide both a Morphe CLI JAR and an .mpp patch bundle. "
            f"Downloaded assets: {[item.name for item in files]}"
        )
    print(f"Using CLI: {cli.name}")
    print(f"Using patch bundle: {bundle.name}")
    versions = utils.get_supported_versions(package_id, str(cli), str(bundle))
    if versions is None:
        raise RuntimeError(
            f"Morphe could not confirm patch compatibility for package {package_id}. "
            "Build stopped to avoid producing an unpatched or incorrectly patched APK."
        )
    if versions:
        print(f"Compatible app versions reported by Morphe: {', '.join(versions)}")
    else:
        print("Morphe compatibility query succeeded; the bundle does not declare a version-specific list.")
    return versions


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--package-id", default="")
    parser.add_argument("--source-repo", default="")
    parser.add_argument("--app-store-slug", default="")
    args = parser.parse_args()

    try:
        prepared = prepare_target(
            args.app, args.source, args.package_id, args.source_repo, args.app_store_slug
        )
        versions = validate_patch_compatibility(prepared["package_id"], prepared["source"])
        summary = {
            **prepared,
            "compatible_versions": versions,
            "compatibility_validated": True,
        }
        Path("manual-updater-test-preparation.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print("Manual Updater target preparation and Morphe compatibility check passed.")
        return 0
    except Exception as error:
        print(f"::error::{type(error).__name__}: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
