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
            self.assertIn("Предыдущие версии", page)   # history is listed ...
            self.assertNotIn("old-" + feed["apks"][0]["name"], page)  # ... but never as an APK link
            self.assertNotIn("<script>x</script>", page)  # release notes are escaped
            self.assertNotIn("old.apk", page)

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

    def test_pick_apk_icon_prefers_highest_density_square_mipmap(self):
        names = ["res/mipmap-hdpi-v4/ic_launcher.png", "res/mipmap-xxxhdpi-v4/ic_launcher_round.png",
                 "res/mipmap-xxxhdpi-v4/ic_launcher.png", "res/drawable-xxxhdpi/icon.png",
                 "res/mipmap-anydpi-v26/ic_launcher.xml", "res/a1.png"]
        self.assertEqual(build_site.pick_apk_icon(names), "res/mipmap-xxxhdpi-v4/ic_launcher.png")
        self.assertIsNone(build_site.pick_apk_icon(["res/mipmap-anydpi-v26/ic_launcher.xml", "res/xY.png"]))

    def test_import_link_matches_browser_encoding(self):
        entry = {"id": "a.b", "name": "A (b)"}
        # encodeURIComponent(JSON.stringify(entry)), then encodeURIComponent again for the redirect.
        self.assertEqual(
            build_site.import_link(entry),
            "https://apps.obtainium.imranr.dev/redirect?r=obtainium%3A%2F%2Fapp%2F"
            "%257B%2522id%2522%253A%2522a.b%2522%252C%2522name%2522%253A%2522A%2520(b)%2522%257D")


if __name__ == "__main__":
    unittest.main()
