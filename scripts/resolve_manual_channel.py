#!/usr/bin/env python3
"""Resolve the channel for a manual build and persist new apps as Pre-release entries."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import utils

CONFIG = Path("patch-config.json")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", required=True)
    parser.add_argument("--source", required=True)
    args = parser.parse_args()
    app, source = args.app.strip().lower(), args.source.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", app):
        raise ValueError(f"Invalid app name: {app!r}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", source):
        raise ValueError(f"Invalid source name: {source!r}")
    if utils.find_config_file(Path("sources"), source) is None:
        raise FileNotFoundError(f"Source configuration not found: sources/{source}.json")
    if not any(utils.find_config_file(Path("apps", platform), app) is not None
               for platform in ("apkmirror", "apkpure", "uptodown", "aptoide")):
        raise FileNotFoundError(f"No provider configuration found for {app}")

    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    entries = data.get("patch_list")
    if not isinstance(entries, list):
        raise ValueError("patch-config.json patch_list must be an array")
    matches = [item for item in entries
               if str(item.get("app_name", "")).lower() == app
               and str(item.get("source", "")).lower() == source]
    if len(matches) > 1:
        raise ValueError(f"Duplicate patch-config entry for {app}/{source}")

    changed = False
    if matches:
        item = matches[0]
        auto = item.get("auto", True)
        if not isinstance(auto, bool):
            raise ValueError(f"auto must be boolean for {app}/{source}")
        channel = "auto" if auto else "dev"
    else:
        new = {"app_name": app, "source": source, "auto": False}
        # The public name (Obtainium page, file names) must be unique: a second
        # source of an app already built gets "<app>-<source>".
        from src.channel import entry_slug
        taken = {entry_slug(item) for item in entries}
        if entry_slug(new) in taken:
            new["slug"] = f"{app}-{source}"
        entries.append(new)
        channel = "dev"
        changed = True

    if changed:
        CONFIG.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"channel={channel}\n")
    print(f"Manual target: {app}/{source}; channel={channel}; config_changed={changed}")


if __name__ == "__main__":
    main()
