#!/usr/bin/env python3
"""Merge the per-app build reports of this run into build-report.json.

Usage: merge_build_report.py <dir with build_report json files> [plan_reasons.json]
       [--publish-failed app|source|channel ...]
Writes build-report.json only when it changes (see src/build_report.py).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import build_report  # noqa: E402


def main(argv: list[str]) -> int:
    failed: set = set()
    if "--publish-failed" in argv:
        i = argv.index("--publish-failed")
        failed = {a for a in argv[i + 1:] if a}
        argv = argv[:i]
    folder = Path(argv[0]) if argv else build_report.NEW_DIR
    reasons: dict = {}
    if len(argv) > 1:
        try:
            loaded = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
            reasons = loaded if isinstance(loaded, dict) else {}
        except Exception:
            reasons = {}
    new = []
    for path in sorted(folder.rglob("*.json")) if folder.is_dir() else []:
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(item, dict):
            new.append(item)
    report = build_report.load()
    merged = build_report.merge(report, new, reasons, failed)
    if merged == report:
        print("build-report.json unchanged")
        return 0
    build_report.REPORT_FILE.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"build-report.json updated ({len(new)} app(s) in this run)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
