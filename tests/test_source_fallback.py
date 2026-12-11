"""Offline test: one mirror's unsupported package must not abort the build.

The four 2026-11-28 CI failures happened because the APKMirror app config named
a package the patches do not target, and download_platform() raised
UnknownPatchCompatibilityError on that first source, so the correct mirrors
(APKPure/Aptoide with the real package) were never tried.

Candidate-version resolution is centralised (downloader.get_candidate_versions),
so an UnknownPatchCompatibilityError there now surfaces once for the whole
build rather than once per mirror; the per-version download step
(downloader.download_platform/_download_version in src/__main__.py) still
tries every mirror before giving up on that version.

Run with: python tests/test_source_fallback.py
"""

import shutil
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import __main__ as pipeline  # noqa: E402
from src import downloader  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".runbuild-test"

METHOD_NAMES = [
    "download_telegram",
    "download_apkmirror",
    "download_apkpure",
    "download_aptoide",
    "download_uptodown",
    "download_apkfab",
    "download_androidapksbox",
    "download_github",
    "download_codeberg",
    "download_apkcombo",
]


def _fake_tools():
    WORK.mkdir(exist_ok=True)
    cli = WORK / "morphe-cli.jar"
    patches = WORK / "patches.mpp"
    cli.write_bytes(b"fake jar")
    patches.write_bytes(b"fake patches")
    return [cli, patches]


def _run(methods, get_candidates):
    tools = _fake_tools()
    try:
        with mock.patch.object(downloader, "download_required", lambda source, patch_release=None: (tools, "src")), \
             mock.patch.object(downloader, "get_patch_release_candidates", lambda source, limit=3: [None]), \
             mock.patch.object(downloader, "get_candidate_versions", get_candidates), \
             mock.patch.multiple(downloader, **methods):
            return pipeline.run_build("app", "src", "universal")
    finally:
        shutil.rmtree(WORK, ignore_errors=True)


def test_unsupported_package_fails_the_build_without_touching_any_mirror():
    """Candidate-version resolution runs once, before any mirror is asked for
    a download, so a patch bundle that cannot be matched to any package id
    must fail loudly and must not call a single download method."""
    calls = []

    def no_download(*args, **kwargs):
        calls.append(1)
        return None, None, []

    methods = {name: no_download for name in METHOD_NAMES}

    def unsupported(*args, **kwargs):
        raise downloader.UnknownPatchCompatibilityError("no supported versions")

    try:
        _run(methods, unsupported)
    except downloader.UnknownPatchCompatibilityError:
        pass
    else:
        raise AssertionError("expected UnknownPatchCompatibilityError")
    assert not calls, "no mirror should be asked for a download the patches don't support"


def test_one_failing_mirror_does_not_stop_the_others_for_the_same_version():
    """Once a version is chosen, every mirror must get a turn at THAT version
    before the build gives up on it."""
    calls = []

    def fails(*args, **kwargs):
        calls.append(kwargs.get("override_version"))
        return None, None, []

    methods = {name: fails for name in METHOD_NAMES}

    def one_version(*args, **kwargs):
        return ["1.2.3"], "compat"

    try:
        _run(methods, one_version)
    except pipeline._PatchReleaseExhausted:
        pass
    else:
        raise AssertionError("every mirror failing the only candidate version must exhaust the release")
    assert len(calls) == len(METHOD_NAMES), "every mirror must be tried for the chosen version"


def test_download_succeeding_on_a_later_mirror_still_builds():
    """The first mirrors can fail; a later one succeeding must still be used,
    and mirrors after it must not be tried."""
    calls = []
    fake_apk = WORK / "input.apk"

    def fails(*args, **kwargs):
        calls.append("fail")
        return None, None, []

    def succeeds(*args, **kwargs):
        calls.append("success")
        fake_apk.write_bytes(b"fake apk")
        return fake_apk, "1.2.3", ["1.2.3"]

    methods = {name: fails for name in METHOD_NAMES}
    methods[METHOD_NAMES[2]] = succeeds  # aptoide, mid-list

    def one_version(*args, **kwargs):
        return ["1.2.3"], "compat"

    with mock.patch("src.utils.ensure_usable_apk", lambda path, *a, **k: path), \
         mock.patch("src.utils.has_required_abis", lambda *a, **k: (True, set())):
        try:
            _run(methods, one_version)
        except Exception:
            # The fake APK cannot really be patched; we only care that the
            # download step picked the later, succeeding mirror and stopped.
            pass

    assert calls == ["fail", "fail", "success"], (
        "mirrors after the first success must not be tried for the same version"
    )


def main():
    tests = [
        value
        for name, value in sorted(globals().items())
        if name.startswith("test_") and callable(value)
    ]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"\n{len(tests)} tests passed")


if __name__ == "__main__":
    main()
