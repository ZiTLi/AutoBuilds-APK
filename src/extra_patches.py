"""Optional second patch pass: apply extra patch bundles on top of the main one.

An app is patched with its own source first, exactly as before. When extra
sources are configured for it, each of them then patches the result in turn,
with the CLI of that extra source (so a Morphe .mpp can be applied on top of a
ReVanced build, and the other way round). Nothing changes for apps without
extra sources.

They are applied only when ``EXTRA_PATCH_SOURCES`` lists them (comma-separated
source names, e.g. ``updater``). The Manual Patch and Update workflow sets it
from its "updater" switch; the daily automatic build does not use it.

An extra source is an ordinary ``sources/<name>.json``. Its first element may
also say which patches to enable and with which options; ``{app}``,
``{source}``, ``{slug}``, ``{arch}`` and ``{channel}`` are replaced in option values::

    {"name": "updater",
     "enable": ["AutoBuilds updater"],
     "options": {"AutoBuilds updater": {"updateUrl": "https://.../{slug}.json"}}}

``patches/<app>-<extra>.txt`` (same +/- format as the main pass) is honoured
too. A failed extra pass is logged and the build keeps the main-patched APK,
unless ``EXTRA_PATCHES_STRICT=1``.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

from src import downloader, utils
from src.extra_config import configured_extra_sources

# What the last apply_extra_patches() call applied, for the release notes and
# the site: [{"source", "patches", "version"}] (src/__main__.py records it).
last_applied: list[dict] = []


def _bundle_version(patches: Path) -> str:
    """'autobuilds-updater-patches-1.6.0.mpp' -> '1.6.0'."""
    import re

    match = re.search(r"-v?(\d+(?:\.\d+)+(?:-[A-Za-z]+(?:\.\d+)*)?)\.(?:mpp|rvp|jar)$", patches.name)
    return match.group(1) if match else ""

def _source_header(extra: str) -> dict:
    path = utils.find_config_file(Path("sources"), extra)
    if path is None:
        raise FileNotFoundError(f"Extra patch source not found: sources/{extra}.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return data[0]
    if isinstance(data, dict):
        return data
    return {}


def option_values(app_name: str, source: str, arch: str, channel: str) -> dict:
    """Values for {app}, {source}, {arch}, {channel} in patch options. Feed files
    and pages are always lowercase (docs/feed/<app>-<source>.json), while
    patch-config may spell a source with capitals ("Hoo")."""
    from src.channel import slug_for
    return {"app": app_name.lower(), "source": source.lower(), "slug": slug_for(app_name, source),
            "arch": arch, "channel": channel}


def _fill(value: str, values: dict) -> str:
    for key, replacement in values.items():
        value = value.replace("{" + key + "}", replacement)
    return value


def _selection_args(header: dict, app_name: str, extra: str, values: dict) -> list[str]:
    """-e/-d/-O arguments from the source header and patches/<app>-<extra>.txt."""
    args: list[str] = []
    enabled: set[str] = set()
    options = header.get("options") or {}

    txt = Path("patches") / f"{app_name}-{extra}.txt"
    if txt.exists():
        for line in txt.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("-"):
                args += ["-d", line[1:].strip()]
            elif line.startswith("+"):
                name = line[1:].strip()
                opts: list[str] = []
                if "{" in name and name.endswith("}"):
                    name, raw = name.split("{", 1)
                    name = name.strip()
                    opts = [f"-O{o.strip()}" for o in raw.rstrip("}").split(",") if o.strip()]
                enabled.add(name.lower())
                args += ["-e", name, *opts]

    for name in header.get("enable") or []:
        if name.lower() in enabled:
            continue
        patch_options = options.get(name) or {}
        args += ["-e", name] + [
            f"-O{key}={_fill(str(value), values)}" for key, value in patch_options.items()
        ]
    return args


def _tools(files: list[Path]) -> tuple[str, Path | None, Path | None]:
    mpp = utils.find_file(files, suffix=".mpp")
    if mpp:
        cli = (utils.find_file(files, contains="morphe-cli", suffix=".jar", exclude=["dev"])
               or utils.find_file(files, contains="morphe", suffix=".jar"))
        return "morphe", cli, mpp
    cli = utils.find_file(files, contains="revanced-cli", suffix=".jar")
    patches = (utils.find_file(files, contains="patches", suffix=".rvp")
               or utils.find_file(files, contains="patches", suffix=".jar"))
    return "revanced", cli, patches


def _apply_one(apk: Path, app_name: str, source: str, extra: str, arch: str, channel: str) -> dict:
    header = _source_header(extra)
    # The extra download must not replace what the release notes say about the main patches.
    saved_metadata = downloader.get_patch_metadata()
    try:
        files, _ = downloader.download_required(extra)
    finally:
        downloader._last_patch_metadata = saved_metadata

    kind, cli, patches = _tools(files)
    if not cli or not patches:
        raise RuntimeError(f"Extra source {extra}: CLI or patches not found in {[f.name for f in files]}")
    logging.info(f"➕ Extra patches '{extra}': {patches.name} with {cli.name}")

    values = option_values(app_name, source, arch, channel)
    selection = _selection_args(header, app_name, extra, values)
    out = apk.with_name(apk.stem + f".{extra}.apk")
    out.unlink(missing_ok=True)

    if kind == "revanced" and utils.is_revanced_cli_v6_or_newer(cli.name.lower()):
        patch_args = ["-p", str(patches), "-b"]
    else:
        patch_args = ["--patches", str(patches)]
    command = ["java", "-jar", str(cli), "patch", *patch_args, "--out", str(out), str(apk), *selection]
    output = utils.run_process(command, capture=True, stream=True)
    if not out.is_file() or out.stat().st_size == 0:
        raise RuntimeError(f"Extra source {extra} produced no APK")

    shutil.move(str(out), str(apk))
    # The CLI keeps its own temporary files next to the output.
    shutil.rmtree(apk.with_name(apk.stem + f".{extra}-temporary-files"), ignore_errors=True)
    logging.info(f"✅ Extra patches '{extra}' applied")
    from src import applied_patches

    names = applied_patches.parse(output) or [n for n in header.get("enable") or []]
    return {"source": extra, "patches": names, "version": _bundle_version(patches)}


def updater_version(details) -> str:
    """Bundle version of the in-app updater among extra patch details, or ""."""
    for item in details or []:
        if isinstance(item, dict) and item.get("source") == "updater":
            return str(item.get("version") or "")
    return ""


def apply_extra_patches(apk: Path, app_name: str, source: str, arch: str, channel: str) -> list[str]:
    """Patch ``apk`` in place with every configured extra source. Returns the ones applied."""
    last_applied.clear()
    extras = configured_extra_sources(app_name, source)
    if not extras:
        return []
    strict = os.environ.get("EXTRA_PATCHES_STRICT", "").strip().lower() in {"1", "true", "yes"}
    applied: list[str] = []
    for extra in extras:
        try:
            last_applied.append(_apply_one(Path(apk), app_name, source, extra, arch, channel))
            applied.append(extra)
        except Exception as error:
            if strict:
                raise
            logging.error(
                f"❌ Extra patches '{extra}' failed for {app_name}/{source}: {error}. "
                "Keeping the APK patched with the main source only "
                "(set EXTRA_PATCHES_STRICT=1 to fail the build instead)."
            )
    return applied
