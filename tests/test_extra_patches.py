"""Offline tests for the optional second patch pass (src/extra_config.py, src/extra_patches.py)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.extra_config import configured_extra_sources  # noqa: E402


def write_config(directory: Path, entries: list) -> Path:
    path = directory / "patch-config.json"
    path.write_text(json.dumps({"patch_list": entries}), encoding="utf-8")
    return path


class ConfiguredExtraSourcesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        os.environ.pop("EXTRA_PATCH_SOURCES", None)
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_absent_field_means_no_extra_patches(self):
        config = write_config(self.dir, [{"app_name": "youtube", "source": "rvx", "auto": True}])
        self.assertEqual(configured_extra_sources("youtube", "rvx", config), [])

    def test_config_list(self):
        config = write_config(self.dir, [
            {"app_name": "youtube", "source": "rvx", "extra_patches": ["updater"]},
            {"app_name": "reddit", "source": "morphe"},
        ])
        self.assertEqual(configured_extra_sources("YouTube", "RVX", config), ["updater"])
        self.assertEqual(configured_extra_sources("reddit", "morphe", config), [])

    def test_duplicates_and_main_source_are_dropped(self):
        config = write_config(self.dir, [
            {"app_name": "a", "source": "s", "extra_patches": ["updater", "Updater", "s", " "]},
        ])
        self.assertEqual(configured_extra_sources("a", "s", config), ["updater"])

    def test_env_overrides_config(self):
        config = write_config(self.dir, [{"app_name": "a", "source": "s", "extra_patches": ["updater"]}])
        with mock.patch.dict(os.environ, {"EXTRA_PATCH_SOURCES": "x, y"}):
            self.assertEqual(configured_extra_sources("a", "s", config), ["x", "y"])
        with mock.patch.dict(os.environ, {"EXTRA_PATCH_SOURCES": "none"}):
            self.assertEqual(configured_extra_sources("a", "s", config), [])
        with mock.patch.dict(os.environ, {"EXTRA_PATCH_SOURCES": "  "}):
            self.assertEqual(configured_extra_sources("a", "s", config), ["updater"])

    def test_invalid_field_type_is_rejected(self):
        config = write_config(self.dir, [{"app_name": "a", "source": "s", "extra_patches": 5}])
        with self.assertRaises(ValueError):
            configured_extra_sources("a", "s", config)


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
            {"app": "youtube", "source": "rvx", "arch": "arm64-v8a", "channel": "auto"},
        )
        self.assertEqual(args[:2], ["-e", "AutoBuilds updater"])
        self.assertIn("-OupdateUrl=https://zitli.github.io/AutoBuilds-APK/feed/youtube-rvx.json", args)
        self.assertIn("-Oarch=arm64-v8a", args)


class RepositoryConfigTest(unittest.TestCase):
    def test_every_configured_extra_source_exists(self):
        root = Path(__file__).resolve().parents[1]
        data = json.loads((root / "patch-config.json").read_text(encoding="utf-8"))
        sources = {p.stem.lower() for p in (root / "sources").glob("*.json")}
        for entry in data["patch_list"]:
            for extra in entry.get("extra_patches", []) or []:
                self.assertIn(extra.lower(), sources, f"{entry} uses unknown extra source {extra}")


if __name__ == "__main__":
    unittest.main()
