#!/usr/bin/env python3
"""
Incremental update checker for Morphe AutoBuilds.

Strategy:
1. Read patch-config.json + arch-config.json -> full expected matrix.
2. Load the latest manifest asset from each configured app's dedicated release.
3. For each (app, source, arch):
   - Determine current configured app version (from apps/<platform>/<app>.json).
   - Determine current patch-source signature (latest GitHub release tag(s) of
     repos listed in sources/<source>.json).
   - Compare to manifest.json -> if changed OR APK missing -> needs build.
4. Output:
   - GitHub Actions outputs: build_matrix (JSON), has_updates, total/update counts.
   - File: build_matrix.json    (matrix entries that need rebuild).
   - File: carry_over.json      (existing APK names to re-upload unchanged).
   - File: new_manifest.json    (manifest to upload with the new release).

Force full rebuild: env FORCE_FULL_REBUILD=true (also: any app missing from the
old manifest is rebuilt automatically).

Fail-safe: a missing initial manifest triggers a deliberate first full rebuild.
Unexpected planning errors fail the job instead of silently triggering a full rebuild.
"""
import os
import sys
import re
import json
import logging
import time
import importlib
import subprocess
import traceback
from pathlib import Path
from typing import Dict, List, Tuple, Optional

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%H:%M:%S',
)

REPO_ROOT = Path(__file__).resolve().parent.parent
PATCH_CONFIG = REPO_ROOT / "patch-config.json"
ARCH_CONFIG = REPO_ROOT / "arch-config.json"
SOURCES_DIR = REPO_ROOT / "sources"
APPS_DIR = REPO_ROOT / "apps"
sys.path.insert(0, str(REPO_ROOT))
from src import release_floor
from src.channel import normalize_channel, channel_for_entry, manifest_asset_name, find_channel_release, extract_patch_version, slug_for

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
FORCE_FULL = os.environ.get("FORCE_FULL_REBUILD", "false").lower() in ("true", "1", "yes")
CHANNEL = normalize_channel(os.environ.get("CHANNEL") or "release")
CHANNEL_MIGRATIONS: set[tuple[str, str]] = set()
ONLY_APP = os.environ.get("ONLY_APP", "").strip().lower()
ONLY_SOURCE = os.environ.get("ONLY_SOURCE", "").strip().lower()
# Plan only app/source pairs that already have a release in this channel and
# leave the rest out, instead of falling back to a full rebuild. Used when the
# daily run also refreshes the manual (Pre-release) builds: a manual pair that was
# never published is not rebuilt by it.
SKIP_UNPUBLISHED = os.environ.get("SKIP_UNPUBLISHED", "").strip().lower() in ("true", "1", "yes")
_UPDATER_MODE_RAW = (os.environ.get("UPDATER_MODE") or "auto").strip().lower()
UPDATER_MODE = {
    "auto": "auto", "авто": "auto",
    "install": "install", "установить": "install",
    "remove": "remove", "удалить": "remove",
}.get(_UPDATER_MODE_RAW, _UPDATER_MODE_RAW)
UNPUBLISHED_PAIRS: set[tuple[str, str]] = set()
# Releases of manual builds made before manifests recorded extra patches were
# all built with the in-app updater (the manual workflow's "updater" switch).
LEGACY_DEV_EXTRA_PATCHES = ["updater"]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def write_gh_output(key: str, value: str) -> None:
    """Append key=value (multiline-safe) to GITHUB_OUTPUT, or print locally."""
    out = os.environ.get("GITHUB_OUTPUT")
    if not out:
        preview = value if len(value) < 200 else value[:200] + "..."
        print(f"[gh-output] {key}={preview}")
        return
    with open(out, "a", encoding="utf-8") as f:
        if "\n" in value:
            f.write(f"{key}<<EOF_GH\n{value}\nEOF_GH\n")
        else:
            f.write(f"{key}={value}\n")


def run_gh(args: List[str], timeout: int = 120) -> Tuple[int, str, str]:
    """Run `gh ...`; returns (rc, stdout, stderr). Never raises."""
    env = os.environ.copy()
    if GITHUB_TOKEN and "GH_TOKEN" not in env:
        env["GH_TOKEN"] = GITHUB_TOKEN
    try:
        p = subprocess.run(
            ["gh", *args],
            capture_output=True, text=True, env=env, timeout=timeout,
        )
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", "gh CLI not found"
    except Exception as e:
        return 1, "", f"{e}"


class ManifestStateError(RuntimeError):
    """The published state could not be read reliably (network, API or a broken
    manifest). Planning must fail (red run, retried next time) instead of
    treating it as "nothing published" and rebuilding everything."""


def run_gh_retry(args: List[str], timeout: int = 120, attempts: int = 3) -> Tuple[int, str, str]:
    """run_gh with a few retries and a growing pause: a single network hiccup
    must not change what the planner decides."""
    rc, out, err = run_gh(args, timeout=timeout)
    for attempt in range(1, attempts):
        if rc == 0:
            break
        wait = 10 * attempt
        logging.warning(f"gh {' '.join(args[:3])} failed ({err.strip()[:200]}); retry in {wait}s")
        time.sleep(wait)
        rc, out, err = run_gh(args, timeout=timeout)
    return rc, out, err


def load_patch_config() -> List[dict]:
    with PATCH_CONFIG.open("r", encoding="utf-8") as f:
        entries = json.load(f).get("patch_list", [])
    CHANNEL_MIGRATIONS.clear()
    selected = []
    for entry in entries:
        if channel_for_entry(entry) != CHANNEL:
            continue
        app = str(entry.get("app_name", "")).lower()
        source = str(entry.get("source", "")).lower()
        if ONLY_APP and app != ONLY_APP:
            continue
        if ONLY_SOURCE and source != ONLY_SOURCE:
            continue
        # Legacy entries without last_channel are treated as having last
        # published as Release, matching the pre-channel configuration behavior.
        last_channel = normalize_channel(entry.get("last_channel") or "release")
        if last_channel != CHANNEL:
            CHANNEL_MIGRATIONS.add((app, source))
        selected.append(entry)
    return selected


def load_arch_config() -> Dict[Tuple[str, str], List[str]]:
    if not ARCH_CONFIG.exists():
        return {}
    with ARCH_CONFIG.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return {
        (e["app_name"], e["source"]): e.get("arches", ["universal"])
        for e in data
    }


def load_app_config_version(app_name: str) -> str:
    """Return the configured 'version' field from the first matching app config,
    or '' if none is pinned (means 'latest at build time')."""
    cfg, _ = load_app_config(app_name)
    return (cfg.get("version") or "").strip() if cfg else ""


def load_app_config(app_name: str) -> Tuple[Optional[dict], Optional[str]]:
    """Return (config_dict, platform) for the first platform that has an app
    config file, or (None, None) if none exists. The platform name matches the
    provider module (apkmirror/apkpure/uptodown/aptoide) so the caller can use it
    to dispatch version lookups."""
    for platform in ("apkmirror", "apkpure", "uptodown", "aptoide"):
        fp = APPS_DIR / platform / f"{app_name}.json"
        if fp.exists():
            try:
                with fp.open("r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"Invalid app configuration {fp}: {exc}") from exc
            if not isinstance(data, dict):
                raise RuntimeError(f"App configuration must be a JSON object: {fp}")
            return data, platform
    return None, None


_latest_app_version_cache: Dict[str, str] = {}


def fetch_latest_app_version(app_name: str) -> str:
    """Query the app's store listing for the newest version currently published.

    This lets plan_incremental() detect that a *new app version* shipped even
    when the app config is pinned to "latest" (config 'version' == ''). Without
    it, the only signals we had were the patch-source signature and the (empty)
    config version, so apps that follow upstream's newest release never triggered
    a rebuild.

    Best-effort: any error (network, parse, missing module) returns '' rather
    than raising, so a transient store outage never degrades to a full rebuild.
    """
    if app_name in _latest_app_version_cache:
        return _latest_app_version_cache[app_name]

    resolved = ""
    config, platform = load_app_config(app_name)
    if config and platform:
        try:
            import importlib
            mod = importlib.import_module(f"src.{platform}")
            get_latest = getattr(mod, "get_latest_version", None)
            if callable(get_latest):
                # Provider signatures vary slightly (some take arch), but all
                # accept (app_name, config). Extra kwargs are not used.
                ver = get_latest(app_name, config)
                if isinstance(ver, str) and ver.strip():
                    resolved = ver.strip()
        except Exception as e:
            logging.info(f"  latest-version probe failed for {app_name}/{platform}: {e}")
            resolved = ""

        # APKCombo is a package-name based final provider, so it needs no
        # per-app config file.  Use it only if the configured store was
        # unreachable; this preserves primary-store version preference while
        # avoiding a false "no update" result during Cloudflare outages.
        if not resolved:
            try:
                fallback = importlib.import_module("src.apkcombo")
                ver = fallback.get_latest_version(app_name, config)
                if isinstance(ver, str) and ver.strip():
                    resolved = ver.strip()
                    logging.info(f"  latest-version fallback {app_name}/apkcombo: {resolved}")
            except Exception as e:
                logging.debug(f"  APKCombo latest-version fallback failed for {app_name}: {e}")

    _latest_app_version_cache[app_name] = resolved
    return resolved


# ---------------------------------------------------------------------------
# Source-signature: detect when patch repos publish new releases
# ---------------------------------------------------------------------------
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Also put this script's own dir on the path so we can reuse record_build's
# filename-version parser (kept in one place so the two always agree).
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src import utils as provider_utils
from record_build import extract_version_from_filename
_repo_sig_cache: Dict[Tuple[str, str, str, str], str] = {}

# Cached raw release dicts keyed by (user, repo, tag). Shared by the source
# signature AND the patches-list lookup so both always read the *same* release
# object for a given repo, and so each repo's release endpoint is hit at most
# once per run (rate-limit friendly).
_github_release_cache: Dict[Tuple[str, str, str], Optional[dict]] = {}


def fetch_repo_signature(user: str, repo: str, tag: str, provider: str = "github") -> str:
    """Get a stable identifier for the current state of a repo's release.
    Returns 'tag_name@published_at' on success, else a short error sentinel."""
    key = (user, repo, tag, provider)
    if key in _repo_sig_cache:
        return _repo_sig_cache[key]

    try:
        if provider == "gitlab":
            # For GitLab we store the project path in the `repo` slot (see
            # get_source_signature), e.g. "Group/Subgroup/Project".
            sig = _fetch_gitlab_signature(repo, tag)
        elif provider == "codeberg":
            sig = _fetch_codeberg_signature(user, repo, tag)
        else:
            sig = _fetch_github_signature(user, repo, tag)
        _repo_sig_cache[key] = sig
        return sig
    except Exception as e:
        # Sentinel format must contain '@err:' so that
        # _is_unreliable_source_sig() (which looks for '@err:') treats this as an
        # unreliable signature and plan_incremental() falls back to the old one.
        sig = f"{tag}@err:{type(e).__name__}"
        _repo_sig_cache[key] = sig
        logging.warning(f"  {provider} api failed for {user}/{repo}: {e}")
        return sig


def _fetch_default_branch_sha(user: str, repo: str) -> str:
    """Fetch the latest commit SHA of the repo's default branch.

    This makes the source signature sensitive to *any* upstream change, not just
    GitHub Releases. Many patch authors push commits or create tags without a
    Release object; some publish exclusively via pre-releases that ``/releases/
    latest`` ignores. The default-branch SHA flips whenever new code lands, so a
    rebuild is triggered even in those cases. Returns '' on failure (best-effort;
    the release-based tokens still form a valid signature)."""
    try:
        rc, out, _ = run_gh(["api", f"repos/{user}/{repo}", "--jq", ".default_branch"])
        if rc != 0 or not out.strip():
            branch = "main"
        else:
            branch = out.strip()
        rc, out, _ = run_gh([
            "api", f"repos/{user}/{repo}/commits/{branch}", "--jq", ".sha"
        ])
        if rc == 0:
            sha = out.strip()
            if sha:
                # Short SHA is plenty for change detection.
                return sha[:12]
    except Exception:
        pass
    return ""


def _fetch_github_release_dict(user: str, repo: str, tag: str) -> Optional[dict]:
    """Resolve a GitHub repo's release object for the given tag, caching it.

    This is the single authoritative release resolver for the planner. It is
    intentionally BROAD so we never miss a rebuild signal:

      - tag == "latest"      -> /releases/latest (falls back to most-recent list)
      - tag in ("","dev","prerelease") -> /releases list, filtered accordingly
      - any other tag        -> /releases/tags/<tag>
      - no release at all    -> None (caller can still use commit-SHA via the
                                signature path)

    `fetch_repo_signature` and `fetch_recommended_version` both go through here,
    so the signature and the recommended-version probe can never disagree about
    which release a repo is on.
    """
    key = (user, repo, tag)
    if key in _github_release_cache:
        return _github_release_cache[key]

    if tag == "latest":
        api = f"repos/{user}/{repo}/releases/latest"
    elif tag in ("", "dev", "prerelease"):
        api = f"repos/{user}/{repo}/releases?per_page=10"
    else:
        api = f"repos/{user}/{repo}/releases/tags/{tag}"

    rc, out, err = run_gh(["api", api])
    if rc != 0:
        # Some repos publish ONLY prereleases, so /releases/latest 404s. Fall
        # back to the list endpoint and pick the most recent release of any kind.
        if tag == "latest":
            list_api = f"repos/{user}/{repo}/releases?per_page=10"
            rc2, out2, _ = run_gh(["api", list_api])
            if rc2 == 0:
                rc, out, err = rc2, out2, _
                api = list_api
        if rc != 0:
            _github_release_cache[key] = None
            return None

    try:
        data = json.loads(out)
    except Exception:
        _github_release_cache[key] = None
        return None

    if isinstance(data, list):
        if tag == "dev":
            data = [r for r in data if "dev" in (r.get("tag_name") or "").lower()]
        elif tag == "prerelease":
            data = [r for r in data if r.get("prerelease")]
        if not data:
            _github_release_cache[key] = None
            return None
        data.sort(key=lambda r: r.get("created_at", ""), reverse=True)
        rel = data[0]
    else:
        rel = data

    _github_release_cache[key] = rel
    return rel


def _fetch_github_signature(user: str, repo: str, tag: str) -> str:
    # Resolve through the shared cache so the signature and the
    # recommended-version probe always read the same release object.
    rel = _fetch_github_release_dict(user, repo, tag)
    if not rel:
        # No release of the requested kind (or no releases at all). Fall back to
        # a commit-SHA-only signature so we still detect upstream changes rather
        # than freezing the signature forever. This is the BROAD path: commits,
        # tags, and pre-releases with no Release object all flip the SHA.
        sha = _fetch_default_branch_sha(user, repo)
        if sha:
            return f"@|sha:{sha}"
        raise RuntimeError(f"no release and no default-branch sha for {user}/{repo}/{tag}")

    tag_name = rel.get("tag_name") or rel.get("name") or "?"
    published = rel.get("published_at") or rel.get("created_at") or "?"
    updated = rel.get("updated_at") or ""

    # Some upstream projects update/re-upload release assets without bumping the
    # release tag. In that case, published_at/tag_name may stay the same, so we
    # also incorporate a deterministic "assets signature" to detect changes.
    assets = rel.get("assets") or []
    asset_parts: List[str] = []
    if isinstance(assets, list):
        for a in assets:
            if not isinstance(a, dict):
                continue
            name = (a.get("name") or "").strip()
            if not name:
                continue
            # Prefer strong identifiers when available.
            digest = (a.get("digest") or "").strip()
            a_updated = (a.get("updated_at") or "").strip()
            size = str(a.get("size") or "").strip()
            # Keep this compact but sensitive to real changes.
            # Prefer sha256 digest, else a (size, updated) composite, else either
            # field on its own. (Previous code had a dead `or` chain: the middle
            # operand was a non-empty f-string by construction.)
            if digest:
                token = digest
            elif size and a_updated:
                token = f"{size}@{a_updated}"
            elif a_updated:
                token = a_updated
            else:
                token = size
            asset_parts.append(f"{name}:{token}")
    asset_parts.sort()
    assets_sig = ",".join(asset_parts)

    # Commit SHA of the default branch: detects commits/tags/prereleases that are
    # not reflected in the Release object. Best-effort; '' if unavailable.
    sha = _fetch_default_branch_sha(user, repo)
    sha_part = f"|sha:{sha}" if sha else ""

    # Format: <tag>@<published>@<updated>|<assets_sig><sha_part>
    return f"{tag_name}@{published}@{updated}|{assets_sig}{sha_part}"


def _fetch_gitlab_signature(project: str, tag: str) -> str:
    from urllib.parse import quote
    encoded = quote(project, safe="")
    if tag == "latest":
        api = f"https://gitlab.com/api/v4/projects/{encoded}/releases/permalink/latest"
    elif tag in ("", "dev", "prerelease"):
        api = f"https://gitlab.com/api/v4/projects/{encoded}/releases"
    else:
        api = f"https://gitlab.com/api/v4/projects/{encoded}/releases/{quote(tag, safe='')}"

    data = provider_utils.fetch_json(api)
    if isinstance(data, list):
        data = data[0] if data else {}
    tag_name = data.get("tag_name") or "?"
    published = data.get("released_at") or data.get("created_at") or "?"
    return f"{tag_name}@{published}"


def _fetch_codeberg_signature(user: str, repo: str, tag: str) -> str:
    from urllib.parse import quote
    base = f"https://codeberg.org/api/v1/repos/{user}/{repo}/releases"
    if tag == "latest":
        api = f"{base}/latest"
    elif tag in ("", "dev", "prerelease"):
        api = base
    else:
        api = f"{base}/tags/{quote(tag, safe='')}"

    data = provider_utils.fetch_json(api)
    # The release list (tag "", dev, prerelease) is an array, newest first.
    if isinstance(data, list):
        data = data[0] if data else {}
    tag_name = data.get("tag_name") or "?"
    published = data.get("published_at") or "?"
    return f"{tag_name}@{published}"


def _fetch_bundle_signature(bundle_url: str) -> str:
    """Compute a content-based signature for a bundle source.

    Previously this was signed as a *static* `f"bundle:{url}"` string, which
    never changes. So when a bundle published new patch/integration versions,
    the signature stayed identical and `plan_incremental()` saw no change ->
    no rebuild was triggered (even though new patches that support new app
    versions had been published).

    We now fetch the bundle JSON and build a signature from its contents so any
    real change (new asset URL/size) flips the signature. Falls back to a static
    sentinel on failure so we don't mask the issue by force-rebuilding every run.
    """
    try:
        data = provider_utils.fetch_json(bundle_url)
    except Exception as e:
        logging.warning(f"  bundle fetch failed for {bundle_url}: {e}")
        return f"bundle:{bundle_url}@err:{type(e).__name__}"

    if not isinstance(data, dict):
        return f"bundle:{bundle_url}@unparseable"

    tokens: List[str] = []
    for key in ("patches", "integrations"):
        for item in data.get(key, []) or []:
            if not isinstance(item, dict):
                continue
            url = (item.get("url") or "").strip()
            name = (item.get("name") or "").strip()
            if url or name:
                tokens.append(f"{key}:{name}:{url}")
    tokens.sort()
    body = ",".join(tokens)
    return f"bundle:{body}" if body else f"bundle:{bundle_url}@empty"


_source_sig_cache: Dict[str, str] = {}


def get_source_signature(source: str) -> str:
    """Combine release signatures of every repo declared in sources/<source>.json
    into a single deterministic string."""
    if source in _source_sig_cache:
        return _source_sig_cache[source]

    src_file = SOURCES_DIR / f"{source}.json"
    if not src_file.exists():
        # Case-insensitive fallback
        for f in SOURCES_DIR.glob("*.json"):
            if f.stem.lower() == source.lower():
                src_file = f
                break
    if not src_file.exists():
        sig = f"missing-source:{source}"
        _source_sig_cache[source] = sig
        return sig

    try:
        with src_file.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        sig = f"unparseable:{e}"
        _source_sig_cache[source] = sig
        return sig

    if isinstance(data, dict) and "bundle_url" in data:
        sig = _fetch_bundle_signature(data["bundle_url"])
        _source_sig_cache[source] = sig
        return sig

    parts: List[str] = []
    if isinstance(data, list):
        for entry in data:
            if not isinstance(entry, dict):
                continue
            provider = (entry.get("provider") or "github").lower().strip()
            tag = entry.get("tag", "latest")
            # Role metadata changes how release notes select their patch source.
            # Include it in the signature so the affected app/source pair is
            # rebuilt once and its existing release notes are refreshed.
            role = (entry.get("role") or "").strip()

            # An entry that carries NO repo identifiers (typically the [0]
            # metadata slot, e.g. {"name": "piko-patches"}) is just the patch
            # package's output name -- download_required() treats it the same way
            # (uses it as `name`, downloads from the remaining entries). It is
            # NOT a repo, so it contributes nothing to the signature and must be
            # skipped. We only track entries that actually declare a repo, which
            # keeps the signature honest about what gets downloaded.
            has_github = bool(entry.get("user") and entry.get("repo"))
            has_project = bool(entry.get("project"))
            if provider == "gitlab" and has_project:
                project = entry.get("project")
                parts.append(f"gitlab:{project}@{fetch_repo_signature('', project, tag, provider)}" + (f"|role:{role}" if role else ""))
            elif provider == "codeberg" and has_github:
                user = entry.get("user")
                repo = entry.get("repo")
                parts.append(f"codeberg:{user}/{repo}@{fetch_repo_signature(user, repo, tag, provider)}" + (f"|role:{role}" if role else ""))
            elif provider == "github" and has_github:
                user = entry.get("user")
                repo = entry.get("repo")
                parts.append(f"{user}/{repo}@{fetch_repo_signature(user, repo, tag, provider)}" + (f"|role:{role}" if role else ""))
            # else: metadata-only entry (no repo) -> intentionally skipped.

    sig = ";".join(parts) if parts else f"empty:{source}"
    _source_sig_cache[source] = sig
    return sig


# ---------------------------------------------------------------------------
# Recommended version: what the builder will actually ship
# ---------------------------------------------------------------------------
_recommended_version_cache: Dict[Tuple[str, str], str] = {}


def _download_release_asset_json(asset_url: str) -> Optional[dict]:
    """Fetch a patch-list asset URL and parse it as JSON. Best-effort."""
    try:
        # provider_utils.session is the same requests.Session the rest of the
        # planner uses for JSON fetches (gitlab/codeberg/bundle).
        resp = provider_utils.session.get(asset_url, timeout=60)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        logging.info(f"  patch-list asset download/parse failed for {asset_url}: {e}")
        return None


def _pick_recommended_target(patches_json: dict, package_name: str) -> str:
    """Given a parsed patches-list.json and a package, return the highest
    non-experimental supported version (i.e. the one the builder ships).

    The upstream patches-list.json marks each compatiblePackages[].targets[]
    entry with ``isExperimental``. The builder (via the Morphe/ReVanced CLI
    `list-versions`, which is derived from this same data) picks the highest
    target, preferring the *recommended* (isExperimental == false) one. We mirror
    that exactly here so the planner's notion of "the current target version"
    matches what the build job will actually emit.

    If no non-experimental target exists we fall back to the highest target of
    any kind (some packages only have experimental targets) and finally to ''.
    """
    patches = patches_json.get("patches") if isinstance(patches_json, dict) else None
    if not isinstance(patches, list):
        return ""

    stable: List[str] = []
    any_kind: List[str] = []

    for patch in patches:
        if not isinstance(patch, dict):
            continue
        for pkg in patch.get("compatiblePackages") or []:
            if not isinstance(pkg, dict):
                continue
            if (pkg.get("packageName") or "") != package_name:
                continue
            for tgt in pkg.get("targets") or []:
                if not isinstance(tgt, dict):
                    continue
                ver = (tgt.get("version") or "").strip()
                if not ver:
                    continue
                any_kind.append(ver)
                if tgt.get("isExperimental") is False:
                    stable.append(ver)

    if stable:
        return provider_utils.get_highest_version(stable) or ""
    return ""


def fetch_recommended_version(app_name: str, source: str) -> str:
    """Return the version the builder is expected to ship for (app, source),
    derived from the patch set's patches-list (highest isExperimental:false
    target for the app's package).

    This is the planner-side mirror of the builder's `get_supported_versions` ->
    CLI `list-versions` selection. Comparing against THIS (not the store's newest
    version) keeps planner and builder in agreement, so we never trigger a
    rebuild whose result is identical to the APK already shipped.

    Best-effort: returns '' on any failure (no patches-list asset, parse error,
    non-github source, etc.). In that case the caller falls back to the legacy
    store-latest probe so we don't regress detection.
    """
    ckey = (app_name, source)
    if ckey in _recommended_version_cache:
        return _recommended_version_cache[ckey]

    resolved = ""

    config, _platform = load_app_config(app_name)
    package = (config or {}).get("package") or ""

    src_file = SOURCES_DIR / f"{source}.json"
    if not src_file.exists():
        for f in SOURCES_DIR.glob("*.json"):
            if f.stem.lower() == source.lower():
                src_file = f
                break

    # Only github sources expose a downloadable patches-list asset we can parse
    # here. Bundle sources already get a content-based signature; their
    # recommended version is whatever the bundle pins, so we leave them to the
    # store-latest fallback. GitLab/Codeberg likewise fall through.
    if package and src_file.exists():
        try:
            with src_file.open("r", encoding="utf-8") as f:
                src_data = json.load(f)
        except Exception:
            src_data = None

        if isinstance(src_data, list):
            for entry in src_data:
                if not isinstance(entry, dict):
                    continue
                if (entry.get("provider") or "github").lower() != "github":
                    continue
                user = entry.get("user")
                repo = entry.get("repo")
                if not (user and repo):
                    continue
                # Reuse the SAME cached release the signature uses -> one API
                # call per repo, and signature/version never disagree.
                rel = _fetch_github_release_dict(user, repo, entry.get("tag", "latest"))
                if not rel:
                    continue
                # The patches asset: .json (human/machine list) or .mpp/.jar.
                # We only parse the .json form; .mpp/.jar are opaque here.
                patch_asset_url = ""
                for a in rel.get("assets") or []:
                    if not isinstance(a, dict):
                        continue
                    name = (a.get("name") or "").lower()
                    if name.endswith(".json") and ("patch" in name or "list" in name):
                        patch_asset_url = a.get("browser_download_url") or ""
                        break
                if not patch_asset_url:
                    continue
                pj = _download_release_asset_json(patch_asset_url)
                if pj is None:
                    continue
                resolved = _pick_recommended_target(pj, package)
                if resolved:
                    break

    _recommended_version_cache[ckey] = resolved
    return resolved


# ---------------------------------------------------------------------------
# Existing release manifest + assets
# ---------------------------------------------------------------------------
def _get_repo_owner_name() -> Optional[Tuple[str, str]]:
    repo = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if "/" not in repo:
        return None
    owner, name = repo.split("/", 1)
    owner = owner.strip()
    name = name.strip()
    if not owner or not name:
        return None
    return owner, name


def fetch_dedicated_release_state() -> Tuple[Optional[dict], List[str]]:
    """Build the incremental state from the latest dedicated release of each configured app/source."""
    repo = _get_repo_owner_name()
    if not repo:
        logging.error("GITHUB_REPOSITORY is missing; cannot read dedicated releases")
        return None, []

    owner, name = repo
    rc, out, err = run_gh_retry([
        "api", "--paginate", "--slurp", f"repos/{owner}/{name}/releases?per_page=100"
    ], timeout=300)
    if rc != 0:
        raise ManifestStateError(f"Could not list dedicated releases: {err.strip()}")

    try:
        pages = json.loads(out)
        if not isinstance(pages, list):
            raise ValueError("GitHub releases response is not an array")
        releases = (
            [release for page in pages for release in page]
            if pages and isinstance(pages[0], list)
            else pages
        )
    except Exception as exc:
        raise ManifestStateError(f"Invalid GitHub releases response: {exc}") from exc

    merged = {"entries": {}}
    apk_names: List[str] = []
    missing = []
    import tempfile

    for item in load_patch_config():
        app = str(item.get("app_name") or "").strip()
        source = str(item.get("source") or "").strip()
        if not app or not source:
            continue
        # Release channel: a normal release; Pre-release: one GitHub marks as
        # pre-release (or an older one with a "dev-" tag).
        release, asset_name = find_channel_release(releases, app, source, CHANNEL)
        if release is None:
            missing.append(f"{app}/{source}")
            continue

        tag = release.get("tag_name")
        with tempfile.TemporaryDirectory(prefix="app-manifest-") as temp_dir:
            rc, _, err = run_gh_retry([
                "release", "download", str(tag), "--repo", f"{owner}/{name}",
                "--pattern", asset_name, "--dir", temp_dir, "--clobber"
            ], timeout=300)
            manifest_path = Path(temp_dir) / asset_name
            if rc != 0 or not manifest_path.is_file():
                raise ManifestStateError(f"Could not download {asset_name} from {tag}: {err.strip()}")
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8"))
                entries = data.get("entries", {})
                if not isinstance(entries, dict) or not entries:
                    raise ValueError("manifest entries are empty or invalid")
                if str(data.get("app_name", "")).lower() != app.lower():
                    raise ValueError("manifest app does not match patch-config")
                published_source = str(data.get("source", "")).lower()
                # Older manifests say "auto" / "dev".
                manifest_channel = normalize_channel(str(data.get("channel") or "release"))
                if manifest_channel != CHANNEL:
                    raise ValueError(
                        f"manifest channel {manifest_channel!r} does not match active channel {CHANNEL!r}"
                    )
                for key, value in entries.items():
                    if published_source and published_source != source.lower():
                        # The pair's patch source was changed in patch-config: same
                        # public name, new source. Its state carries over (the app
                        # version stays the floor), the patch version does not.
                        value = dict(value, source=source, source_switched_from=published_source)
                        key = make_manifest_key(app, source, str(value.get("arch") or key.rsplit("|", 1)[-1]))
                    merged["entries"][key] = value
                if published_source and published_source != source.lower():
                    logging.info(f"  {app}: patch source changed {published_source} -> {source}")
            except Exception as exc:
                raise ManifestStateError(f"Invalid {asset_name} in {tag}: {exc}") from exc

        release_apks = [
            asset.get("name", "") for asset in release.get("assets", [])
            if str(asset.get("name", "")).lower().endswith(".apk")
        ]
        apk_names.extend(release_apks)
        logging.info(f"  Loaded {app}/{source}: {tag}, {len(release_apks)} APK(s)")

    if missing and SKIP_UNPUBLISHED:
        logging.info("Not published in this channel yet, left out: " + ", ".join(missing))
        for pair in missing:
            app, _, source = pair.partition("/")
            UNPUBLISHED_PAIRS.add((app.lower(), source.lower()))
        return merged, sorted(set(apk_names))

    if missing and merged["entries"]:
        # Pairs not published in this channel yet (new, or switched by hand
        # from Pre-release to Release) are planned as new entries; the other pairs keep
        # their incremental state instead of a full rebuild of everything.
        logging.warning("Not published in this channel yet, planned as new: " + ", ".join(missing))

    if not merged["entries"]:
        logging.error("No entries found in dedicated release manifests")
        return None, []

    logging.info(f"Loaded {len(merged['entries'])} manifest entries from dedicated releases")
    return merged, sorted(set(apk_names))



# ---------------------------------------------------------------------------
# Matrix planning
# ---------------------------------------------------------------------------
def build_full_matrix() -> List[dict]:
    """Expand patch-config + arch-config into the full per-arch matrix."""
    patch_list = load_patch_config()
    arch_map = load_arch_config()
    matrix: List[dict] = []
    seen = set()
    for entry in patch_list:
        app = entry.get("app_name")
        src = entry.get("source")
        if not app or not src:
            continue
        arches = arch_map.get((app, src), ["universal"])
        for arch in arches:
            key = (app, src, arch)
            if key in seen:
                continue
            seen.add(key)
            matrix.append({"app_name": app, "source": src, "arch": arch, "channel": CHANNEL})
    return matrix


def make_manifest_key(app: str, source: str, arch: str) -> str:
    return f"{app}|{source}|{arch}"


def _is_unreliable_source_sig(sig: str) -> bool:
    s = (sig or "").lower()
    return (
        "@err:" in s
        or "@badjson:" in s
        or s.startswith("missing-source:")
        or s.startswith("unparseable:")
    )


def _apk_belongs_to_app(apk_name: str, app: str, source: str = "") -> bool:
    """True when a manifest APK name is really this app's build output.

    Manifests written before the build-record fix can point at files that came
    with a patch source (e.g. ``hush-unpacker-0.25.0.apk`` recorded as Facebook's
    build) or at raw mirror downloads. Carrying those over would publish them as
    the app's update, so treat them as "no APK recorded" and rebuild instead.
    """
    if not apk_name or not app:
        return False
    prefixes = {f"{app.lower()}-", f"{slug_for(app, source)}-"}
    return (
        any(apk_name.lower().startswith(p) for p in prefixes)
        and extract_version_from_filename(apk_name) != ""
    )


def _recover_apk_from_release(app: str, source: str, arch: str, existing_apks: List[str]) -> str:
    a = (app or "").lower()
    rarch = (arch or "").lower()
    candidates: List[str] = []
    for n in existing_apks:
        nl = (n or "").lower()
        if not nl.endswith(".apk"):
            continue
        if not nl.startswith(f"{a}-{rarch}-"):
            continue
        candidates.append(n)
    candidates.sort()
    return candidates[-1] if candidates else ""


def _is_newer_version(candidate: str, reference: str) -> bool:
    """True if `candidate` is a strictly newer version than `reference`.

    Uses src.utils.normalize_version for the comparison so build-number and
    parenthesised-version conventions match what the build/download code uses.
    Falls back to a plain string inequality if normalization yields nothing,
    and returns False on any parse error (never triggers a rebuild on a guess).
    """
    try:
        cand = provider_utils.normalize_version(candidate)
        ref = provider_utils.normalize_version(reference)
    except Exception:
        return False
    if not cand or not ref:
        return False
    # Pad to equal length so e.g. (4,0,0) vs (4,0,0,1) compare correctly.
    n = max(len(cand), len(ref))
    cand += [0] * (n - len(cand))
    ref += [0] * (n - len(ref))
    return cand > ref




def _extra_patches_of(entry: Optional[dict]) -> List[str]:
    """Extra patch sources the published build of this entry applied."""
    if not entry:
        return []
    if "extra_patches" in entry:
        return [str(x) for x in (entry.get("extra_patches") or []) if str(x).strip()]
    return list(LEGACY_DEV_EXTRA_PATCHES) if CHANNEL == "prerelease" else []


def _published_patch_version(entry: dict) -> str:
    """Patch bundle version of the published APK: recorded in the manifest
    entry by newer publications, otherwise read from its file name."""
    apk = str(entry.get("apk") or "")
    if not apk:
        return ""
    recorded = str(entry.get("patch_version") or "").strip()
    if recorded:
        return recorded
    try:
        return extract_patch_version(apk, entry["app_name"], entry["source"], CHANNEL)
    except Exception:
        return ""


def _sig_patch_version(sig: str) -> str:
    """Version of the patch release a source signature names
    ('owner/repo@v0.11.0-dev.7@...|...'), without the build tools; '' if none."""
    for part in str(sig or "").split(";"):
        if "role:tool" in part:
            continue
        head = part.split("|", 1)[0].split("@")
        if len(head) < 2 or "/" not in head[0] or _TOOL_REPO.search(head[0].strip()):
            continue
        version = head[1].strip().lstrip("vV")
        if version and version[0].isdigit():
            return version
    return ""


def _pair_remembered_failed(app: str, source: str, app_version: str, patch_version: str,
                            tool: str) -> bool:
    """failed-pairs.json already says this pair does not patch (with this tool)."""
    try:
        from src import failed_pairs
        memory = failed_pairs.load()
        for item in memory.get(failed_pairs._key(app, source, CHANNEL), []):
            if (str(item.get("app_version")) == app_version
                    and str(item.get("patch_version")).lstrip("vV") == patch_version
                    and failed_pairs._same_tool(item, tool)):
                return True
    except Exception as e:
        logging.warning(f"Could not read failed-pairs.json: {e}")
    return False


_TOOL_REPO = re.compile(r"(^|[-/])(cli|desktop|manager)$", re.I)


def _patch_repos(sig: str) -> set:
    """Patch repositories named in a source signature ('user/repo', 'gitlab:x/y'...),
    without the build tools."""
    repos = set()
    for part in str(sig or "").split(";"):
        if "role:tool" in part:
            continue
        head = part.split("@", 1)[0].strip().lower()
        if "/" in head and not _TOOL_REPO.search(head):
            repos.add(head)
    return repos


def patch_source_switched(entry: dict) -> bool:
    """True when the pair now takes its patches from another source or other
    repositories than the published build did. Patch version numbers of
    different authors cannot be compared, so the release floor then keeps only
    the app version."""
    if entry.get("source_switched_from"):
        return True
    old = _patch_repos(entry.get("source_sig", ""))
    new = _patch_repos(entry.get("pending_source_sig", ""))
    return bool(old and new and not (old & new))


def _published_tool_version(entry: dict) -> str:
    """'name@version' of the build tool the published APK was built with.

    Read from the manifest's source signature, whose tool part looks like
    'MorpheApp/morphe-desktop@v2.6.3@<dates>|<asset>|sha:...|role:tool'.
    """
    for part in str(entry.get("source_sig") or "").split(";"):
        if not part.endswith("role:tool"):
            continue
        head = part.split("|", 1)[0].split("@")
        if len(head) < 2 or "/" not in head[0]:
            continue
        name = release_floor.canonical_tool_name(head[0].rsplit("/", 1)[1])
        version = head[1].lstrip("vV")
        if name and version and version[0].isdigit():
            return f"{name}@{version}"
    return ""


# Why each rebuilt app was queued, by "<app>|<source>|<channel>" (for the
# build failure journal, src/build_failures.py). Both planner runs of one
# workflow (auto, then dev) add to the same file.
PLAN_REASONS_FILE = Path("plan_reasons.json")
plan_reasons: Dict[str, List[str]] = {}


def write_plan_reasons() -> None:
    try:
        existing = json.loads(PLAN_REASONS_FILE.read_text(encoding="utf-8"))
        if not isinstance(existing, dict):
            existing = {}
    except Exception:
        existing = {}
    existing.update(plan_reasons)
    PLAN_REASONS_FILE.write_text(json.dumps(existing, ensure_ascii=False, indent=2),
                                 encoding="utf-8")


def plan_incremental(full_matrix: List[dict], old_manifest: Optional[dict],
                     existing_apks: List[str]) -> Tuple[List[dict], List[str], dict]:
    """Decide which entries need rebuilding.
    Returns (build_matrix, carry_over_apks, new_manifest_entries)."""
    old_entries = (old_manifest or {}).get("entries", {}) if isinstance(old_manifest, dict) else {}
    existing_apk_set = set(existing_apks)

    build_matrix: List[dict] = []
    carry_over: List[str] = []
    new_entries: dict = {}

    for entry in full_matrix:
        app = entry["app_name"]
        src = entry["source"]
        arch = entry["arch"]
        mkey = make_manifest_key(app, src, arch)

        cur_app_ver = load_app_config_version(app)            # '' if 'latest'
        cur_src_sig = get_source_signature(src)
        old = old_entries.get(mkey)
        old_src_sig = (old or {}).get("source_sig", "")
        if old and old_src_sig and _is_unreliable_source_sig(cur_src_sig):
            cur_src_sig = old_src_sig
        carried_apk = (old or {}).get("apk", "")
        if carried_apk and not _apk_belongs_to_app(carried_apk, app, src):
            logging.warning(
                f"  {app}/{src}: ignoring manifest APK {carried_apk!r}; it is not "
                f"a build output of {app}"
            )
            carried_apk = ""
        # built_version is the version actually shipped in the carried APK
        # (populated post-build by record_build.py and the dedicated release publisher). Carry
        # it forward so we can compare it against the store's newest version.
        old_built_ver = (old or {}).get("built_version", "")
        if old:
            if not carried_apk or carried_apk not in existing_apk_set:
                recovered = _recover_apk_from_release(app, src, arch, existing_apks)
                if recovered:
                    carried_apk = recovered
                    # Recovered filename carries its own version; re-derive it
                    # rather than trusting the (possibly stale) stored value.
                    old_built_ver = extract_version_from_filename(recovered, app, src)

        if not old_built_ver and carried_apk:
            old_built_ver = extract_version_from_filename(carried_apk, app, src)

        new_entries[mkey] = {
            "app_name": app,
            "source": src,
            "arch": arch,
            "config_version": cur_app_ver,
            # source_sig is set below AFTER the rebuild decision.
            "source_sig": "",
            # apk filename is filled in *after* build by the workflow; for now
            # carry over whatever the old manifest had so we know what to keep.
            "apk": carried_apk,
            # Persisted in the dedicated manifest after a successful build: how the
            # builder chose the version (store "latest" for version-agnostic
            # patches, or a patch-declared version). Carried forward so the
            # planner keeps applying the right rebuild rule.
            "version_agnostic": bool((old or {}).get("version_agnostic", False)),
            "version_mode": (old or {}).get("version_mode", ""),
            # Preserved verbatim; refreshed by the merge step after each build.
            "built_version": old_built_ver,
            # Carry the verified Package ID forward for unchanged APKs.
            "package_id": (old or {}).get("package_id", ""),
            # Actual versionCode of the published APK; used to detect when a
            # patch bundle targets a different rollout build of the same version.
            "built_version_code": (old or {}).get("built_version_code"),
            "pending_app_version": (old or {}).get("pending_app_version", ""),
            # Patch version of the carried APK, when the manifest recorded it.
            **({"patch_version": old["patch_version"]}
               if old and old.get("patch_version") and old.get("apk") == carried_apk else {}),
            "extra_patches": _extra_patches_of(old),
        }

        reasons: List[str] = []
        if UPDATER_MODE not in {"auto", "install", "remove"}:
            raise ValueError(
                f"Unsupported UPDATER_MODE={_UPDATER_MODE_RAW!r}; use auto, install or remove"
            )
        if UPDATER_MODE in {"install", "remove"}:
            # Install must be present on every published architecture. Remove
            # rebuilds the app/source pair if updater exists on any architecture.
            expected_arches = {
                str(item["arch"]).lower()
                for item in full_matrix
                if item["app_name"].lower() == app.lower()
                and item["source"].lower() == src.lower()
            }
            published_rows = {
                str(value.get("arch", "universal")).lower(): value
                for value in old_entries.values()
                if str(value.get("app_name", "")).lower() == app.lower()
                and str(value.get("source", "")).lower() == src.lower()
            }
            updater_arches = {
                arch for arch, row in published_rows.items()
                if "updater" in {
                    str(name).strip().lower()
                    for name in _extra_patches_of(row)
                }
            }
            if UPDATER_MODE == "install":
                updater_complete = (
                    bool(expected_arches)
                    and set(published_rows) == expected_arches
                    and expected_arches.issubset(updater_arches)
                )
                if not updater_complete:
                    reasons.append("updater-missing")
            elif updater_arches:
                reasons.append("updater-present")
        if (app, src) in CHANNEL_MIGRATIONS:
            reasons.append("channel-migration")
        if FORCE_FULL:
            reasons.append("force-rebuild")
        if not old:
            reasons.append("new-entry")
        else:
            if old.get("config_version", "") != cur_app_ver:
                reasons.append(f"app-version: {old.get('config_version','')!r}->{cur_app_ver!r}")
            if old.get("source_sig", "") != cur_src_sig:
                reasons.append("patch-source-updated")
            if not old.get("built_version", ""):
                reasons.append("legacy-manifest-missing-built-version")
            # The published APK has older patches than the release the source
            # points at (e.g. a release that also carried an older bundle and
            # the build took the wrong file). Retry unless that pair is known
            # not to patch.
            sig_patch = _sig_patch_version(cur_src_sig)
            published_patch = _published_patch_version(old)
            if (sig_patch and published_patch
                    and release_floor.compare_patch_versions(published_patch, sig_patch) == -1
                    and not _pair_remembered_failed(
                        app, src, old.get("built_version", ""), sig_patch,
                        _published_tool_version({"source_sig": cur_src_sig}))):
                reasons.append(f"patches-behind-release: {published_patch} < {sig_patch}")
            # The last build fell back to an older compatible version because
            # the newest was not downloadable yet: retry until it ships.
            pending_ver = (old.get("pending_app_version") or "").strip()
            if pending_ver and _is_newer_version(pending_ver, old.get("built_version", "")):
                reasons.append(f"newer-compatible-version-pending: {pending_ver}")
            # Package IDs must be read from the actual final APK. Legacy
            # manifests predate this field, so rebuild each affected app once
            # to bootstrap trustworthy IDs instead of falling back to guesses.
            if not (old.get("package_id") or "").strip():
                reasons.append("manifest-missing-package-id")
            # New app version detection for apps pinned to "latest" (no pinned
            # config version). When config_version is empty, the config_version
            # compare above can never fire.
            #
            # We ONLY flag a rebuild when the patches-list asset provides a
            # concrete recommended version that is strictly newer than what was
            # previously built.  This mirrors the builder's `list-versions`
            # selection so the planner can only ever flag a rebuild whose result
            # would actually differ from the APK already shipped.
            #
            # IMPORTANT: If the recommended probe returns empty (which happens
            # for ALL Morphe-ecosystem sources — they publish .mpp binaries, not
            # .json patch-lists), we do NOT fall back to the store's latest
            # version.  The store's latest is NOT what the builder ships; the
            # builder ships whatever `java -jar cli list-versions` recommends,
            # which is embedded in the .mpp and cannot be read without the CLI.
            # Falling back to the store's latest caused every app to be
            # needlessly rebuilt every day (e.g. store says YouTube 21.x,
            # builder ships 20.51.x, planner sees 21 > 20 → rebuild → builder
            # builds 20.51 again → infinite loop).
            #
            # When the patch repo publishes a genuinely new release that adds
            # support for a newer app version, the SOURCE SIGNATURE changes
            # (line 850-851 above), which already triggers the rebuild.
            if not cur_app_ver and old_built_ver:
                target_ver = fetch_recommended_version(app, src)
                if target_ver and _is_newer_version(target_ver, old_built_ver):
                    reasons.append(
                        f"new-version: built {old_built_ver!r} -> patch {target_ver!r}"
                    )
                elif not target_ver:
                    logging.debug(
                        f"  {app}/{src}: no patches-list JSON available; "
                        f"relying on source-signature for rebuild detection"
                    )

            # Version-agnostic patches: the builder shipped the store's newest
            # version, so a new app release (no patch change) must trigger a
            # rebuild. Only entries that were actually built that way are
            # compared, which prevents version-pinned apps from rebuilding on
            # every store bump (the loop the old unconditional fallback caused).
            if (not cur_app_ver and old_built_ver
                    and (old or {}).get("version_agnostic")):
                store_latest = fetch_latest_app_version(app)
                if store_latest and _is_newer_version(store_latest, old_built_ver):
                    reasons.append(
                        f"app-updated: built {old_built_ver!r} -> store {store_latest!r}"
                    )
            old_apk = carried_apk
            if old_apk and old_apk not in existing_apk_set:
                # Asset-links API is unreliable (returns 0 even when files exist
                # in the package registry). If the manifest has a record of this
                # APK being built, trust the manifest and don't force a rebuild.
                # The file exists in the package registry; the API is just broken.
                logging.debug(
                    f"  {app}/{src}: manifest shows {old_apk} was built; "
                    f"skipping rebuild despite missing asset link (API unreliable)"
                )
                # Don't add to reasons - trust the manifest
            if not old_apk:
                reasons.append("no-apk-recorded")

        if reasons:
            logging.info(f"  REBUILD {app}/{src}/{arch}: {'; '.join(reasons)}")
            plan_reasons[f"{app}|{src}|{CHANNEL}"] = reasons
            build_matrix.append(entry)
            # IMPORTANT: for rebuild entries, keep the OLD source_sig in the
            # manifest. Store the current (new) sig in 'pending_source_sig'.
            # dedicated release publisher will promote it to 'source_sig' only after a
            # successful build writes a build record. This prevents a failed
            # build from "consuming" the signature change: if the build fails
            # the next planner run will still see old_sig != cur_sig and retry.
            new_entries[mkey]["source_sig"] = old_src_sig
            new_entries[mkey]["pending_source_sig"] = cur_src_sig
        else:
            # Carry-over: nothing changed, safe to write the current signature.
            new_entries[mkey]["source_sig"] = cur_src_sig
            old_apk = carried_apk
            # Asset-links API is broken (returns 0). Trust the manifest:
            # if it has an APK record, carry it over.
            if old_apk:
                carry_over.append(old_apk)
                logging.info(f"  carry  {app}/{src}/{arch}: {old_apk}")
            else:
                # Defensive: if we can't carry it, we must rebuild.
                logging.info(f"  REBUILD {app}/{src}/{arch}: no carry-over apk")
                build_matrix.append(entry)
                new_entries[mkey]["source_sig"] = old_src_sig
                new_entries[mkey]["pending_source_sig"] = cur_src_sig

    # The build job in src/__main__.py builds ALL arches for an (app, source) in
    # one matrix run (it iterates arches from arch-config.json itself). To avoid
    # duplicate work and to keep the workflow contract unchanged, we deduplicate
    # the build matrix on (app, source) -- if ANY arch needs rebuild, the whole
    # (app, source) gets rebuilt and the resulting APKs replace those arches in
    # the carry-over set.
    deduped: List[dict] = []
    seen_pairs = set()
    for e in build_matrix:
        pair = (e["app_name"], e["source"])
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        # Strip 'arch' from the matrix entry to match the original schema that
        # the existing build-apps job expects.
        # built_version: what the current release ships, so the builder can
        # fall back to an older compatible version only if it is still newer.
        published = ""
        published_patch = ""
        published_tool = ""
        extras: List[str] = []
        published_version_codes: Dict[str, int] = {}
        for ent in new_entries.values():
            if (ent.get("app_name"), ent.get("source")) == pair and ent.get("built_version"):
                published = ent["built_version"]
                published_patch = _published_patch_version(ent)
                published_tool = _published_tool_version(ent)
                if published_patch and patch_source_switched(ent):
                    logging.info(f"  {pair[0]}/{pair[1]}: patch source changed; the floor keeps "
                                 f"app {published}, not patches {published_patch}")
                    plan_reasons.setdefault(f"{pair[0]}|{pair[1]}|{CHANNEL}", []).append("patch-source-switched")
                    published_patch = ""
                extras = ent.get("extra_patches") or []
            if (ent.get("app_name"), ent.get("source")) == pair:
                code = ent.get("built_version_code")
                if isinstance(code, int) and code > 0:
                    published_version_codes[str(ent.get("arch") or "universal")] = code
        deduped.append({"app_name": e["app_name"], "source": e["source"],
                        "channel": CHANNEL,
                        "built_version": published,
                        # The builder never goes below this pair, and builds
                        # the very same pair again only when forced.
                        "built_patch_version": published_patch,
                        # A newer build tool also allows the same pair again.
                        "built_tool_version": published_tool,
                        "built_version_codes": published_version_codes,
                        "extra_patches": ",".join(extras)})

    # Drop carry-overs whose (app, source) is being rebuilt -- the rebuild will
    # produce fresh APKs for ALL arches of that pair, so the old ones are stale.
    rebuilding_pairs = seen_pairs
    filtered_carry: List[str] = []
    for apk in carry_over:
        # Determine the (app, source) of this APK by looking up the manifest entry.
        owner_pair = None
        for ekey, eval_ in new_entries.items():
            if eval_.get("apk") == apk:
                owner_pair = (eval_["app_name"], eval_["source"])
                break
        if owner_pair is None or owner_pair not in rebuilding_pairs:
            filtered_carry.append(apk)
        else:
            logging.info(f"  drop carry {apk}: its (app,source) is rebuilding")

    # Carry over old manifest entries for apps no longer in patch-config
    # (temporarily excluded). Their APKs remain in the release; don't drop them.
    # For an app/source pair that is still active, however, old architecture
    # rows no longer present in the current matrix are obsolete and must not
    # retain stale Package IDs or APK references.
    active_pairs = {(e["app_name"], e["source"]) for e in full_matrix}
    for mkey, old_entry in old_entries.items():
        if mkey not in new_entries:
            old_pair = (
                str(old_entry.get("app_name", "")),
                str(old_entry.get("source", "")),
            )
            if old_pair in active_pairs:
                logging.info(
                    f"  drop obsolete architecture manifest entry {mkey}"
                )
                continue
            new_entries[mkey] = old_entry
            if old_entry.get('apk'):
                filtered_carry.append(old_entry['apk'])

    return deduped, filtered_carry, new_entries


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def emit_full_rebuild(reason: str, matrix: Optional[List[dict]] = None) -> None:
    """Seed the manifest with a deliberate first full rebuild when no prior manifest exists."""
    logging.warning(f"Falling back to FULL rebuild: {reason}")
    full = [dict(e, built_version="", built_patch_version="",
                 built_tool_version="", extra_patches="")
            for e in (build_full_matrix() if matrix is None else matrix)]
    Path("build_matrix.json").write_text(json.dumps(full), encoding="utf-8")
    Path("carry_over.json").write_text(json.dumps([]), encoding="utf-8")
    for e in full:
        plan_reasons[f"{e['app_name']}|{e['source']}|{CHANNEL}"] = [f"full-rebuild: {reason}"]
    write_plan_reasons()
    # Seed the manifest with planner metadata even on the first migration
    # run. The dedicated publisher promotes pending_source_sig only after the
    # corresponding APK build record is present and published successfully.
    seeded_entries = {}
    for item in full:
        app = item["app_name"]
        source = item["source"]
        arch = item["arch"]
        key = make_manifest_key(app, source, arch)
        seeded_entries[key] = {
            "app_name": app,
            "source": source,
            "arch": arch,
            "config_version": load_app_config_version(app),
            "source_sig": "",
            "pending_source_sig": get_source_signature(source),
            "apk": "",
            "built_version": "",
            "version_agnostic": False,
            "version_mode": "",
            "package_id": "",
        }
    Path("new_manifest.json").write_text(
        json.dumps({"entries": seeded_entries}, indent=2), encoding="utf-8")
    write_gh_output("build_matrix", json.dumps(full))
    write_gh_output("has_updates", "true" if full else "false")
    write_gh_output("update_count", str(len(full)))
    write_gh_output("total_count", str(len(full)))
    write_gh_output("carry_count", "0")
    write_gh_output("incremental", "false")


def main() -> int:
    try:
        if UPDATER_MODE not in {"auto", "install", "remove"}:
            raise ValueError(
                f"Unsupported UPDATER_MODE={_UPDATER_MODE_RAW!r}; use auto, install or remove"
            )
        full = build_full_matrix()
        logging.info(f"Full matrix: {len(full)} (app, source, arch) entries")

        # Read the published state even when forced: the builder needs the
        # published pair as its floor (never older, same pair only when forced).
        old_manifest, existing_apks = fetch_dedicated_release_state()
        if FORCE_FULL:
            logging.info("FORCE_FULL_REBUILD=true -> rebuilding everything")
        if UNPUBLISHED_PAIRS:
            full = [e for e in full
                    if (e["app_name"].lower(), e["source"].lower()) not in UNPUBLISHED_PAIRS]

        logging.info(f"Existing release has {len(existing_apks)} APK assets")

        if old_manifest is None:
            # No manifest yet -> first incremental run; rebuild everything once
            # to populate it. (Future runs will be incremental.)
            emit_full_rebuild("no manifest in existing release (first incremental run)", full)
            return 0

        build_mx, carry_over, new_entries = plan_incremental(
            full, old_manifest, existing_apks)

        Path("build_matrix.json").write_text(json.dumps(build_mx), encoding="utf-8")
        Path("carry_over.json").write_text(json.dumps(carry_over), encoding="utf-8")
        Path("new_manifest.json").write_text(
            json.dumps({"entries": new_entries}, indent=2), encoding="utf-8")
        write_plan_reasons()

        write_gh_output("build_matrix", json.dumps(build_mx))
        write_gh_output("has_updates", "true" if build_mx else "false")
        write_gh_output("update_count", str(len(build_mx)))
        write_gh_output("total_count", str(len(full)))
        write_gh_output("carry_count", str(len(carry_over)))
        write_gh_output("incremental", "true")

        logging.info("=" * 60)
        logging.info(f"  Total entries:     {len(full)}")
        logging.info(f"  Need rebuild:      {len(build_mx)}")
        logging.info(f"  Carry over:        {len(carry_over)}")
        logging.info("=" * 60)

        return 0

    except Exception as e:
        logging.error(f"check_app_updates failed: {e}")
        traceback.print_exc()
        logging.error(
            "Planning failed; refusing to start a full rebuild with an incomplete or unreliable plan."
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
