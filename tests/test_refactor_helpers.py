"""Pure helpers split out of the build pipeline, APKMirror lookup and planner."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import src.__main__ as builder  # noqa: E402
from src import apkmirror  # noqa: E402


def test_patch_selection_disables_first_and_parses_options(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "patches").mkdir()
    (tmp_path / "patches" / "app-src.txt").write_text(
        "+ Custom branding {appName=X, iconPath=}\n- Ads\n\n+Plain\n# note\n"
    )
    assert builder._read_patch_selection("app", "src") == [
        "-d", "Ads",
        "-e", "Custom branding", "-OappName=X", "-OiconPath=",
        "-e", "Plain",
    ]
    assert builder._read_patch_selection("other", "src") == []


def test_detect_morphe_by_cli_then_bundle_then_source_name():
    p = Path
    assert builder._detect_morphe([p("morphe-cli-1.0.jar")], "x") is True
    assert builder._detect_morphe([p("revanced-cli-5.0.jar"), p("p.mpp")], "morphe") is False
    assert builder._detect_morphe([p("patches-1.0.mpp")], "x") is True
    assert builder._detect_morphe([p("patches-1.0.rvp")], "morphe") is False
    assert builder._detect_morphe([p("other.jar")], "custom-patches") is True
    assert builder._detect_morphe([p("other.jar")], "rvx") is False


def test_find_tools_prefers_stable_morphe_cli():
    files = [Path("morphe-cli-dev-2.jar"), Path("morphe-cli-1.jar"), Path("patches-3.mpp")]
    cli, patches = builder._find_tools(files, is_morphe=True)
    assert cli.name == "morphe-cli-1.jar" and patches.name == "patches-3.mpp"
    cli, patches = builder._find_tools([Path("revanced-cli.jar"), Path("patches.jar")], False)
    assert cli.name == "revanced-cli.jar" and patches.name == "patches.jar"


def test_release_url_candidates_order_and_dedup():
    config = {"org": "google-inc", "name": "youtube", "release_prefix": "youtube"}
    urls = apkmirror._release_url_candidates(config, "20-1-0")
    base = f"{apkmirror.base_url}/apk/google-inc/youtube/"
    assert urls[:4] == [
        f"{base}youtube-20-1-0-release/",
        f"{base}google-inc-20-1-0-release/",
        f"{base}youtube-20-1-0/",
        f"{base}google-inc-20-1-0/",
    ]
    assert len(urls) == len(set(urls))


def test_url_version_strings_append_build_numbers():
    parts = ["32", "30", "0"]
    assert apkmirror._url_version_strings(parts, 3, "1575420", "parentheses") == ("32-30-01575420", "32.30.0")
    assert apkmirror._url_version_strings(parts, 2, "1575420", "parentheses") == ("32-30", "32.30")
    assert apkmirror._url_version_strings(["6", "6"], 2, "002", "build_suffix") == ("6-6-build-002", "6.6")


def test_split_build_number_from_version_string():
    assert apkmirror._split_build_number("32.30.0(1575420)", {}) == ("32.30.0", "1575420", "parentheses")
    assert apkmirror._split_build_number("6.6 build 002", {}) == ("6.6", "002", "build_suffix")
