#!/usr/bin/env python3
"""Turn emulator results into a Markdown table (for $GITHUB_STEP_SUMMARY)."""
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
apps_file = Path(sys.argv[2]) if len(sys.argv) > 2 else None
rows = {}
apis = set()
for f in sorted(root.rglob("results-api*.jsonl")):
    api = f.stem.replace("results-api", "")
    apis.add(api)
    for line in f.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            rows.setdefault(r["app"], {})[api] = r
apis = sorted(apis, key=int)
meta = {}
skipped = []
if apps_file and apps_file.is_file():
    data = json.loads(apps_file.read_text())
    meta = {a["id"]: a for a in data.get("apps", [])}
    skipped = data.get("skipped", [])
icon = {"passed": "✅", "failed": "❌", "skipped": "➖"}
print("## Updater patch: universality test\n")
print("| App | Covers | " + " | ".join(f"API {a}" for a in apis) + " |")
print("|---|---|" + "---|" * len(apis))
for app, by_api in rows.items():
    m = meta.get(app, {})
    cells = []
    for a in apis:
        r = by_api.get(a)
        cells.append("—" if not r else f"{icon.get(r['status'], r['status'])} {r['detail']}".replace("|", "/"))
    print(f"| {app} ({m.get('release', '')}) | {m.get('covers', '')} | " + " | ".join(cells) + " |")
for s in skipped:
    print(f"| {s['id']} | {s['covers']} | not prepared: {s['error'][:120]} |" + " |" * (len(apis) - 1))
