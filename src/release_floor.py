"""Which (app version, patch version) pairs an automatic build may publish.

The daily build looks for something new: a newer app version, a newer patch
release, or both. It never publishes a pair older than the current release,
and it publishes the very same pair again only when forced.

``RELEASE_POLICY`` turns the rules on:

- unset or empty: no rules (the Manual Patch and Update workflow; whoever runs
  it picks the version on purpose);
- ``auto``: the published pair is the floor. App versions below the published
  one and patch releases below the published one are never tried, and the
  published pair itself is skipped (the app is left as it is until tomorrow);
- ``force``: the same floor, but the published pair itself may be published
  again.

A newer build tool (morphe-cli / morphe-desktop / revanced-cli, which carry the
patcher) also allows the published pair again under ``auto``: the tool's bug
fixes reach the app without a new app or patch release. The published tool is
``PREVIOUS_TOOL_VERSION`` (``name@version``, from the release's manifest).

The published pair comes from ``PREVIOUS_BUILT_VERSION`` (app) and
``PREVIOUS_PATCH_VERSION`` (patch bundle), which the planner puts in the build
matrix. An unknown published app version means there is no floor.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace

from src import utils

POLICIES = {"", "auto", "force"}


def compare_app_versions(a: str, b: str) -> int | None:
    """-1/0/1 like cmp(); None when either version cannot be parsed."""
    try:
        x = utils.normalize_version(a or "")
        y = utils.normalize_version(b or "")
    except Exception:
        return None
    if not (a or "").strip() or not (b or "").strip() or not x or not y:
        return None
    n = max(len(x), len(y))
    x = x + [0] * (n - len(x))
    y = y + [0] * (n - len(y))
    return (x > y) - (x < y)


_PATCH_RE = re.compile(r"^v?(\d+(?:\.\d+)*)(?:[-.+]?([A-Za-z][\w.-]*))?$")


def _patch_key(version: str):
    match = _PATCH_RE.match((version or "").strip())
    if not match:
        return None
    base = [int(p) for p in match.group(1).split(".")]
    pre = match.group(2) or ""
    pre_nums = [int(n) for n in re.findall(r"\d+", pre)]
    # A final release sorts above every pre-release of the same base
    # (1.20.0 > 1.20.0-dev.9 > 1.20.0-dev.3).
    return base, (0 if pre else 1), pre_nums


def compare_patch_versions(a: str, b: str) -> int | None:
    """-1/0/1 for patch bundle versions such as 1.59.0 or 1.20.0-dev.3."""
    ka, kb = _patch_key(a), _patch_key(b)
    if ka is None or kb is None:
        return None
    n = max(len(ka[0]), len(kb[0]))
    base_a = ka[0] + [0] * (n - len(ka[0]))
    base_b = kb[0] + [0] * (n - len(kb[0]))
    x = (base_a, ka[1], ka[2])
    y = (base_b, kb[1], kb[2])
    return (x > y) - (x < y)


@dataclass(frozen=True)
class ReleaseFloor:
    app_version: str
    patch_version: str
    force: bool
    # The build tool is newer than the one the published pair was built with.
    tool_upgraded: bool = False

    def patch_allowed(self, patch_version: str) -> bool:
        """False only for a patch release provably older than the published one."""
        if not self.app_version:
            return True
        cmp = compare_patch_versions(patch_version, self.patch_version)
        return cmp is None or cmp >= 0

    def pair_allowed(
        self,
        app_version: str,
        patch_version: str,
        candidate_version_code: int | None = None,
        published_version_code: int | None = None,
    ) -> bool:
        if not self.app_version:
            return True
        if not self.patch_allowed(patch_version):
            return False
        app_cmp = compare_app_versions(app_version, self.app_version)
        if app_cmp is None:
            return True
        if app_cmp < 0:
            return False
        if app_cmp > 0:
            return True
        patch_cmp = compare_patch_versions(patch_version, self.patch_version)
        if patch_cmp is None or patch_cmp > 0 or self.force or self.tool_upgraded:
            return True
        # The same version/patch pair may need rebuilding when the patch CLI
        # declares a different APK build (rollout versionCode). Older manifests
        # do not contain built_version_code; allow one migration/rebuild when
        # the expected code is known, then persist it in the new manifest.
        if patch_cmp == 0 and candidate_version_code is not None:
            return published_version_code != candidate_version_code
        return False

    def with_tool(self, tool_file: str) -> "ReleaseFloor":
        """This floor, knowing the build tool file used now."""
        published = (os.environ.get("PREVIOUS_TOOL_VERSION") or "").strip()
        return replace(self, tool_upgraded=tool_is_newer(tool_file, published))

    def describe(self) -> str:
        return f"v{self.app_version or '?'} + patches v{self.patch_version or '?'}"


# One tool under two names: MorpheApp/morphe-cli now ships
# morphe-desktop-<ver>-all.jar. A release manifest names the tool after the
# repo (morphe-cli@2.6.3), a build after the jar (morphe-desktop@2.6.3); left
# apart they never compare, so the report showed a false "not all latest" and
# a newer tool never counted as an upgrade.
TOOL_ALIASES = {"morphe-cli": "morphe-desktop"}


def canonical_tool_name(name: str) -> str:
    name = (name or "").strip().lower()
    return TOOL_ALIASES.get(name, name)


def canonical_tool(tool: str) -> str:
    """'morphe-cli@2.6.3' -> 'morphe-desktop@2.6.3' (also with a space)."""
    tool = (tool or "").strip()
    for sep in ("@", " "):
        if sep in tool:
            name, ver = tool.split(sep, 1)
            return f"{canonical_tool_name(name)}{sep}{ver}"
    return canonical_tool_name(tool)


_TOOL_FILE_RE = re.compile(
    r"^(?P<name>[A-Za-z][\w.-]*?)-v?(?P<ver>\d+(?:\.\d+)+(?:-(?!all\.jar$)[A-Za-z]+(?:\.\d+)*)?)"
    r"(?:-all)?\.jar$"
)


def tool_file_version(tool_file: str) -> str:
    """'morphe-desktop-2.6.3-all.jar' -> 'morphe-desktop@2.6.3'; '' if unknown."""
    match = _TOOL_FILE_RE.match(os.path.basename(tool_file or "").strip())
    if not match:
        return ""
    return f"{match.group('name').lower()}@{match.group('ver')}"


def tool_is_newer(tool_file: str, published: str) -> bool:
    """True only when the same tool is provably newer than the published one."""
    current = tool_file_version(tool_file)
    if not current or "@" not in (published or ""):
        return False
    cur_name, cur_ver = current.split("@", 1)
    pub_name, pub_ver = published.strip().split("@", 1)
    if canonical_tool_name(cur_name) != canonical_tool_name(pub_name):
        return False
    return compare_patch_versions(cur_ver, pub_ver.lstrip("v")) == 1


def current_floor() -> ReleaseFloor | None:
    """The floor for this build, or None when no policy is active."""
    policy = (os.environ.get("RELEASE_POLICY") or "").strip().lower()
    if policy not in POLICIES:
        raise ValueError(f"Unsupported RELEASE_POLICY: {policy!r}")
    if not policy:
        return None
    return ReleaseFloor(
        app_version=(os.environ.get("PREVIOUS_BUILT_VERSION") or "").strip(),
        patch_version=(os.environ.get("PREVIOUS_PATCH_VERSION") or "").strip(),
        force=policy == "force",
    )
