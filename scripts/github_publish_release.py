#!/usr/bin/env python3
"""Publish the rolling APK set to this repository's GitHub 'latest' release.

New APKs and manifest.json are uploaded first. Existing APK assets are kept
when they are still referenced by the merged manifest; stale APK assets are
removed only after the new files have uploaded successfully.
"""
import argparse
import json
import logging
import os
import subprocess
import sys
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Any

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("github-publisher")


def repository_slug() -> str:
    repo = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if not repo or "/" not in repo:
        raise RuntimeError("GITHUB_REPOSITORY is not set (expected owner/repository)")
    return repo


def gh(args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    token = env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("Missing GITHUB_TOKEN/GH_TOKEN")
    env["GH_TOKEN"] = token
    cmd = ["gh", *args]
    result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"GitHub CLI failed ({result.returncode}): {' '.join(cmd)}\n{detail}")
    return result


def release_exists(tag: str, repo: str) -> bool:
    result = gh(["release", "view", tag, "--repo", repo], check=False)
    if result.returncode == 0:
        return True
    detail = (result.stderr or result.stdout).lower()
    if "release not found" in detail or "http 404" in detail or "not found" in detail:
        return False
    raise RuntimeError(
        "Could not check the GitHub Release. This is not a 'release missing' response: "
        + (result.stderr or result.stdout).strip()
    )


def ensure_release(tag: str, repo: str) -> None:
    title = "Автоматически собранные APK"
    notes = (
        "APK-файлы автоматически собираются из настроенных источников патчей.\n\n"
        "Файлы обновляются через GitHub Actions. APK, которые по-прежнему указаны "
        "в manifest.json, сохраняются между инкрементальными сборками."
    )
    if release_exists(tag, repo):
        log.info("Updating existing GitHub Release %r", tag)
        gh(["release", "edit", tag, "--repo", repo, "--title", title, "--notes", notes])
    else:
        log.info("Creating GitHub Release %r", tag)
        gh(["release", "create", tag, "--repo", repo, "--title", title, "--notes", notes])


def list_release_assets(tag: str, repo: str) -> list[str]:
    result = gh(["release", "view", tag, "--repo", repo, "--json", "assets"])
    payload = json.loads(result.stdout)
    return sorted({
        str(asset.get("name") or "")
        for asset in payload.get("assets", [])
        if asset.get("name")
    })


def manifest_apk_names(manifest_path: Path) -> set[str]:
    if not manifest_path.is_file():
        return set()
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Cannot parse {manifest_path}: {exc}") from exc
    entries: Any = payload.get("entries", {})
    if isinstance(entries, dict):
        values = entries.values()
    elif isinstance(entries, list):
        values = entries
    else:
        values = []
    names = set()
    for entry in values:
        if isinstance(entry, dict):
            name = str(entry.get("apk") or "").strip()
            if name.lower().endswith(".apk"):
                names.add(name)
    return names


def update_release_notes(tag: str, repo: str, apk_names: list[str], manifest_path: Path) -> None:
    kyiv = ZoneInfo("Europe/Kyiv")
    now = datetime.now(kyiv).strftime("%Y.%m.%d")
    build_times: dict[str, str] = {}
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = payload.get("entries", {})
        values = entries.values() if isinstance(entries, dict) else entries if isinstance(entries, list) else []
        for entry in values:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("apk") or "").strip()
            stamp = str(entry.get("built_at") or "").strip()
            if name and stamp:
                try:
                    parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                    local_time = parsed.astimezone(kyiv) if parsed.tzinfo else parsed
                    build_times[name] = local_time.strftime("%Y.%m.%d")
                except (ValueError, TypeError):
                    log.warning("Invalid build timestamp for %s: %r", name, stamp)

    except Exception as exc:
        log.warning("Could not read per-APK build timestamps: %s", exc)

    # Older manifest entries may predate built_at. Fall back to each GitHub
    # asset's own updated_at timestamp so existing APKs also get a date.
    try:
        release_data = json.loads(gh(["api", f"repos/{repo}/releases/tags/{tag}"]).stdout)
        for asset in release_data.get("assets", []):
            name = str(asset.get("name") or "").strip()
            stamp = str(asset.get("updated_at") or "").strip()
            if name.lower().endswith(".apk") and name not in build_times and stamp:
                try:
                    parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                    local_time = parsed.astimezone(kyiv) if parsed.tzinfo else parsed
                    build_times[name] = local_time.strftime("%Y.%m.%d")
                except (ValueError, TypeError):
                    log.warning("Invalid GitHub asset timestamp for %s: %r", name, stamp)
    except Exception as exc:
        log.warning("Could not read GitHub asset timestamps: %s", exc)

    lines = [
        "# Автоматически собранные APK",
        "",
        f"Последнее обновление APK (Киев): **{now}**",
        "",
        f"Доступно APK-файлов: **{len(apk_names)}**",
        "",
        "## Скачать",
        "",
    ]
    lines.extend(
        f"- {name} [{build_times[name]}]" if name in build_times else f"- {name} [дата недоступна]"
        for name in sorted(apk_names)
    )
    lines.extend([
        "",
        "---",
        "",
        "Дата рядом с каждым файлом показывает день сборки соответствующего APK (Europe/Kyiv).",
        "Дата выше показывает день последней успешной публикации APK (Europe/Kyiv).",
        "При обновлении файлов GitHub сохраняет первоначальную дату публикации релиза.",
        "Файл `manifest.json` содержит сведения о текущих сборках приложений, источников патчей и архитектур."
    ])
    gh(["release", "edit", tag, "--repo", repo, "--title", "Автоматически собранные APK",
        "--notes", "\n".join(lines)])


def publish(apks_dir: Path, tag: str) -> int:
    repo = repository_slug()
    if not (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        raise RuntimeError("Missing GITHUB_TOKEN/GH_TOKEN")

    apks = sorted(p for p in apks_dir.glob("*.apk") if p.is_file())
    if not apks:
        raise RuntimeError(f"No APK files found in {apks_dir}")

    manifest = apks_dir / "manifest.json"
    upload_files = [*apks]
    if manifest.is_file():
        upload_files.append(manifest)
    else:
        log.warning("manifest.json is missing; existing APK assets will not be pruned")

    # Do not touch existing assets until all new uploads have succeeded.
    ensure_release(tag, repo)
    log.info("Uploading %d APK(s)%s to %s/releases/tag/%s",
             len(apks), " plus manifest.json" if manifest.is_file() else "", repo, tag)
    gh(["release", "upload", tag, "--repo", repo, "--clobber",
        *[str(path) for path in upload_files]])

    uploaded_names = {path.name for path in apks}
    manifest_names = manifest_apk_names(manifest)
    if manifest.is_file():
        # Include files built in this run even if a build-record merge was partial.
        keep_names = manifest_names | uploaded_names
        current_assets = set(list_release_assets(tag, repo))
        stale = sorted(
            name for name in current_assets
            if name.lower().endswith(".apk") and name not in keep_names
        )
        for name in stale:
            log.info("Removing superseded/unreferenced APK asset: %s", name)
            gh(["release", "delete-asset", tag, name, "--repo", repo, "--yes"])

    final_assets = set(list_release_assets(tag, repo))
    missing = uploaded_names - final_assets
    if missing:
        raise RuntimeError(f"GitHub Release is missing newly uploaded APK(s): {sorted(missing)}")
    if manifest.is_file() and "manifest.json" not in final_assets:
        raise RuntimeError("GitHub Release is missing manifest.json after upload")

    final_apks = sorted(name for name in final_assets if name.lower().endswith(".apk"))
    update_release_notes(tag, repo, final_apks, manifest)
    log.info("GitHub Release %r verified: %d APK asset(s)", tag, len(final_apks))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apks-dir", type=Path, default=Path("./release-apks"))
    parser.add_argument("--tag", default="latest")
    args = parser.parse_args()
    try:
        return publish(args.apks_dir, args.tag)
    except Exception as exc:
        log.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
