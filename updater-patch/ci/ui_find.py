#!/usr/bin/env python3
"""Print the centre "x y" of the first clickable UI node whose text matches.

usage: ui_find.py dump.xml REGEX [PACKAGE_REGEX]
Exit status 1 when nothing matches.
"""
import re
import sys
import xml.etree.ElementTree as ET


def main() -> int:
    path, text_re = sys.argv[1], re.compile(sys.argv[2], re.I)
    package_re = re.compile(sys.argv[3], re.I) if len(sys.argv) > 3 else None
    try:
        root = ET.parse(path).getroot()
    except Exception:
        return 1
    for node in root.iter("node"):
        text = node.get("text") or node.get("content-desc") or ""
        if not text_re.fullmatch(text.strip()):
            continue
        if package_re and not package_re.search(node.get("package") or ""):
            continue
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds") or "")
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        print((x1 + x2) // 2, (y1 + y2) // 2)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
