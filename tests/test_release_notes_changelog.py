import unittest

from scripts.generate_release_notes import changelog_items, clean_source_body


class ChangelogSourceTests(unittest.TestCase):
    def test_explicit_role_wins(self):
        config = [{"name": "rvx", "role": "metadata"},
                  {"user": "MorpheApp", "repo": "morphe-desktop", "role": "tool"},
                  {"user": "other", "repo": "patches"},
                  {"user": "lavinhoque33", "repo": "revanced-patches", "role": "patch_changelog"}]
        self.assertEqual([i["repo"] for i in changelog_items(config)], ["revanced-patches"])

    def test_default_uses_patch_repo_not_cli(self):
        config = [{"name": "morphe-patches"},
                  {"user": "MorpheApp", "repo": "morphe-cli", "tag": "latest"},
                  {"user": "rushiranpise", "repo": "morphe-patches", "tag": "latest"}]
        self.assertEqual([f"{i['user']}/{i['repo']}" for i in changelog_items(config)],
                         ["rushiranpise/morphe-patches"])

    def test_codeberg_and_gitlab_sources_are_used(self):
        hoo = [{"name": "morphe-patches"}, {"user": "MorpheApp", "repo": "morphe-cli", "tag": "latest"},
               {"provider": "codeberg", "user": "RookieZ", "repo": "campus-android-lab", "tag": "latest"}]
        self.assertEqual([i["repo"] for i in changelog_items(hoo)], ["campus-android-lab"])
        paresh = [{"name": "paresh"}, {"provider": "github", "user": "MorpheApp", "repo": "morphe-cli"},
                  {"provider": "gitlab", "project": "Paresh-Maheshwari/paresh-patches", "tag": "latest"}]
        self.assertEqual([i["project"] for i in changelog_items(paresh)], ["Paresh-Maheshwari/paresh-patches"])

    def test_bundle_sources_are_skipped(self):
        self.assertEqual(changelog_items([{"name": "x", "bundle_url": "https://x/y.json"}]), [])


class ChangelogSectionTests(unittest.TestCase):
    def test_unsectioned_generic_release_keeps_full_description(self):
        body = """## What's changed
- First change
- Second change

### Bug fixes
- Third change
"""
        self.assertEqual(clean_source_body(body, "google-photos"), body.strip())

    def test_youtube_gets_own_section_and_shared_section(self):
        body = """## YouTube
YouTube-only change.

## YouTube Music
Music-only change.

## Both apps
Shared change.
"""
        result = clean_source_body(body, "youtube")
        self.assertIn("YouTube-only change.", result)
        self.assertIn("Shared change.", result)
        self.assertNotIn("Music-only change.", result)

    def test_youtube_music_does_not_receive_youtube_section(self):
        body = """## YouTube
YouTube-only change.

## YouTube Music
Music-only change.

## Both apps
Shared change.
"""
        result = clean_source_body(body, "youtube-music")
        self.assertIn("Music-only change.", result)
        self.assertIn("Shared change.", result)
        self.assertNotIn("YouTube-only change.", result)

    def test_missing_app_section_does_not_leak_other_app_notes(self):
        body = """## YouTube
YouTube-only change.

## YouTube Music
Music-only change.
"""
        result = clean_source_body(body, "google-photos")
        self.assertEqual(result, "Для этого приложения отдельный раздел в Release не найден.")
        self.assertNotIn("YouTube-only change.", result)

    def test_nested_headings_are_preserved(self):
        body = """## YouTube Music
### Bug fixes
- Music fix

## YouTube
- YouTube fix
"""
        result = clean_source_body(body, "youtube-music")
        self.assertIn("### Bug fixes", result)
        self.assertIn("- Music fix", result)
        self.assertNotIn("- YouTube fix", result)

    def test_reddit_keeps_only_reddit_and_generic_entries(self):
        body = """### ✨ New Features
* **Reddit - Copy text:** Select post titles.
* **YouTube - Hide ads:** Hide promotions.
* **YouTube Music - Downloads:** Export songs.
* **GmsCore support:** Shared notification support.
* **Reddit:** Add private browsing.
"""
        result = clean_source_body(body, "reddit")
        self.assertIn("Reddit - Copy text", result)
        self.assertIn("Reddit:** Add private browsing", result)
        self.assertIn("GmsCore support", result)
        self.assertNotIn("YouTube - Hide ads", result)
        self.assertNotIn("YouTube Music - Downloads", result)

    def test_multi_app_entry_is_kept_for_both_apps(self):
        body = """* **YouTube / YouTube Music - Video effects:** Add effects.
* **YouTube - Ambient mode:** Add ambient setting.
"""
        yt = clean_source_body(body, "youtube")
        music = clean_source_body(body, "youtube-music")
        self.assertIn("Video effects", yt)
        self.assertIn("Video effects", music)
        self.assertNotIn("Ambient mode", music)

    def test_reddit_does_not_keep_youtube_prefixed_entry(self):
        body = """* **YouTube:** YouTube-only change.
* **Reddit:** Reddit-only change.
"""
        result = clean_source_body(body, "reddit")
        self.assertNotIn("YouTube-only", result)
        self.assertIn("Reddit-only", result)


if __name__ == "__main__":
    unittest.main()
