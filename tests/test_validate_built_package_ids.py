import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.validate_built_package_ids import validate, load_expected_ids


class ValidateBuiltPackageIdsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.records = self.root / "records"
        self.apks = self.root / "apks"
        self.records.mkdir()
        self.apks.mkdir()
        self.expected = self.root / "expected-package-ids.json"
        self.config = self.root / "patch-config.json"
        self.apk_name = "youtube-arm64-v8a-rvx-v1.apk"
        (self.apks / self.apk_name).write_bytes(b"test apk")
        self.expected.write_text(json.dumps({
            "expected_package_ids": [{
                "app_name": "youtube", "source": "rvx",
                "package_id": "anddea.youtube"
            }]
        }), encoding="utf-8")
        self.config.write_text(json.dumps({
            "patch_list": [{"app_name": "youtube", "source": "rvx"}]
        }), encoding="utf-8")
        self.write_record("anddea.youtube")

    def tearDown(self):
        self.tmp.cleanup()

    def write_record(self, package_id):
        (self.records / "youtube__rvx__arm64-v8a.json").write_text(
            json.dumps({
                "apk": self.apk_name,
                "app_name": "youtube",
                "source": "rvx",
                "arch": "arm64-v8a",
                "package_id": package_id
            }), encoding="utf-8"
        )

    @patch("scripts.validate_built_package_ids.read_apk_package_id", return_value="anddea.youtube")
    def test_accepts_expected_post_patch_id(self, _read_id):
        result = validate(self.records, self.apks, "aapt", self.expected, self.config)
        self.assertEqual(result[("youtube", "rvx")], "anddea.youtube")

    @patch("scripts.validate_built_package_ids.read_apk_package_id", return_value="wrong.package")
    def test_rejects_unexpected_actual_apk_id(self, _read_id):
        self.write_record("wrong.package")
        with self.assertRaisesRegex(RuntimeError, "Unexpected post-patch Package ID"):
            validate(self.records, self.apks, "aapt", self.expected, self.config)

    @patch("scripts.validate_built_package_ids.read_apk_package_id", return_value="anddea.youtube")
    def test_rejects_record_that_disagrees_with_actual_apk(self, _read_id):
        self.write_record("different.package")
        with self.assertRaisesRegex(RuntimeError, "APK/build-record mismatch"):
            validate(self.records, self.apks, "aapt", self.expected, self.config)

    def test_requires_expected_id_for_every_configured_pair(self):
        self.expected.write_text('{"expected_package_ids": []}', encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "not configured"):
            load_expected_ids(self.expected, self.config)


if __name__ == "__main__":
    unittest.main()
