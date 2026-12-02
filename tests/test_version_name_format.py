import unittest

from src.app_naming import build_compact_version, build_release_title, get_app_label
from src.version_name import build_version_name


class BuildVersionNameTests(unittest.TestCase):
    def test_version_name_is_shorter_than_release_title(self):
        # versionName intentionally omits the app label; the release title
        # keeps it. They must not be the same string.
        version_name_value = build_version_name("8.2.1.1030128190", "1.19.0-dev.9")
        release_title = build_release_title("google-photos", "8.2.1.1030128190", "1.19.0-dev.9")
        self.assertEqual(version_name_value, "8.2.1.1030128190 v1.19.0-dev.9")
        self.assertEqual(release_title, "Google Photos 8.2.1.1030128190 v1.19.0-dev.9")
        self.assertNotEqual(version_name_value, release_title)
        self.assertEqual(build_compact_version("8.2.1.1030128190", "1.19.0-dev.9"), version_name_value)

    def test_known_release_titles_still_carry_the_label(self):
        cases = {
            "wps-office": "WPS Office",
            "google-photos": "Google Photos",
            "youtube": "YouTube",
            "youtube-music": "YouTube Music",
            "tiktok": "TikTok",
        }
        for app_name, label in cases.items():
            with self.subTest(app_name=app_name):
                self.assertEqual(get_app_label(app_name), label)
                self.assertEqual(
                    build_release_title(app_name, "1.2.3", "4.5"),
                    f"{label} 1.2.3 v4.5",
                )
                # versionName never carries the label, regardless of app.
                self.assertEqual(build_version_name("1.2.3", "4.5"), "1.2.3 v4.5")

    def test_version_name_never_contains_any_app_label(self):
        for app_name, label in (
            ("google-photos", "Google Photos"),
            ("some-new-app", "Some New App"),
        ):
            with self.subTest(app_name=app_name):
                value = build_version_name("1.2", "3")
                self.assertEqual(value, "1.2 v3")
                self.assertNotIn(label, value)

    def test_does_not_add_morphe_or_revanced_prefix(self):
        value = build_version_name("1.2", "3")
        self.assertEqual(value, "1.2 v3")
        self.assertNotIn("Morphe", value)
        self.assertNotIn("ReVanced", value)

    def test_rejects_empty_or_multiline_values(self):
        for args in [
            ("", "3"),
            ("1.2", ""),
            ("1.2\n3", "4"),
        ]:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    build_version_name(*args)


if __name__ == "__main__":
    unittest.main()
