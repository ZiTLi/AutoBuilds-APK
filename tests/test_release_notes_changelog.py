import unittest

from scripts.generate_release_notes import clean_source_body


class ChangelogSectionTests(unittest.TestCase):
    def test_unsectioned_release_keeps_full_description(self):
        body = """## What's changed
- First change
- Second change

### Bug fixes
- Third change
"""
        self.assertEqual(clean_source_body(body, "google-photos"), body.rstrip("\\r\\n"))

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


if __name__ == "__main__":
    unittest.main()
