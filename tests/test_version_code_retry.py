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


def test_supported_version_codes_are_scoped_to_each_app_version():
    utils.remember_version_codes(
        "26.47.00.1022347503 [versionCodes: ARM64_V8A=1068892333, ARMEABI_V7A=1068892333] (101 patches)\\n"
        "26.44.06.1006895251 [versionCodes: ARM64_V8A=1068856906, ARMEABI_V7A=1068856906] (101 patches)"
    )
    assert utils.preferred_version_code("universal", "26.47.00.1022347503") == 1068892333
    assert utils.preferred_version_code("universal", "26.44.06.1006895251") == 1068856906
    assert utils.preferred_version_code("universal", "26.40.00") is None


def test_patch_required_version_code_overrides_only_its_version_and_arch():
    utils.remember_version_codes(
        "580.0.0 [versionCodes: ARM64_V8A=123456789] (33 patches)\\n"
        "581.0.0 [versionCodes: ARM64_V8A=223456789] (33 patches)"
    )
    utils.remember_patch_required_version_code(
        "Use an unmodified Messenger 580.0.0 APK (version code 346013387)",
        "580.0.0",
        "universal",
    )
    assert utils.preferred_version_code("universal", "580.0.0") == 346013387
    assert utils.preferred_version_code("universal", "581.0.0") == 223456789


def test_patch_error_without_requested_version_code_does_not_pin():
    utils.remember_version_codes("")
    assert utils.remember_patch_required_version_code(
        "This APK is unsupported. Use another version.", "580.0.0", "universal"
    ) is None
    assert utils.preferred_version_code("universal", "580.0.0") is None
