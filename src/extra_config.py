"""Which extra patch sources an app/source pair uses (see src/extra_patches.py).

Kept free of heavy imports so the update planner can use it too.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

CONFIG = Path("patch-config.json")
OFF_VALUES = {"none", "off", "false", "0", "no"}


def _normalize(values) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = values.split(",")
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"extra_patches must be a list of source names, got {values!r}")
    result: list[str] = []
    for value in values:
        name = str(value).strip()
        if name and name.lower() not in {r.lower() for r in result}:
            result.append(name)
    return result


def configured_extra_sources(app_name: str, source: str, config_path: Path = CONFIG) -> list[str]:
    """Names of the extra sources to apply after the main source, possibly empty."""
    env = os.environ.get("EXTRA_PATCH_SOURCES")
    if env is not None and env.strip():
        if env.strip().lower() in OFF_VALUES:
            return []
        extras = _normalize(env)
    else:
        extras = []
        if config_path.is_file():
            data = json.loads(config_path.read_text(encoding="utf-8"))
            for entry in data.get("patch_list", []):
                if (str(entry.get("app_name", "")).lower() == app_name.lower()
                        and str(entry.get("source", "")).lower() == source.lower()):
                    extras = _normalize(entry.get("extra_patches"))
                    break
    return [extra for extra in extras if extra.lower() != source.lower()]


