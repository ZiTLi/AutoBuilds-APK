"""A patch release that also carries an older bundle must use the newest one."""
from pathlib import Path

import pytest

main = pytest.importorskip("src.__main__")


def test_newest_bundle_wins_over_asset_order():
    files = [Path("morphe-cli-1.0.jar"), Path("patches-0.11.0-dev.6.mpp"), Path("patches-0.11.0-dev.7.mpp")]
    assert main.newest_patch_file(files, files[1]).name == "patches-0.11.0-dev.7.mpp"


def test_single_bundle_is_kept():
    files = [Path("patches-1.59.0.rvp")]
    assert main.newest_patch_file(files, files[0]) == files[0]


def test_stable_beats_its_own_dev():
    files = [Path("patches-1.2.0-dev.9.mpp"), Path("patches-1.2.0.mpp")]
    assert main.newest_patch_file(files, files[0]).name == "patches-1.2.0.mpp"
