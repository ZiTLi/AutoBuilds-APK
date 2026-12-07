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
import base64
import os
import urllib.error
import urllib.request
import urllib.parse
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import downloader, utils  # noqa: E402

APP_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
PROVIDERS = ("apkmirror", "apkpure", "uptodown", "aptoide")


def resolve_repo_name(value: str) -> str:
    """Resolve a repository name only when GitHub returns one exact match."""
    raw = (value or "").strip()
    if "/" in raw or "://" in raw:
        return raw
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", raw):
        raise ValueError("Source repo must be a GitHub URL, owner/repository, or exact repository name")
    query = urllib.parse.quote(f"{raw} in:name", safe="")
    result = github_api_json(f"https://api.github.com/search/repositories?q={query}&per_page=100")
    matches = [item for item in result.get("items", []) if str(item.get("name", "")).casefold() == raw.casefold()]
    if not matches:
        raise ValueError(f"No GitHub repository named '{raw}' was found")
    if len(matches) > 1:
        choices = ", ".join(item.get("full_name", "") for item in matches[:10])
        raise ValueError(f"Repository name '{raw}' is ambiguous. Use its full URL or owner/repository. Matches: {choices}")
    return str(matches[0]["full_name"])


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



def github_api_json(url: str) -> dict:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise ValueError(f"GitHub resource not found: {url}") from error
        raise RuntimeError(f"GitHub API request failed ({error.code}) for {url}") from error


def resolve_repository_target(identifier: str, source_repo: str) -> dict:
    """Resolve an app name or package ID against the exact supplied patch repository."""
    source_repo = resolve_repo_name(source_repo)
    owner, repo = parse_github_repo(source_repo)
    api_root = f"https://api.github.com/repos/{owner}/{repo}"
    metadata_response = github_api_json(f"{api_root}/contents/patches-list.json")
    try:
        metadata = json.loads(base64.b64decode(metadata_response["content"]).decode("utf-8"))
    except (KeyError, ValueError, UnicodeDecodeError) as error:
        raise ValueError("Repository patches-list.json is missing or is not valid JSON") from error
    patches = metadata.get("patches") if isinstance(metadata, dict) else None
    if not isinstance(patches, list):
        raise ValueError("Repository patches-list.json does not contain a valid patches array")
    needle = identifier.strip().casefold()
    if not needle:
        raise ValueError("Enter an application name or Android package ID")
    matches = {}
    for patch in patches:
        if not isinstance(patch, dict):
            continue
        compatible = patch.get("compatiblePackages", [])
        if not isinstance(compatible, list):
            continue
        for item in compatible:
            if not isinstance(item, dict):
                continue
            package = str(item.get("packageName") or "").strip()
            name = str(item.get("name") or "").strip()
            if package and (needle == package.casefold() or (name and needle == name.casefold())):
                matches[package] = {"package_id": package, "display_name": name or package}
    if not matches:
        raise ValueError(f"'{identifier}' was not found in {owner}/{repo}/patches-list.json")
    if len(matches) > 1:
        choices = ", ".join(f"{v['display_name']} ({k})" for k, v in sorted(matches.items()))
        raise ValueError(f"'{identifier}' matches multiple package IDs: {choices}. Enter the exact package ID.")
    target = next(iter(matches.values()))
    app_slug = re.sub(r"[^a-z0-9_-]+", "-", target["display_name"].casefold()).strip("-")
    source_slug = re.sub(r"[^a-z0-9._-]+", "-", repo.casefold()).strip("-")
    if not APP_RE.fullmatch(app_slug) or not APP_RE.fullmatch(source_slug):
        raise ValueError("Could not derive safe app/source slugs from repository metadata")
    release = github_api_json(f"{api_root}/releases/latest")
    bundles = [a.get("name", "") for a in release.get("assets", [])
               if str(a.get("name", "")).lower().endswith(".mpp")]
    if not bundles:
        raise ValueError(f"The latest release of {owner}/{repo} has no .mpp patch bundle")
    print(f"Verified patch repository: https://github.com/{owner}/{repo}")
    print(f"Resolved app: {target['display_name']} ({target['package_id']})")
    print(f"Latest release: {release.get('tag_name', 'unknown')}; bundle(s): {', '.join(bundles)}")
    return {**target, "app": app_slug, "source": source_slug,
            "repository_url": f"https://github.com/{owner}/{repo}"}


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
            {"name": "morphe-patches"},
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

    # Ensure every new app has site metadata; preserve existing category/description.
    site_meta_path = Path("site/meta.json")
    site_meta = json.loads(site_meta_path.read_text(encoding="utf-8"))
    if app not in site_meta:
        site_meta[app] = {"category": "Другое"}
        site_meta_path.write_text(json.dumps(site_meta, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
        created.append(str(site_meta_path))
        print(f"Created default site category for {app}: Другое")

    return {
        "app": app,
        "source": source,
        "package_id": package_id,
        "source_config": str(source_path),
        "site_meta_config": str(site_meta_path),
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
    parser.add_argument("--app-identifier", required=True, help="Application name or Android package ID")
    parser.add_argument("--source-repo", required=True, help="Exact GitHub patch repository URL")
    args = parser.parse_args()

    try:
        target = resolve_repository_target(args.app_identifier, args.source_repo)
        prepared = prepare_target(
            target["app"], target["source"], target["package_id"], args.source_repo, target["app"]
        )
        prepared["display_name"] = target["display_name"]
        prepared["repository_url"] = target["repository_url"]
        output_path = os.environ.get("GITHUB_OUTPUT")
        if output_path:
            with open(output_path, "a", encoding="utf-8") as output:
                output.write("app_name=" + prepared["app"] + "\n")
                output.write("source=" + prepared["source"] + "\n")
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
