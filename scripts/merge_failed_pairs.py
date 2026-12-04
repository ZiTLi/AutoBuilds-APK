#!/usr/bin/env python3
"""Merge the failed pairs reported by build jobs into failed-pairs.json.

Usage: merge_failed_pairs.py <dir with failed_pairs json files>
Writes failed-pairs.json only when it changes (see src/failed_pairs.py).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import failed_pairs  # noqa: E402


def main() -> int:
    new: dict = {}
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else failed_pairs.NEW_DIR
    for path in sorted(folder.rglob("*.json")) if folder.is_dir() else []:
        for key, items in failed_pairs.load(path).items():
            new.setdefault(key, []).extend(items or [])
    memory = failed_pairs.load()
    merged = failed_pairs.merge(memory, new)
    if merged == memory:
        print("failed-pairs.json unchanged")
        return 0
    failed_pairs.MEMORY_FILE.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    added = sum(len(v) for v in new.values())
    print(f"failed-pairs.json updated ({added} reported in this run)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
