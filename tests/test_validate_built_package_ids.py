import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.validate_built_package_ids import validate


class ValidateBuiltPackageIdsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.records = self.root / "records"
        self.apks = self.root / "apks"
        self.records.mkdir()
        self.apks.mkdir()
        self.config = self.root / "patch-config.json"
        self.apk_name = "youtube-arm64-v8a-rvx-v1.apk"
        (self.apks / self.apk_name).write_bytes(b"test apk")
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
    def test_accepts_package_id_detected_from_final_apk(self, _read_id):
        result = validate(self.records, self.apks, "aapt", self.config)
        self.assertEqual(result[("youtube", "rvx")], "anddea.youtube")

    @patch("scripts.validate_built_package_ids.read_apk_package_id", return_value="different.package")
    def test_rejects_package_id_changed_after_build_record(self, _read_id):
        with self.assertRaisesRegex(RuntimeError, "final APK contains different.package"):
            validate(self.records, self.apks, "aapt", self.config)

    @patch("scripts.validate_built_package_ids.read_apk_package_id", return_value="anddea.youtube")
    def test_rejects_unrecorded_apk(self, _read_id):
        (self.apks / "untracked.apk").write_bytes(b"extra")
        with self.assertRaisesRegex(RuntimeError, "no build record"):
            validate(self.records, self.apks, "aapt", self.config)

    @patch("scripts.validate_built_package_ids.read_apk_package_id", return_value="anddea.youtube")
    def test_rejects_record_for_unconfigured_pair(self, _read_id):
        self.config.write_text(json.dumps({"patch_list": []}), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "unconfigured app/source"):
            validate(self.records, self.apks, "aapt", self.config)


if __name__ == "__main__":
    unittest.main()
