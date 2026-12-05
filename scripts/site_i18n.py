"""Russian / English text for the site (stdlib only).

The interface is translated by hand in build_site.py. Text that comes from
elsewhere (app descriptions, patch descriptions, patch changelogs) is machine
translated at deploy time with Google Translate's free endpoint and cached:

* site/translations.json (committed) - manual fixes, always win;
* SITE_TRANSLATIONS_CACHE (actions/cache in the deploy job) - everything
  translated by earlier deploys, so each text is sent to the translator once.

Translation is best effort: a text that fails (network, rate limit, broken
markup) is shown in its original language and retried on the next deploy.
"""

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANUAL = ROOT / "site" / "translations.json"
GT_URL = "https://translate.googleapis.com/translate_a/single"
CYR = re.compile(r"[А-Яа-яЁёІіЇїЄєҐґ]")
LAT = re.compile(r"[A-Za-z]")
BATCH_CHARS = 3500


def lang_of(text):
    """'ru' if the text is mostly Cyrillic, 'en' otherwise (also for no letters)."""
    cyr, lat = len(CYR.findall(text or "")), len(LAT.findall(text or ""))
    return "ru" if cyr > lat else "en"


class Translator:
    def __init__(self, online=True, cache_path=None):
        self.online = online
        self.cache_path = Path(cache_path).expanduser() if cache_path else (
            Path(os.environ["SITE_TRANSLATIONS_CACHE"]).expanduser() if os.environ.get("SITE_TRANSLATIONS_CACHE") else None)
        self.cache = {"ru": {}, "en": {}}
        if self.cache_path and self.cache_path.is_file():
            self._merge(self.cache_path)
        if MANUAL.is_file():
            self._merge(MANUAL)
        self.sent = 0
        self.failed = 0
        self.blocked = False

    def _merge(self, path):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for lang in ("ru", "en"):
            if isinstance(data.get(lang), dict):
                self.cache[lang].update({k: v for k, v in data[lang].items() if isinstance(v, str) and v})

    def save(self):
        if not self.cache_path:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(self.cache, ensure_ascii=False, indent=0, sort_keys=True),
                                   encoding="utf-8")

    # ------------------------------------------------------------ requests

    def _request(self, text, sl, tl):
        query = urllib.parse.urlencode({"client": "gtx", "sl": sl, "tl": tl, "dt": "t"})
        req = urllib.request.Request(f"{GT_URL}?{query}", data=urllib.parse.urlencode({"q": text}).encode(),
                                     headers={"User-Agent": "Mozilla/5.0", "Content-Type":
                                              "application/x-www-form-urlencoded;charset=UTF-8"})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as res:
                    data = json.loads(res.read().decode("utf-8"))
                self.sent += 1
                return "".join(seg[0] for seg in data[0] if seg and seg[0])
            except Exception as e:  # rate limit (302 to /sorry), network, parse
                if attempt == 2:
                    print(f"translate {sl}->{tl}: {e}", file=sys.stderr)
                    return None
                time.sleep(2 + attempt * 4)
        return None

    def _translate_lines(self, lines, sl, tl):
        """Translate one-line texts in batches joined by newlines; None where it failed."""
        out = [None] * len(lines)
        batch, start, size = [], 0, 0
        idx = 0

        def flush(first, items):
            if not items or self.blocked:
                return
            res = self._request("\n".join(items), sl, tl)
            if res is None:
                self.failed += 1
                if self.failed >= 3:
                    self.blocked = True  # rate limited: stop for this deploy, keep what we have
                return
            parts = res.split("\n")
            if len(parts) == len(items):
                for i, p in enumerate(parts):
                    out[first + i] = p.strip() or None
            elif len(items) > 1:  # lines merged by the translator: go one by one
                for i, item in enumerate(items):
                    flush(first + i, [item])
            time.sleep(0.3)

        for idx, line in enumerate(lines):
            if batch and size + len(line) > BATCH_CHARS:
                flush(start, batch)
                batch, size = [], 0
            if not batch:
                start = idx
            batch.append(line)
            size += len(line) + 1
        flush(start, batch)
        return out

    # ---------------------------------------------------------------- API

    def many(self, texts, target):
        """{text: translation or None} into target for plain one-line texts.
        Keys are the stripped input texts; whitespace is normalised for lookup."""
        keys = {}
        for text in texts:
            text = (text or "").strip()
            if text:
                keys[text] = " ".join(text.split())
        todo = {}
        for key in dict.fromkeys(keys.values()):
            if lang_of(key) != target and key not in self.cache[target]:
                todo.setdefault(lang_of(key), []).append(key)
        if self.online:
            for sl, items in todo.items():
                for src, tr in zip(items, self._translate_lines(items, sl, target)):
                    if tr:
                        self.cache[target][src] = tr
        return {text: key if lang_of(key) == target else self.cache[target].get(key)
                for text, key in keys.items()}

    def text(self, text, target):
        return self.many([text], target).get((text or "").strip())

    def markdown(self, md, target):
        """Translate Markdown line by line: list/heading markers, inline code and
        links are kept as they are. Returns None if nothing could be translated."""
        if not md or lang_of(md) == target:
            return md
        lines = md.replace("\r\n", "\n").split("\n")
        prepared = []  # (prefix, body with tokens, tokens) or None for untouched lines
        in_code = False
        for line in lines:
            if line.strip().startswith("```"):
                in_code = not in_code
                prepared.append(None)
                continue
            m = re.match(r"^(\s*(?:[-*+]|\d+[.)])\s+|\s*#{1,6}\s+|\s*>\s*)?(.*)$", line)
            prefix, body = m.group(1) or "", m.group(2)
            if in_code or not LAT.search(body) and not CYR.search(body):
                prepared.append(None)
                continue
            tokens = []

            def keep(mm):
                tokens.append(mm.group(0))
                return f"⟦{len(tokens) - 1}⟧"
            body = re.sub(r"`[^`]+`|\[[^\]]*\]\([^)]+\)|https?://\S+|<[^>]+>", keep, body)
            prepared.append((prefix, body, tokens) if LAT.search(body) or CYR.search(body) else None)
        bodies = [p[1] for p in prepared if p]
        trans = self.many(bodies, target)
        out, changed = [], False
        for line, p in zip(lines, prepared):
            if not p:
                out.append(line)
                continue
            prefix, body, tokens = p
            tr = trans.get(body.strip())
            if tr and all(f"⟦{i}⟧" in tr for i in range(len(tokens))):
                for i, tok in enumerate(tokens):
                    tr = tr.replace(f"⟦{i}⟧", tok)
                # Bold markers the translator spaced out: "** text **" -> "**text**"
                tr = re.sub(r"\*\*\s+(.+?)\s+\*\*", r"**\1**", tr)
                out.append(prefix + tr)
                changed = True
            else:
                out.append(line)
        return "\n".join(out) if changed else None
