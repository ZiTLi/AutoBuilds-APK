"""Which extra patch sources a build applies (see src/extra_patches.py).

Only the ``EXTRA_PATCH_SOURCES`` environment variable turns them on. The
manual workflow sets it from its updater switch; the automatic workflow restores
the exact extra-patch set recorded in the published manifest and may add the
updater in its dedicated "Наш апдейтер" mode.
"""
from __future__ import annotations

import os

OFF_VALUES = {"", "none", "off", "false", "0", "no"}


def _normalize(values: str) -> list[str]:
    result: list[str] = []
    for value in values.split(","):
        name = value.strip()
        if name and name.lower() not in {r.lower() for r in result}:
            result.append(name)
    return result


def configured_extra_sources(app_name: str, source: str) -> list[str]:
    """Names of the extra sources to apply after the main source, possibly empty."""
    env = (os.environ.get("EXTRA_PATCH_SOURCES") or "").strip()
    if env.lower() in OFF_VALUES:
        return []
    return [extra for extra in _normalize(env) if extra.lower() != source.lower()]
