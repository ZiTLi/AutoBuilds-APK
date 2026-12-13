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
import os
import time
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



GITHUB_API = "https://api.github.com"
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4
MAX_WAIT_SECONDS = 90


class GitHubNotFound(ValueError):
    """The requested GitHub resource does not exist (HTTP 404)."""


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _retry_wait(error: urllib.error.HTTPError | None, attempt: int) -> float | None:
    """Seconds to wait before the next attempt, or None when retrying is pointless."""
    if error is None:  # network error or timeout
        return float(2 ** attempt)
    headers = error.headers or {}
    rate_limited = error.code == 429 or (
        error.code == 403 and (str(headers.get("X-RateLimit-Remaining", "")) == "0"
                               or headers.get("Retry-After"))
    )
    if error.code not in RETRY_STATUSES and not rate_limited:
        return None
    retry_after = headers.get("Retry-After")
    if retry_after and str(retry_after).isdigit():
        return min(float(retry_after), MAX_WAIT_SECONDS)
    reset = headers.get("X-RateLimit-Reset")
    if rate_limited and reset and str(reset).isdigit():
        wait = int(reset) - time.time() + 1
        return wait if 0 < wait <= MAX_WAIT_SECONDS else None
    return float(2 ** attempt)


def github_request(url: str, accept: str = "application/vnd.github+json",
                   timeout: int = 60, auth: bool = True) -> bytes:
    """GET with the workflow token, retrying network errors, 5xx and rate limits."""
    headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28",
               "User-Agent": "AutoBuilds-APK-manual-updater"}
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token and auth:
        headers["Authorization"] = f"Bearer {token}"
    last_error: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers),
                                        timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise GitHubNotFound(f"GitHub resource not found: {url}") from error
            last_error = error
            wait = _retry_wait(error, attempt)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            last_error = error
            wait = _retry_wait(None, attempt)
        if wait is None or attempt == MAX_ATTEMPTS:
            break
        print(f"GitHub request failed ({last_error}); retrying in {wait:.0f}s: {url}")
        _sleep(wait)
    code = getattr(last_error, "code", None)
    raise RuntimeError(f"GitHub request failed ({code or last_error}) for {url}") from last_error


def github_api_json(url: str):
    return json.loads(github_request(url).decode("utf-8"))


def github_raw_text(url: str) -> str:
    """A repository file from a contents URL, as the file itself (any size up to 100 MB:
    the default JSON answer leaves "content" empty for files over 1 MB)."""
    return github_request(url, accept="application/vnd.github.raw+json").decode("utf-8")


def resolve_repo_name(value: str) -> str:
    """Resolve a repository name only when GitHub returns one exact match."""
    raw = (value or "").strip()
    if "/" in raw or "://" in raw:
        return raw
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", raw):
        raise ValueError("Source repo must be a GitHub URL, owner/repository, or exact repository name")
    query = urllib.parse.quote(f"{raw} in:name", safe="")
    result = github_api_json(f"{GITHUB_API}/search/repositories?q={query}&per_page=100")
    matches = [item for item in result.get("items", []) if str(item.get("name", "")).casefold() == raw.casefold()]
    if not matches:
        raise ValueError(f"No GitHub repository named '{raw}' was found")
    if len(matches) > 1:
        choices = ", ".join(item.get("full_name", "") for item in matches[:10])
        raise ValueError(f"Repository name '{raw}' is ambiguous. Use its full URL or owner/repository. Matches: {choices}")
    return str(matches[0]["full_name"])


# --- What this repository already knows -------------------------------------

def local_sources() -> dict[str, tuple[str, str]]:
    """{source slug: (owner, repo)} of the GitHub patch repository of every sources/*.json."""
    result: dict[str, tuple[str, str]] = {}
    for path in sorted(Path("sources").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, list):
            continue
        repos = [
            (str(item["user"]), str(item["repo"]))
            for item in data[1:]
            if isinstance(item, dict) and item.get("user") and item.get("repo")
            and (item.get("provider") or "github").lower() == "github"
            and not downloader._is_tool_entry(item)
        ]
        if len({(o.lower(), r.lower()) for o, r in repos}) == 1:
            result[path.stem.lower()] = repos[-1]
    return result


def local_apps() -> dict[str, str]:
    """{app slug: package ID} of every apps/<provider>/*.json."""
    result: dict[str, str] = {}
    for provider in PROVIDERS:
        for path in sorted((Path("apps") / provider).glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            package = str(data.get("package") or "").strip() if isinstance(data, dict) else ""
            if package:
                result.setdefault(path.stem.lower(), package)
    return result


def configured_pairs() -> set[tuple[str, str]]:
    """(app, source) pairs listed in patch-config.json."""
    try:
        data = json.loads(Path("patch-config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    rows = data.get("patch_list", []) if isinstance(data, dict) else data
    return {
        (str(row.get("app_name", "")).lower(), str(row.get("source", "")).lower())
        for row in rows if isinstance(row, dict)
    }


def resolve_source_repo(value: str) -> tuple[str, str, str | None]:
    """(owner, repo, known source slug or None) for the source_repo input.

    A bare name is first looked up here: an existing source slug ("hxreborn")
    or the repository name of exactly one known source; only then GitHub search."""
    raw = (value or "").strip()
    if "/" in raw or "://" in raw:
        owner, repo = parse_github_repo(raw)
        return owner, repo, None
    if not raw:
        raise ValueError("Enter the patch repository (URL, owner/repository or name)")
    known = local_sources()
    if raw.lower() in known:
        owner, repo = known[raw.lower()]
        print(f"Source repo '{raw}' is the existing source {raw.lower()}: https://github.com/{owner}/{repo}")
        return owner, repo, raw.lower()
    by_name = {(o.lower(), r.lower()): (o, r) for o, r in known.values()
               if r.lower() == raw.removesuffix(".git").lower()}
    if len(by_name) == 1:
        owner, repo = next(iter(by_name.values()))
        return owner, repo, None
    if len(by_name) > 1:
        choices = ", ".join(sorted(f"{o}/{r}" for o, r in by_name.values()))
        raise ValueError(f"Repository name '{raw}' matches several known sources: {choices}. "
                         "Use owner/repository or the source name.")
    owner, repo = parse_github_repo(resolve_repo_name(raw))
    return owner, repo, None


def _sources_for(owner: str, repo: str) -> list[str]:
    return sorted(slug for slug, (o, r) in local_sources().items()
                  if o.lower() == owner.lower() and r.lower() == repo.lower())


def _sources_mentioning(owner: str, repo: str) -> list[str]:
    """Source slugs whose file lists this repository at all (also next to other patch repos)."""
    found = []
    for path in sorted(Path("sources").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for item in data if isinstance(data, list) else []:
            if (isinstance(item, dict) and str(item.get("user", "")).lower() == owner.lower()
                    and str(item.get("repo", "")).lower() == repo.lower()):
                found.append(path.stem.lower())
                break
    return found


# --- The patch repository's own list ----------------------------------------

def _release_json_assets(owner: str, repo: str) -> list[str]:
    urls: list[str] = []
    try:
        releases = github_api_json(f"{GITHUB_API}/repos/{owner}/{repo}/releases?per_page=10")
    except (GitHubNotFound, RuntimeError, ValueError):
        return urls
    for release in releases if isinstance(releases, list) else []:
        for asset in release.get("assets") or []:
            name = str(asset.get("name") or "").lower()
            if name.endswith(".json") and ("patch" in name or "list" in name) and asset.get("browser_download_url"):
                urls.append(asset["browser_download_url"])
        if urls:
            break
    return urls


def load_patch_list(owner: str, repo: str) -> dict | None:
    """patches-list.json (or patches.json, or the same list attached to a recent
    release) of a patch repository, or None when none can be read."""
    for name in ("patches-list.json", "patches.json"):
        url = f"{GITHUB_API}/repos/{owner}/{repo}/contents/{name}"
        try:
            data = json.loads(github_raw_text(url))
        except GitHubNotFound:
            continue
        except (RuntimeError, ValueError, UnicodeDecodeError) as error:
            print(f"Could not read {owner}/{repo}/{name}: {error}")
            continue
        if isinstance(data, dict) and isinstance(data.get("patches"), list):
            return data
        if isinstance(data, list):
            return {"patches": data}
    for url in _release_json_assets(owner, repo):
        try:
            # Release asset downloads redirect to another host: no token there.
            data = json.loads(github_request(url, accept="application/octet-stream", auth=False).decode("utf-8"))
        except (GitHubNotFound, RuntimeError, ValueError, UnicodeDecodeError):
            continue
        if isinstance(data, dict) and isinstance(data.get("patches"), list):
            return data
        if isinstance(data, list):
            return {"patches": data}
    return None


def _packages_in(metadata: dict, needle: str) -> dict[str, str]:
    """{package ID: display name} of the apps in a patch list matching a name or package ID."""
    matches: dict[str, str] = {}
    for patch in metadata.get("patches") or []:
        if not isinstance(patch, dict):
            continue
        compatible = patch.get("compatiblePackages") or []
        if isinstance(compatible, dict):  # older format: {package: [versions]}
            compatible = [{"packageName": key} for key in compatible]
        if not isinstance(compatible, list):
            continue
        for item in compatible:
            if not isinstance(item, dict):
                continue
            package = str(item.get("packageName") or item.get("name") or "").strip()
            name = str(item.get("name") or "").strip() if item.get("packageName") else ""
            if package and (needle == package.casefold() or (name and needle == name.casefold())):
                matches.setdefault(package, name or package)
    return matches


def _new_bundle_check(owner: str, repo: str) -> str:
    """Tag of the newest release with an .mpp bundle; ValueError when there is none."""
    candidates = []
    try:
        candidates.append(github_api_json(f"{GITHUB_API}/repos/{owner}/{repo}/releases/latest"))
    except GitHubNotFound:
        pass
    try:
        listed = github_api_json(f"{GITHUB_API}/repos/{owner}/{repo}/releases?per_page=10")
        candidates += listed if isinstance(listed, list) else []
    except GitHubNotFound:
        pass
    for release in candidates:
        bundles = [str(a.get("name", "")) for a in release.get("assets") or []
                   if str(a.get("name", "")).lower().endswith(".mpp")]
        if bundles:
            print(f"Release {release.get('tag_name', 'unknown')}: bundle(s) {', '.join(bundles)}")
            return str(release.get("tag_name") or "")
    raise ValueError(f"{owner}/{repo} has no release with an .mpp patch bundle")


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", value.casefold()).strip("-")


def resolve_repository_target(identifier: str, source_repo: str) -> dict:
    """App slug, source slug and package ID for an app name or package ID and a patch repository.

    Apps and sources this repository already has keep their slugs (so a manual
    build replaces the published release instead of creating a duplicate);
    only unknown ones are looked up in the patch repository's list."""
    needle = (identifier or "").strip().casefold()
    if not needle:
        raise ValueError("Enter an application name or Android package ID")
    owner, repo, named_source = resolve_source_repo(source_repo)
    repository_url = f"https://github.com/{owner}/{repo}"
    sources = [named_source] if named_source else _sources_for(owner, repo)
    apps = local_apps()
    pairs = configured_pairs()

    known_apps = {slug: pkg for slug, pkg in apps.items()
                  if needle == slug or needle == pkg.casefold()}
    package_id, display_name = "", ""
    if known_apps and sources:
        paired = sorted((a, s) for a in known_apps for s in sources if (a, s) in pairs)
        if len(paired) == 1 or (not paired and len(known_apps) == 1 and len(sources) == 1):
            app_slug, source_slug = paired[0] if paired else (next(iter(known_apps)), sources[0])
            package_id = known_apps[app_slug]
            print(f"Known app/source: {app_slug} ({package_id}) / {source_slug} — {repository_url}")
            return {"package_id": package_id, "display_name": app_slug, "app": app_slug,
                    "source": source_slug, "repository_url": repository_url, "known": True}
        if len(paired) > 1:
            raise ValueError("Ambiguous app/source: " + ", ".join(f"{a}/{s}" for a, s in paired))

    metadata = load_patch_list(owner, repo)
    if metadata is not None:
        matches = _packages_in(metadata, needle)
        if not matches:
            # A known app slug ("youtube-music") that the list names differently.
            for slug, pkg in known_apps.items():
                if _packages_in(metadata, pkg.casefold()):
                    matches.setdefault(pkg, slug)
        if not matches:
            raise ValueError(f"'{identifier}' was not found in {owner}/{repo}/patches-list.json")
        if len(matches) > 1:
            choices = ", ".join(f"{v} ({k})" for k, v in sorted(matches.items()))
            raise ValueError(f"'{identifier}' matches multiple package IDs: {choices}. Enter the exact package ID.")
        package_id, display_name = next(iter(matches.items()))
    elif len({pkg for pkg in known_apps.values()}) == 1:
        package_id = next(iter(known_apps.values()))
        display_name = next(iter(known_apps))
        print(f"{owner}/{repo} publishes no readable patch list; using the known package {package_id}. "
              "Morphe checks compatibility next.")
    elif PACKAGE_RE.fullmatch(identifier.strip()):
        package_id = display_name = identifier.strip()
        print(f"{owner}/{repo} publishes no readable patch list; using package {package_id} as entered. "
              "Morphe checks compatibility next.")
    else:
        raise ValueError(f"{owner}/{repo} has no readable patches-list.json; "
                         "enter the app's exact Android package ID instead of its name")

    # An app this repository already has keeps its slug, whatever the patch list calls it.
    same_package = sorted(slug for slug, pkg in apps.items() if pkg.casefold() == package_id.casefold())
    preferred = [slug for slug in same_package if any((slug, s) in pairs for s in sources)]
    if len(preferred) == 1:
        app_slug = preferred[0]
    elif len(same_package) == 1:
        app_slug = same_package[0]
    elif same_package:
        derived = _slug(display_name)
        if derived not in same_package:
            raise ValueError(f"Package {package_id} has several app configs: {', '.join(same_package)}. "
                             "Enter the app name to choose one.")
        app_slug = derived
    else:
        app_slug = _slug(display_name)
        if not APP_RE.fullmatch(app_slug):
            app_slug = _slug(package_id.replace(".", "-"))

    if sources:
        paired_sources = [s for s in sources if (app_slug, s) in pairs]
        if len(paired_sources) == 1 or len(sources) == 1:
            source_slug = (paired_sources or sources)[0]
        else:
            raise ValueError(f"{owner}/{repo} is used by several sources: {', '.join(sources)}. "
                             "Enter the source name as source_repo.")
    else:
        mentioned = _sources_mentioning(owner, repo)
        if mentioned:
            raise ValueError(f"{owner}/{repo} is already part of source(s) {', '.join(mentioned)}. "
                             "Enter the source name as source_repo.")
        _new_bundle_check(owner, repo)
        existing = local_sources()
        source_slug = _slug(repo)
        if source_slug in existing or utils.find_config_file(Path("sources"), source_slug) is not None:
            source_slug = _slug(f"{owner}-{repo}")
            if source_slug in existing or utils.find_config_file(Path("sources"), source_slug) is not None:
                raise ValueError(f"Source names {_slug(repo)!r} and {source_slug!r} are already taken")
    if not APP_RE.fullmatch(app_slug) or not APP_RE.fullmatch(source_slug):
        raise ValueError("Could not derive safe app/source slugs from repository metadata")
    print(f"Verified patch repository: {repository_url}")
    print(f"Resolved app: {display_name} ({package_id}) -> {app_slug}/{source_slug}")
    return {"package_id": package_id, "display_name": display_name, "app": app_slug,
            "source": source_slug, "repository_url": repository_url, "known": False}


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
        site_meta_path.write_text(json.dumps(site_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
        repo_path = target["repository_url"].removeprefix("https://github.com/")
        prepared = prepare_target(
            target["app"], target["source"], target["package_id"], repo_path, target["app"]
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
