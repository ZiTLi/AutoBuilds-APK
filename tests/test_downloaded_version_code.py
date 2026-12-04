import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from src import utils


class DownloadedVersionCodeTests(unittest.TestCase):
    def _bundle(self, name, entries):
        path = Path(tempfile.mkdtemp()) / name
        with zipfile.ZipFile(path, "w") as zf:
            for entry, data in entries.items():
                zf.writestr(entry, data)
        return path

    def test_xapk_manifest(self):
        path = self._bundle("a.xapk", {"manifest.json": json.dumps({"version_code": 385914456})})
        self.assertEqual(utils.downloaded_version_code(path), 385914456)

    def test_apkm_info(self):
        path = self._bundle("a.apkm", {"info.json": json.dumps({"versioncode": "385811006"})})
        self.assertEqual(utils.downloaded_version_code(path), 385811006)

    def test_nested_base_apk_is_read(self):
        path = self._bundle("a.apks", {"splits/base.apk": b"x", "splits/split_config.arm64_v8a.apk": b"y"})
        seen = []

        def fake_run(cmd, **kwargs):
            seen.append(cmd[-1])
            return mock.Mock(stdout="package: name='a' versionCode='42' versionName='1'")

        with mock.patch("subprocess.run", fake_run), mock.patch("src.version_name.find_aapt", return_value="aapt"):
            self.assertEqual(utils.downloaded_version_code(path), 42)
        self.assertEqual(len(seen), 1)

    def test_unknown_is_none(self):
        path = self._bundle("a.apks", {"one.apk": b"x", "two.apk": b"y"})
        self.assertIsNone(utils.downloaded_version_code(path))


if __name__ == "__main__":
    unittest.main()
