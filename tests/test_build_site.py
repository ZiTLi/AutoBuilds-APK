"""Offline tests for scripts/build_site.py: the app pages must keep Obtainium import working."""
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_site  # noqa: E402


def fake_releases():
    """One release per published feed, with a body like the pipeline writes."""
    releases = []
    for feed_path in sorted((ROOT / "docs" / "feed").glob("*.json")):
        feed = json.loads(feed_path.read_text(encoding="utf-8"))
        manifest = (f"manifest-dev-{feed['app_name']}-{feed['source']}.json" if feed["channel"] == "dev"
                    else f"manifest-{feed['app_name']}-{feed['source']}.json")
        releases.append({
            "tag_name": feed["release_tag"], "name": "x", "published_at": "2026-12-01T10:00:00Z",
            "html_url": feed["release_url"],
            "assets": [{"name": a["name"], "size": 1234567} for a in feed["apks"]] + [{"name": manifest, "size": 1}],
            "body": "## Сборка\n- Канал: AUTO\n\n## Изменения патчей\n## Fixes\n- **Bold** <script>x</script>\n"
                    "  - nested [evil](https://example.com/old.apk) [ok](https://example.com/page)\n",
        })
        releases.append({
            "tag_name": "old-" + feed["release_tag"], "name": "Old build", "published_at": "2026-11-01T10:00:00Z",
            "html_url": f"https://github.com/ZiTLi/AutoBuilds-APK/releases/tag/old-{feed['release_tag']}",
            "assets": [{"name": "old-" + a["name"], "size": 1} for a in feed["apks"]] + [{"name": manifest, "size": 1}],
            "body": "",
        })
    return releases


class BuildSiteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(ROOT / "docs", self.tmp / "docs")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_every_app_page_offers_obtainium_exactly_the_feed_apks(self):
        apps = build_site.build(self.tmp / "docs", fake_releases())
        entries = json.loads((ROOT / "obtainium-apps.json").read_text(encoding="utf-8"))
        self.assertEqual(len(apps), len(entries))
        for entry in entries:
            slug = entry["url"].rsplit("/", 1)[-1].removesuffix(".html")
            page = (self.tmp / "docs" / "feed" / f"{slug}.html").read_text(encoding="utf-8")
            feed = json.loads((ROOT / "docs" / "feed" / f"{slug}.json").read_text(encoding="utf-8"))
            found = build_site.apk_hrefs(page, entry["url"])
            self.assertEqual(sorted(found), sorted(a["url"] for a in feed["apks"]), slug)
            settings = json.loads(entry["additionalSettings"])
            # What Obtainium does: filter by apkFilterRegEx, take the last, extract the version.
            last = [u for u in found if re.search(settings["apkFilterRegEx"], u)][-1]
            m = re.search(settings["versionExtractionRegEx"], last)
            self.assertEqual(f"{m.group(1)} v{m.group(2)}", feed["version_name"], slug)
            self.assertIn("История версий", page)   # history is listed ...
            self.assertNotIn("old-" + feed["apks"][0]["name"], page)  # ... but never as an APK link
            self.assertNotIn("<script>x</script>", page)  # release notes are escaped
            self.assertNotIn("old.apk", page)
            self.assertIn('data-apk="https://github.com/ZiTLi/AutoBuilds-APK/releases/download/old-', page)

    def test_index_lists_every_app_with_download_and_import(self):
        build_site.build(self.tmp / "docs", fake_releases())
        index = (self.tmp / "docs" / "index.html").read_text(encoding="utf-8")
        for entry in json.loads((ROOT / "obtainium-apps.json").read_text(encoding="utf-8")):
            self.assertIn(f'data-id="{entry["id"]}"', index)
        self.assertEqual(index.count('class="btn btn-sm btn-download"'), index.count('class="app-card"'))
        self.assertIn("apps.obtainium.imranr.dev/redirect?r=obtainium%3A%2F%2Fapp%2F", index)

    def test_check_rejects_extra_apk_link(self):
        feed_apks = [{"url": "https://h/a/app-v1-src-v2.apk"}]
        ok = '<a href="https://h/a/app-v1-src-v2.apk">x</a><a href="https://h/rel/tag">y</a>'
        build_site.check_obtainium_links(ok, "https://p/feed/a.html", feed_apks, {})
        bad = ok + '<a href="https://h/a/app-v0-src-v1.apk">old</a>'
        with self.assertRaises(ValueError):
            build_site.check_obtainium_links(bad, "https://p/feed/a.html", feed_apks, {})

    def test_import_link_matches_browser_encoding(self):
        entry = {"id": "a.b", "name": "A (b)"}
        # encodeURIComponent(JSON.stringify(entry)), then encodeURIComponent again for the redirect.
        self.assertEqual(
            build_site.import_link(entry),
            "https://apps.obtainium.imranr.dev/redirect?r=obtainium%3A%2F%2Fapp%2F"
            "%257B%2522id%2522%253A%2522a.b%2522%252C%2522name%2522%253A%2522A%2520(b)%2522%257D")

    def test_patch_details_from_morphe_and_revanced_lists(self):
        morphe = {"patches": [
            {"name": "Hide ads", "description": "No ads.", "default": True,
             "compatiblePackages": [{"packageName": "com.x"}]},
            {"name": "Off by default", "description": "Opt-in.", "default": False,
             "compatiblePackages": [{"packageName": "com.x"}]},
            {"name": "Other app", "compatiblePackages": [{"packageName": "com.y"}]},
            {"name": "Universal", "description": "Any app.", "compatiblePackages": None},
        ]}
        got = build_site.patch_details(morphe, "com.x", [], ["Hide ads"])
        self.assertEqual([(p["name"], p["on"]) for p in got], [("Hide ads", False), ("Off by default", False)])
        got = build_site.patch_details(morphe, "com.x", ["Universal", "Off by default", "Missing"], [])
        self.assertEqual({p["name"]: p["on"] for p in got},
                         {"Hide ads": True, "Off by default": True, "Universal": True, "Missing": True})
        revanced = [{"name": "Theme", "description": "Colors.", "use": True,
                     "compatiblePackages": {"com.x": ["1.0"]}}]
        self.assertEqual(build_site.patch_details(revanced, "com.x", [], []),
                         [{"name": "Theme", "description": "Colors.", "on": True}])

    def test_app_page_shows_patch_descriptions(self):
        apps = build_site.collect(fake_releases())
        app = dict(apps[0], patch_details=[{"name": "Hide <ads>", "description": "No ads & more.", "on": True},
                                           {"name": "Spoof", "description": "", "on": False}])
        page = build_site.app_page(app)
        self.assertIn("<b>Hide &lt;ads&gt;</b>", page)
        self.assertIn("No ads &amp; more.", page)
        self.assertIn("включено 1, выключено 1", page)
        build_site.check_obtainium_links(page, app["page_url"], app["feed_apks"], app["settings"])

    def test_pages_carry_both_languages(self):
        build_site.build(self.tmp / "docs", fake_releases())
        index = (self.tmp / "docs" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="lang-toggle"', index)
        self.assertIn('<span class="l-ru" lang="ru">Скачать</span><span class="l-en" lang="en">Download</span>', index)
        self.assertIn("Search by name, source or package", index)
        page = next((self.tmp / "docs" / "feed").glob("*.html")).read_text(encoding="utf-8")
        self.assertIn('<span class="l-en" lang="en">Download APK</span>', page)
        self.assertIn('data-title-en=', page)

    def test_translator_keeps_markdown_markup(self):
        from site_i18n import Translator
        tr = Translator(online=True, cache_path=self.tmp / "cache.json")
        tr.cache = {"ru": {}, "en": {}}
        sent = []

        def fake(text, sl, tl):
            sent.append(text)
            return "\n".join("RU " + line for line in text.split("\n"))
        tr._request = fake
        md = "## Bug Fixes\n\n* **youtube:** fix `Hide Shorts` ([#1](https://x/1))\n\n```\ncode\n```"
        out = tr.markdown(md, "ru")
        self.assertEqual(out, "## Bug Fixes\n\n* RU **youtube:** fix `Hide Shorts` ([#1](https://x/1))\n\n```\ncode\n```")
        self.assertEqual(len(sent), 1)  # one batched request
        self.assertEqual(tr.markdown(md, "ru"), out)  # cached: no new request
        self.assertEqual(len(sent), 1)
        self.assertEqual(tr.text("Уже по-русски", "ru"), "Уже по-русски")
        tr.save()
        self.assertTrue((self.tmp / "cache.json").is_file())

    def test_repeated_changelog_shows_no_changes(self):
        notes = "**o/r · v2**\n\n## [2.0](https://x) (2026-12-01)\n\n- Fix crash"
        copy = "**o/r · v3**\n\n## [3.0](https://x) (2026-12-02)\n\n- Fix  crash"
        app = {"patch_version": "3", "changes": copy, "history": [
            {"name": "B", "patch_version": "2", "changes": notes},
            {"name": "A", "patch_version": "2", "changes": notes},
            {"name": "Z", "patch_version": "1", "changes": "- Other"}]}
        build_site.mark_repeats(app)
        self.assertTrue(app["changes_repeat"])            # v3 copied v2's notes
        self.assertFalse(app["changes_same_patches"])
        self.assertTrue(app["history"][0]["repeat"])        # B = A, same patches
        self.assertTrue(app["history"][0]["same_patches"])
        self.assertFalse(app["history"][1]["repeat"])       # A: oldest copy keeps its text
        self.assertFalse(app["history"][2].get("repeat"))

    def test_errors_page_explains_failures(self):
        build_site.build(self.tmp / "docs", fake_releases())
        page = (self.tmp / "docs" / "errors.html").read_text(encoding="utf-8")
        index = (self.tmp / "docs" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="errors.html"', index)
        self.assertEqual(build_site.apk_hrefs(page, "https://h/errors.html"), [])
        e = {"app": "reddit", "kind": "patch", "error": "patch failed: Failed: Hide navigation buttons"}
        e["failed_patches"] = re.findall(r"Failed:\s*([^;\n]+?)\s*(?=;|$|Failed:)", e["error"])
        ru, en = build_site.failure_reason(e)
        self.assertIn("«Hide navigation buttons»", ru)
        self.assertIn("could not be applied", en)
        self.assertIn("скачать", build_site.failure_reason({"kind": "download"})[0])
        b = build_site.behind_reason({"part": "patch", "used": "1", "newest": "2", "code": "patch-failed", "failed_patches": ["X"]})
        self.assertIn("«X»", b[0])
        self.assertIn("newest is 2", b[1])
        fp = build_site.failure_reason({"failed_patches": ["X"], "error": "Failed to match the fingerprint: XFingerprint"})
        self.assertIn("fingerprint", fp[0])
        self.assertEqual(build_site.queue_reason("app-version: '' -> '1.2'"), ("новая версия приложения 1.2", "new app version 1.2"))
        self.assertEqual(build_site.queue_reason("patch-source-updated")[1], "new patches were released")


if __name__ == "__main__":
    unittest.main()
