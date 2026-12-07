"""Regression tests for the audit fixes.

- never-published patch-config entries must not break the Obtainium sync
- ReVanced (.rvp/.jar) patch bundles must yield a real patch version
- ReVanced CLI 9+ must use the current (6+) command syntax
- the Pages deploy must check out the branch tip on workflow_run

Run with: python -m pytest tests/test_audit_fixes.py
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from src import utils  # noqa: E402
import download_app_manifests  # noqa: E402
import update_obtainium  # noqa: E402


class PatchBundleVersionTest(unittest.TestCase):
    def test_morphe_mpp(self):
        self.assertEqual(utils.extract_patch_bundle_version("patches-1.2.3.mpp"), "1.2.3")
        self.assertEqual(utils.extract_patch_bundle_version("patches-1.2.3-dev.1.mpp"), "1.2.3-dev.1")

    def test_revanced_rvp_and_legacy_jar(self):
        self.assertEqual(utils.extract_patch_bundle_version("patches-5.0.0.rvp"), "5.0.0")
        self.assertEqual(utils.extract_patch_bundle_version("revanced-patches-4.5.0.jar"), "4.5.0")

    def test_unrecognised_name_is_unknown(self):
        self.assertEqual(utils.extract_patch_bundle_version("patches.jar"), "unknown")
        self.assertEqual(utils.extract_patch_bundle_version("morphe-cli-1.0.0.jar"), "unknown")


class RevancedCliVersionTest(unittest.TestCase):
    def test_new_syntax_from_v6_without_upper_bound(self):
        for name in ("revanced-cli-6.0.0-all.jar", "revanced-cli-8.2.0-all.jar",
                     "revanced-cli-9.0.0-all.jar", "revanced-cli-10.1.0-all.jar"):
            self.assertTrue(utils.is_revanced_cli_v6_or_newer(name), name)

    def test_old_or_unversioned_cli_keeps_legacy_syntax(self):
        for name in ("revanced-cli-5.0.1-all.jar", "revanced-cli-all.jar", "morphe-cli-1.0.0.jar"):
            self.assertFalse(utils.is_revanced_cli_v6_or_newer(name), name)


class NeverPublishedEntriesTest(unittest.TestCase):
    """Registered manual-only pairs (no last_channel) have no release yet."""

    CONFIG = {"patch_list": [
        {"app_name": "youtube", "source": "rvx", "auto": True, "last_channel": "release"},
        {"app_name": "spotify", "source": "revanced", "auto": False},
    ]}

    def _release(self, app, source):
        return {"tag_name": f"{app}-v1-v1", "published_at": "2026-01-01T00:00:00Z",
                "assets": [{"name": f"manifest-{app}.json"}]}

    def test_download_skips_never_published_pair(self):
        releases = [self._release("youtube", "rvx")]
        downloaded = []
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                Path("patch-config.json").write_text(json.dumps(self.CONFIG))
                with mock.patch.object(download_app_manifests, "run",
                                       return_value=json.dumps([releases])), \
                     mock.patch.object(download_app_manifests, "download_manifest",
                                       lambda repo, rel, asset, *_: downloaded.append(asset)), \
                     mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r"}):
                    download_app_manifests.main()
            finally:
                os.chdir(cwd)
        self.assertEqual(downloaded, ["manifest-youtube.json"])

    def test_download_still_fails_for_published_pair_without_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                Path("patch-config.json").write_text(json.dumps(self.CONFIG))
                with mock.patch.object(download_app_manifests, "run",
                                       return_value=json.dumps([[]])), \
                     mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r"}):
                    with self.assertRaises(RuntimeError):
                        download_app_manifests.main()
            finally:
                os.chdir(cwd)

    def test_obtainium_list_skips_never_published_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "app-manifests").mkdir()
            (tmp / "patch-config.json").write_text(json.dumps(self.CONFIG))
            (tmp / "app-manifests" / "youtube__rvx.json").write_text(json.dumps({
                "app_name": "youtube", "source": "rvx", "channel": "release",
                "app_version": "20.1.0", "patch_version": "1.0.0",
                "release_tag": "youtube-v20.1.0-v1.0.0",
                "entries": {"youtube|rvx|universal": {
                    "arch": "universal", "package_id": "app.revanced.android.youtube",
                    "apk": "youtube-v20.1.0-rvx-v1.0.0.apk"}},
            }))
            with mock.patch.multiple(
                update_obtainium,
                CONFIG=tmp / "patch-config.json",
                MANIFEST_DIR=tmp / "app-manifests",
                OUTPUT=tmp / "obtainium-apps.json",
                STATUS_OUTPUT=tmp / "obtainium-status.json",
                FEED_DIR=tmp / "feed",
            ):
                update_obtainium.main()
            result = json.loads((tmp / "obtainium-apps.json").read_text())
        self.assertEqual([item["id"] for item in result], ["app.revanced.android.youtube"])


class MixedCaseSourceTest(unittest.TestCase):
    """patch-config spells the source "Hoo"; the manual pipeline publishes
    the manifest under the lowercased name."""

    def test_download_finds_lowercase_asset_and_saves_lowercase_file(self):
        config = {"patch_list": [
            {"app_name": "cake", "source": "Hoo", "auto": False, "last_channel": "prerelease"}]}
        releases = [{"tag_name": "dev-cake-v1-v1", "published_at": "2026-01-01T00:00:00Z",
                     "assets": [{"name": "manifest-dev-cake.json"}]}]
        saved = []
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                Path("patch-config.json").write_text(json.dumps(config))
                with mock.patch.object(download_app_manifests, "run",
                                       return_value=json.dumps([releases])), \
                     mock.patch.object(download_app_manifests, "download_manifest",
                                       lambda repo, rel, asset, dest, *_: saved.append((asset, dest.name))), \
                     mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r"}):
                    download_app_manifests.main()
            finally:
                os.chdir(cwd)
        self.assertEqual(saved, [("manifest-dev-cake.json", "cake__hoo.json")])

    def test_obtainium_reads_manifest_regardless_of_file_case(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "app-manifests").mkdir()
            (tmp / "app-manifests" / "cake__Hoo.json").write_text("{}")
            with mock.patch.object(update_obtainium, "MANIFEST_DIR", tmp / "app-manifests"):
                self.assertEqual(update_obtainium.find_manifest("cake__hoo.json").name, "cake__Hoo.json")
                self.assertFalse(update_obtainium.find_manifest("other__x.json").is_file())


class PublishStepSelectionTest(unittest.TestCase):
    """patch.yml's publish step once selected every patch-config entry:
    jq's `.auto // true` turns false into true, so all manual-only entries
    were treated as AUTO and a youtube/rvx APK matched youtube/morphe."""

    def setUp(self):
        self.text = (ROOT / ".github" / "workflows" / "patch.yml").read_text(encoding="utf-8")

    def test_no_jq_alternative_operator_on_auto_flag(self):
        self.assertNotIn(".auto // true", self.text)
        # The matrix fallback selects Release entries (new "channel" field or
        # the old "auto" flag); the publish step publishes exactly what was
        # planned (Release, plus Pre-release with update_manual).
        self.assertEqual(self.text.count('if .auto == false then "prerelease" else "release" end'), 1)
        self.assertIn("<<< \"$PLANNED_MATRIX\")", self.text)

    def test_apk_glob_is_scoped_to_app_and_source(self):
        self.assertIn('"./release-apks/${slug}-v[0-9]*.apk"', self.text)
        self.assertNotIn('"./release-apks/${app}-*.apk"', self.text)


class DeployPagesRefTest(unittest.TestCase):
    def test_workflow_run_checks_out_branch_not_head_sha(self):
        text = (ROOT / ".github" / "workflows" / "deploy-pages.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.workflow_run.head_branch", text)
        self.assertNotIn("github.event.workflow_run.head_sha", text)


class BotPushRetryTest(unittest.TestCase):
    """Every workflow that commits generated state must use the retry helper."""

    def test_state_committing_workflows_use_rebase_retry(self):
        import re

        for name in ("patch.yml", "manual-updater.yml", "remove-app.yml", "reset-releases.yml"):
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            plain = [line for line in text.splitlines()
                     if re.match(r"^\\s*git push(?:\\s|$)", line)]
            self.assertEqual(plain, [], name)
            self.assertIn("scripts/git_push_retry.sh", text, name)


if __name__ == "__main__":
    unittest.main()
