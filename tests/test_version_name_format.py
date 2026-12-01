import unittest

from src.app_naming import build_release_title, get_app_label
from src.version_name import build_version_name


class BuildVersionNameTests(unittest.TestCase):
    def test_google_photos_matches_release_title(self):
        expected = "Google Photos 8.2.1.1030128190 v1.19.0-dev.9"
        self.assertEqual(
            build_version_name("google-photos", "8.2.1.1030128190", "1.19.0-dev.9"),
            expected,
        )
        self.assertEqual(
            build_release_title("google-photos", "8.2.1.1030128190", "1.19.0-dev.9"),
            expected,
        )

    def test_known_release_names_are_shared(self):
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
                    build_version_name(app_name, "1.2.3", "4.5"),
                    f"{label} 1.2.3 v4.5",
                )

    def test_fallback_matches_previous_release_title_rule(self):
        self.assertEqual(get_app_label("some-new-app"), "Some New App")
        self.assertEqual(
            build_version_name("some-new-app", "1.2", "3"),
            "Some New App 1.2 v3",
        )

    def test_does_not_add_morphe_or_revanced_prefix(self):
        self.assertEqual(
            build_version_name("google-photos", "1.2", "3"),
            "Google Photos 1.2 v3",
        )
        self.assertNotIn("Morphe", build_version_name("google-photos", "1.2", "3"))
        self.assertNotIn("ReVanced", build_version_name("google-photos", "1.2", "3"))

    def test_rejects_empty_or_multiline_values(self):
        for args in [
            ("", "1.2", "3"),
            ("google-photos", "", "3"),
            ("google-photos", "1.2", ""),
            ("google-photos", "1.2\\n3", "4"),
        ]:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    build_version_name(*args)


if __name__ == "__main__":
    unittest.main()
