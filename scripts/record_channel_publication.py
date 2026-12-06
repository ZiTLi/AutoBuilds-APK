#!/usr/bin/env python3
"""Record the channel of the latest successfully published app/source release."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.channel import channel_for_entry, normalize_channel

CONFIG = Path("patch-config.json")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--channel", required=True, help="release or prerelease")
    args = parser.parse_args()
    channel = normalize_channel(args.channel)

    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    matches = [
        item for item in data.get("patch_list", [])
        if str(item.get("app_name", "")).lower() == args.app.lower()
        and str(item.get("source", "")).lower() == args.source.lower()
    ]
    if len(matches) != 1:
        raise ValueError(
            f"Expected exactly one patch-config entry for {args.app}/{args.source}; "
            f"found {len(matches)}"
        )
    item = matches[0]
    configured_channel = channel_for_entry(item)
    if configured_channel != channel:
        raise ValueError(
            f"Refusing to record {channel} publication while {args.app}/{args.source} "
            f"is configured for {configured_channel}"
        )
    if item.get("last_channel") != channel:
        item["last_channel"] = channel
        CONFIG.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(f"Recorded last successful channel: {args.app}/{args.source} -> {channel}")


if __name__ == "__main__":
    main()
