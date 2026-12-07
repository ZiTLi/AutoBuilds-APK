"""Patch-error APK versionCode discovery and version-scoped pinning."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import utils  # noqa: E402


def test_patch_error_extracts_version_code_for_the_matching_app_version():
    output = (
        "Install beside Meta apps: version code 346415666 is not supported. "
        "Use an unmodified arm64 Messenger 580.0.0.49.91 APK "
        "(version code 346013387 or 346013440 or 346013442) or "
        "581.0.0.49.91 APK (version code 346213494 or 346213498)."
    )
    utils.remember_version_codes("")
    assert utils.remember_patch_required_version_code(
        output, "580.0.0.49.91", "universal"
    ) == 346013387
    assert utils.remember_patch_required_version_code(
        output, "581.0.0.49.91", "arm64-v8a"
    ) == 346213494


def test_patch_required_version_code_is_scoped_to_version_and_arch():
    utils.remember_version_codes("580.0.0 [versionCodes: ARM64_V8A=123456789]")
    utils.remember_patch_required_version_code(
        "Use an unmodified Messenger 580.0.0 APK (version code 346013387)",
        "580.0.0",
        "universal",
    )
    assert utils.preferred_version_code("universal", "580.0.0") == 346013387
    assert utils.preferred_version_code("universal", "581.0.0") == 123456789


def test_patch_error_without_requested_version_code_does_not_pin():
    utils.remember_version_codes("")
    assert utils.remember_patch_required_version_code(
        "This APK is unsupported. Use another version.", "580.0.0", "universal"
    ) is None
    assert utils.preferred_version_code("universal", "580.0.0") is None
