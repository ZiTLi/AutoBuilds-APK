#!/usr/bin/env python3
"""Download an app's APKs from its Telegram channel before the build.

Its own workflow step, the ONLY one that gets the owner's session (TG_SESSION):
the build step runs third-party patch tools, which could read secrets from
the build's environment. The build then takes the files from
telegram-prefetch/<app>/ (src/telegram.py) with no session.

  python scripts/fetch_telegram_apks.py --app plus-messenger
  (--app also takes a display name or a package ID, as Manual Updater's input)

Apps without apps/telegram/<app>.json: nothing to do. Never fails the run: a
problem is a ::warning:: and the build tries the other mirrors.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import telegram  # noqa: E402


def resolve_app(identifier: str) -> str | None:
    """App name of an apps/telegram config matching an app name, a display name
    ("Plus Messenger") or a package ID; None when there is none."""
    ident = identifier.strip()
    name = ident.lower().replace(" ", "-")
    if (telegram.CONFIG_DIR / f"{name}.json").is_file():
        return name
    for path in sorted(telegram.CONFIG_DIR.glob("*.json")):
        try:
            if json.loads(path.read_text(encoding="utf-8")).get("package") == ident:
                return path.stem
        except (OSError, ValueError):
            continue
    return None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--app", required=True)
    parser.add_argument("--versions", type=int, default=3, help="newest versions to fetch")
    args = parser.parse_args(argv)
    app = resolve_app(args.app)
    if app is None:
        print(f"{args.app}: no apps/telegram config; nothing to fetch from Telegram.")
        return 0
    args.app = app
    config_path = telegram.CONFIG_DIR / f"{app}.json"
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
        saved = telegram.prefetch(args.app, config, max_versions=args.versions)
    except Exception as error:
        saved = []
        print(f"::warning::Telegram: fetch failed for {args.app}: {type(error).__name__}")
    if saved:
        print(f"Telegram: fetched {args.app} {', '.join(saved)} into {telegram.prefetch_dir() / args.app}")
    else:
        print(f"::warning::Telegram: nothing fetched for {args.app}; the build tries the other mirrors.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
