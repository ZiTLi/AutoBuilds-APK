import unittest

from src.version_name import build_version_name


class BuildVersionNameTests(unittest.TestCase):
    def test_morphe_google_photos_format(self):
        self.assertEqual(
            build_version_name(
                "Google Photos",
                "8.2.1.1030128190",
                "1.19.0-dev.9",
                "Morphe",
            ),
            "Morphe Google Photos 8.2.1.1030128190 v1.19.0-dev.9",
        )

    def test_preserves_lowercase_and_uppercase_app_labels(self):
        cases = [
            ("google photos", "Morphe google photos 1.2 v3"),
            ("GOOGLE PHOTOS", "Morphe GOOGLE PHOTOS 1.2 v3"),
            ("iPlayer", "Morphe iPlayer 1.2 v3"),
            ("eBay", "Morphe eBay 1.2 v3"),
        ]
        for label, expected in cases:
            with self.subTest(label=label):
                self.assertEqual(build_version_name(label, "1.2", "3", "Morphe"), expected)

    def test_does_not_duplicate_existing_brand_prefix(self):
        self.assertEqual(
            build_version_name("Morphe Google Photos", "1.2", "3", "Morphe"),
            "Morphe Google Photos 1.2 v3",
        )

    def test_brand_prefix_detection_is_case_insensitive(self):
        self.assertEqual(
            build_version_name("morphe Google Photos", "1.2", "3", "Morphe"),
            "morphe Google Photos 1.2 v3",
        )

    def test_framework_brand_is_selected_generically(self):
        self.assertEqual(
            build_version_name("YouTube", "20.1", "4.0", "ReVanced"),
            "ReVanced YouTube 20.1 v4.0",
        )

    def test_normalizes_whitespace_without_changing_case(self):
        self.assertEqual(
            build_version_name("  Google   Photos  ", " 8.2 ", " 1.0 ", " Morphe "),
            "Morphe Google Photos 8.2 v1.0",
        )

    def test_rejects_empty_or_multiline_values(self):
        for args in [
            ("", "1.2", "3", "Morphe"),
            ("Google Photos", "", "3", "Morphe"),
            ("Google Photos", "1.2", "", "Morphe"),
            ("Google Photos", "1.2", "3", ""),
            ("Google\nPhotos", "1.2", "3", "Morphe"),
        ]:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    build_version_name(*args)


if __name__ == "__main__":
    unittest.main()
