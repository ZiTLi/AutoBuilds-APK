#!/usr/bin/env python3
"""Download an app's APKs from its Telegram channel before the build.

Runs in its own job (environment "telegram", branch main only), the ONLY one
that gets the owner's session (TG_SESSION). The build jobs run third-party
patch tools; they get the files as an artifact (telegram-prefetch/<app>/,
read by src/telegram.py) and never see a Telegram secret.

  python scripts/fetch_telegram_apks.py --app plus-messenger
  (--app also takes a display name or a package ID, as Manual Updater's input)
  python scripts/fetch_telegram_apks.py --matrix '<build matrix json>'
  python scripts/fetch_telegram_apks.py --list-apps '<build matrix json>'   # names only, no secrets
  python scripts/fetch_telegram_apks.py --resolve 'Plus Messenger'          # prints the app name

Apps without apps/telegram/<app>.json: nothing to do. Never fails the run: a
problem is a ::warning:: and the build tries the other mirrors.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Same folder as src.CONFIG_DIR. This module must import with the
# standard library only: --resolve and --list-apps run in jobs before any
# "pip install" (importing the src package needs curl_cffi and PyGithub).
CONFIG_DIR = Path("apps") / "telegram"


def resolve_app(identifier: str) -> str | None:
    """App name of an apps/telegram config matching an app name, a display name
    ("Plus Messenger") or a package ID; None when there is none."""
    ident = identifier.strip()
    name = ident.lower().replace(" ", "-")
    if re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name) is None:
        name = ""  # never build a path from free text ("../x")
    if name and (CONFIG_DIR / f"{name}.json").is_file():
        return name
    for path in sorted(CONFIG_DIR.glob("*.json")):
        try:
            if json.loads(path.read_text(encoding="utf-8")).get("package") == ident:
                return path.stem
        except (OSError, ValueError):
            continue
    return None


def matrix_apps(matrix_json: str) -> list[str]:
    """Unique apps of a build matrix (JSON list) that have an apps/telegram config."""
    try:
        items = json.loads(matrix_json or "[]")
    except ValueError:
        return []
    apps = []
    for item in items if isinstance(items, list) else []:
        app = str(item.get("app_name") or "") if isinstance(item, dict) else ""
        if app and app not in apps and (CONFIG_DIR / f"{app}.json").is_file():
            apps.append(app)
    return apps


def matrix_floors(matrix_json: str) -> dict[str, str]:
    """{app: oldest already published app version among its matrix entries}.
    Only versions from that one up can be built (an older one would downgrade
    the release), so older channel files are not downloaded. "" = unknown."""
    try:
        items = json.loads(matrix_json or "[]")
    except ValueError:
        return {}
    floors: dict[str, str] = {}
    for item in items if isinstance(items, list) else []:
        app = str(item.get("app_name") or "") if isinstance(item, dict) else ""
        if not app or not (CONFIG_DIR / f"{app}.json").is_file():
            continue
        built = str(item.get("built_version") or "").strip()
        if app not in floors:
            floors[app] = built
        elif not built or not floors[app]:
            floors[app] = ""
        elif _vkey(built) < _vkey(floors[app]):
            floors[app] = built
    return floors


def _vkey(version: str) -> tuple:
    return tuple(int(p) for p in re.findall(r"\d+", version))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--app")
    group.add_argument("--matrix", help="build matrix JSON: fetch every app that has a config")
    group.add_argument("--list-apps", help="build matrix JSON: print the apps that have a config")
    group.add_argument("--resolve", help="print the app name an identifier resolves to")
    parser.add_argument("--versions", type=int, default=3, help="newest versions to fetch")
    parser.add_argument("--min-version", default="",
                        help="skip versions older than this (the one already published)")
    args = parser.parse_args(argv)
    if args.list_apps is not None:
        print(" ".join(matrix_apps(args.list_apps)))
        return 0
    if args.resolve is not None:
        print(resolve_app(args.resolve) or "")
        return 0
    if args.matrix is not None:
        floors = matrix_floors(args.matrix)
        for app in matrix_apps(args.matrix):
            main(["--app", app, "--versions", str(args.versions),
                  "--min-version", floors.get(app, "")])
        return 0
    app = resolve_app(args.app)
    if app is None:
        print(f"{args.app}: no apps/telegram config; nothing to fetch from Telegram.")
        return 0
    args.app = app
    config_path = CONFIG_DIR / f"{app}.json"
    try:
        from src import telegram  # needs the project's requirements

        config = json.loads(config_path.read_text(encoding="utf-8"))
        saved = telegram.prefetch(args.app, config, max_versions=args.versions,
                                  min_version=args.min_version)
    except Exception as error:
        saved = []
        print(f"::warning::Telegram: fetch failed for {args.app}: {type(error).__name__}")
    if saved:
        print(f"Telegram: fetched {args.app} {', '.join(saved)}")
    else:
        print(f"::warning::Telegram: nothing fetched for {args.app}; the build tries the other mirrors.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
