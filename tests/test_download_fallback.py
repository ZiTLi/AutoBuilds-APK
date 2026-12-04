"""Offline tests for the download fallback: when the newest patch-compatible
version is not downloadable from any mirror yet (Auto Build #83, Reddit
2026.49.0), the builder may try the next compatible versions, but only those
newer than the version already published.

Run with: python -m pytest tests/test_download_fallback.py
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import src.__main__ as builder  # noqa: E402


class SelectDownloadFallbacksTests(unittest.TestCase):
    def test_tries_older_versions_newer_than_published(self):
        candidates = ["2026.49.0", "2026.48.0", "2026.47.0"]
        self.assertEqual(
            builder.select_download_fallbacks(candidates, "2026.47.0"),
            ["2026.48.0"],
        )

    def test_never_downgrades_the_release(self):
        candidates = ["2026.49.0", "2026.48.0", "2026.47.0"]
        self.assertEqual(builder.select_download_fallbacks(candidates, "2026.48.0"), [])

    def test_unknown_published_version_means_no_fallback(self):
        self.assertEqual(builder.select_download_fallbacks(["2.0", "1.9"], ""), [])

    def test_limit(self):
        candidates = ["5.0", "4.0", "3.0", "2.0"]
        self.assertEqual(builder.select_download_fallbacks(candidates, "1.0", limit=2), ["4.0", "3.0"])

    def test_build_suffix_versions(self):
        self.assertTrue(builder._is_newer_version("20.45.36", "20.44.38"))
        self.assertFalse(builder._is_newer_version("20.44.38", "20.44.38"))


class PreviouslyPublishedVersionTests(unittest.TestCase):
    def test_env_wins(self):
        with mock.patch.dict(os.environ, {"PREVIOUS_BUILT_VERSION": "1.2.3"}):
            self.assertEqual(builder._previously_published_version("app", "src"), "1.2.3")

    def test_reads_planner_manifest_in_manual_flow(self):
        manifest = {"entries": {
            "app|src|arm64-v8a": {"app_name": "app", "source": "src", "built_version": "1.0"},
            "app|src|universal": {"app_name": "app", "source": "src", "built_version": "1.1"},
            "other|src|universal": {"app_name": "other", "source": "src", "built_version": "9.0"},
        }}
        cwd = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"PREVIOUS_BUILT_VERSION": ""}):
            Path(tmp, "new_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            os.chdir(tmp)
            try:
                self.assertEqual(builder._previously_published_version("app", "src"), "1.1")
                self.assertEqual(builder._previously_published_version("none", "src"), "")
            finally:
                os.chdir(cwd)


if __name__ == "__main__":
    unittest.main()
