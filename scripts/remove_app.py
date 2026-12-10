#!/usr/bin/env python3
"""Remove an app (every pair of it, or one app:source pair) from the repository.

Used by the "Remove App" workflow. Edits the files in the working tree and
writes the public names (slugs) of the removed pairs to --slugs-out, one per
line, so the workflow can delete their releases and tags.

Removes:
  * the pairs from patch-config.json and arch-config.json
  * patches/<app>-<source>.txt (for the whole app: for every known source)
  * sources/<source>.json when no remaining pair uses that source
  * apps/*/<app>.json and the site/meta.json entries when no pair of the app is left
  * docs/feed/<slug>.html/.json, obtainium-apps.json, obtainium-status.json
  * failed-pairs.json, build-failures.json and build-report.json entries
With --update-targets also regenerates the Manual Patch dropdown. The workflow
can't: a GITHUB_TOKEN push may not change files in .github/workflows, so the
pair stays in that list until the next regeneration (choosing it fails early).
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.channel import entry_slug  # noqa: E402


def load(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def remove(app: str, source: str = "", root: Path = ROOT, update_targets: bool = False) -> tuple[list[str], list[str]]:
    app = app.strip().lower()
    source = source.strip().lower()
    if not app:
        raise ValueError("app name is required")
    log = []

    def gone(path: Path):
        if path.is_file():
            path.unlink()
            log.append(f"deleted {path.relative_to(root)}")

    def matches(item) -> bool:
        return (str(item.get("app_name", "")).strip().lower() == app
                and (not source or str(item.get("source", "")).strip().lower() == source))

    cfg_path = root / "patch-config.json"
    cfg = load(cfg_path, {"patch_list": []})
    removed = [e for e in cfg["patch_list"] if matches(e)]
    kept = [e for e in cfg["patch_list"] if not matches(e)]
    if not removed:
        raise ValueError(f"{app}{':' + source if source else ''} is not in patch-config.json")
    cfg["patch_list"] = kept
    dump(cfg_path, cfg)
    pairs = [(str(e["app_name"]).strip().lower(), str(e["source"]).strip().lower()) for e in removed]
    slugs = [entry_slug(e) for e in removed]
    log.append("patch-config.json: removed " + ", ".join(f"{a}:{s}" for a, s in pairs))
    app_left = any(str(e.get("app_name", "")).strip().lower() == app for e in kept)
    used_sources = {str(e.get("source", "")).strip().lower() for e in kept}

    arch_path = root / "arch-config.json"
    if arch_path.is_file():
        arch = load(arch_path, [])
        arch_kept = [e for e in arch if not matches(e)]
        if len(arch_kept) != len(arch):
            dump(arch_path, arch_kept)
            log.append(f"arch-config.json: removed {len(arch) - len(arch_kept)} entr(ies)")

    # Patch selections: the removed pairs, and for the whole app also leftovers
    # of earlier sources (patches/<app>-<known source>.txt).
    known_sources = {p.stem.lower() for p in (root / "sources").glob("*.json")}
    patch_sources = {s for _, s in pairs} | (set() if app_left or source else known_sources)
    for p in (root / "patches").glob("*.txt"):
        stem = p.stem.lower()
        if stem.startswith(app + "-") and stem[len(app) + 1:] in patch_sources:
            gone(p)

    for _, src in pairs:
        if src not in used_sources:
            for p in (root / "sources").glob("*.json"):
                if p.stem.lower() == src:
                    gone(p)

    if not app_left:
        for p in (root / "apps").glob(f"*/{app}.json"):
            gone(p)
    meta_path = root / "site" / "meta.json"
    if meta_path.is_file():
        meta = load(meta_path, {})
        keys = [f"{a}-{s}" for a, s in pairs] + ([] if app_left else [app])
        if any(k in meta for k in keys):
            for k in keys:
                meta.pop(k, None)
            # Cut just those entries out of the text to keep the file's layout
            # (several apps share a line there).
            text = meta_path.read_text(encoding="utf-8")
            for k in keys:
                entry = re.escape(json.dumps(k, ensure_ascii=False)) + r"\s*:\s*\{[^{}]*\}"
                text, n = re.subn(entry + r"\s*,[ \t]*", "", text, count=1)
                if not n:
                    text = re.sub(r",\s*" + entry, "", text, count=1)
            text = "\n".join(ln for ln in text.splitlines() if ln.strip()) + "\n"
            if json.loads(text) != meta:
                text = json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
            meta_path.write_text(text, encoding="utf-8")
            log.append("site/meta.json: removed " + ", ".join(k for k in keys))

    for slug in slugs:
        gone(root / "docs" / "feed" / f"{slug}.html")
        gone(root / "docs" / "feed" / f"{slug}.json")

    feed_urls = {f"/{slug}.html" for slug in slugs}
    ob_path = root / "obtainium-apps.json"
    ob = load(ob_path, [])
    ob_kept = [e for e in ob if not any(str(e.get("url", "")).endswith(u) for u in feed_urls)]
    if len(ob_kept) != len(ob):
        dump(ob_path, ob_kept)
        log.append(f"obtainium-apps.json: removed {len(ob) - len(ob_kept)}")
    st_path = root / "obtainium-status.json"
    st = load(st_path, [])
    st_kept = [e for e in st if not matches(e)]
    if len(st_kept) != len(st):
        dump(st_path, st_kept)
        log.append(f"obtainium-status.json: removed {len(st) - len(st_kept)}")

    def pair_key(key: str) -> bool:
        parts = key.lower().split("|")
        return len(parts) >= 2 and (parts[0], parts[1]) in pairs

    fp_path = root / "failed-pairs.json"
    fp = load(fp_path, {})
    if any(pair_key(k) for k in fp):
        dump(fp_path, {k: v for k, v in fp.items() if not pair_key(k)})
        log.append("failed-pairs.json: cleaned")
    bf_path = root / "build-failures.json"
    bf = load(bf_path, [])
    bf_kept = [e for e in bf if (str(e.get("app", "")).lower(), str(e.get("source", "")).lower()) not in pairs]
    if len(bf_kept) != len(bf):
        dump(bf_path, bf_kept)
        log.append(f"build-failures.json: removed {len(bf) - len(bf_kept)}")
    br_path = root / "build-report.json"
    br = load(br_path, {})
    apps = br.get("apps") or {}
    history = br.get("history") or []
    apps_kept = {k: v for k, v in apps.items() if not pair_key(k)}
    history_kept = [e for e in history if isinstance(e, dict) and not pair_key(
        f"{e.get('app', '')}|{e.get('source', '')}")]
    if apps_kept != apps or history_kept != history:
        br["apps"] = apps_kept
        if "history" in br or history_kept != history:
            br["history"] = history_kept
        dump(br_path, br)
        log.append("build-report.json: cleaned")

    if update_targets:
        subprocess.run([sys.executable, str(root / "scripts" / "generate_manual_targets.py")], check=True, cwd=root)
    for line in log:
        print(line)
    return slugs, [f"{a}:{s}" for a, s in pairs]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--source", default="")
    ap.add_argument("--slugs-out", default="")
    ap.add_argument("--pairs-out", default="")
    ap.add_argument("--update-targets", action="store_true")
    a = ap.parse_args()
    target = a.app.strip()
    source = a.source
    if ":" in target and not source:
        target, source = target.split(":", 1)
    slugs, pairs = remove(target, source, update_targets=a.update_targets)
    if a.slugs_out:
        Path(a.slugs_out).write_text("\n".join(slugs) + "\n", encoding="utf-8")
    if a.pairs_out:
        Path(a.pairs_out).write_text("\n".join(pairs) + "\n", encoding="utf-8")
    print("Public names to delete: " + ", ".join(slugs))


if __name__ == "__main__":
    main()
