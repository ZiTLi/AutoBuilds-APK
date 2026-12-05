#!/usr/bin/env python3
"""Merge the failed attempts reported by build jobs into build-failures.json.

Usage: merge_build_failures.py <dir with build_failures json files> [plan_reasons.json]
Writes build-failures.json only when it changes (see src/build_failures.py).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import build_failures  # noqa: E402


def main() -> int:
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else build_failures.NEW_DIR
    reasons: dict = {}
    if len(sys.argv) > 2:
        try:
            loaded = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            reasons = loaded if isinstance(loaded, dict) else {}
        except Exception:
            reasons = {}
    new: list = []
    for path in sorted(folder.rglob("*.json")) if folder.is_dir() else []:
        new.extend(build_failures.load(path))
    journal = build_failures.load()
    merged = build_failures.merge(journal, new, reasons)
    if merged == journal:
        print("build-failures.json unchanged")
        return 0
    build_failures.JOURNAL_FILE.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"build-failures.json updated ({len(new)} reported in this run)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
