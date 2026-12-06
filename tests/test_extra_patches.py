"""Offline tests for the optional second patch pass (src/extra_config.py, src/extra_patches.py)."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.extra_config import configured_extra_sources  # noqa: E402


class ConfiguredExtraSourcesTest(unittest.TestCase):
    def env(self, value):
        return mock.patch.dict(os.environ, {"EXTRA_PATCH_SOURCES": value})

    def test_off_without_the_variable(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EXTRA_PATCH_SOURCES", None)
            self.assertEqual(configured_extra_sources("youtube", "rvx"), [])

    def test_off_values(self):
        for value in ("", "  ", "none", "false", "0"):
            with self.env(value):
                self.assertEqual(configured_extra_sources("a", "s"), [], value)

    def test_list_without_duplicates_or_main_source(self):
        with self.env("updater, Updater, s, x"):
            self.assertEqual(configured_extra_sources("a", "s"), ["updater", "x"])

    def test_auto_build_config_is_ignored(self):
        # patch-config.json has no say: only the manual workflow's switch turns it on.
        root = Path(__file__).resolve().parents[1]
        data = json.loads((root / "patch-config.json").read_text(encoding="utf-8"))
        self.assertFalse(any("extra_patches" in e for e in data["patch_list"]))


class SelectionArgsTest(unittest.TestCase):
    def test_header_options_are_filled(self):
        try:
            from src import extra_patches
        except Exception as error:  # heavy optional deps missing
            self.skipTest(f"src.extra_patches not importable here: {error}")
        header = json.loads((Path(__file__).resolve().parents[1] / "sources" / "updater.json")
                            .read_text(encoding="utf-8"))[0]
        args = extra_patches._selection_args(
            header, "no-such-app", "updater",
            {"app": "youtube", "source": "rvx", "slug": "youtube", "arch": "arm64-v8a", "channel": "release"},
        )
        self.assertEqual(args[:2], ["-e", "AutoBuilds updater"])
        self.assertIn("-OupdateUrl=https://zitli.github.io/AutoBuilds-APK/feed/youtube.json", args)
        self.assertIn("-Oarch=arm64-v8a", args)


if __name__ == "__main__":
    unittest.main()
