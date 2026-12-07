"""Download cache (src/download_cache.py): APKs and release assets are reused."""
import os
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import download_cache  # noqa: E402


def test_apk_round_trip_copies_into_the_working_directory(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    with mock.patch.dict(os.environ, {"DOWNLOAD_CACHE_DIR": str(tmp_path / "cache"), "DOWNLOAD_CACHE": ""}):
        apk = work / "reddit-2026.48.0.apkm"
        apk.write_bytes(b"apk")
        download_cache.put_apk("reddit", "2026.48.0", "universal", None, apk, {"apk": {"published_at": "x"}})
        apk.unlink()
        got, meta = download_cache.get_apk("reddit", "2026.48.0", "universal", None)
        assert got is not None and got.read_bytes() == b"apk" and got.parent.resolve() == work.resolve()
        assert meta == {"apk": {"published_at": "x"}}
        # The build deletes its input; the cache keeps its own copy.
        got.unlink()
        assert download_cache.get_apk("reddit", "2026.48.0", "universal", None)[0] is not None
        assert download_cache.get_apk("reddit", "2026.49.0", "universal", None)[0] is None
        assert download_cache.get_apk("reddit", "2026.48.0", "arm64-v8a", None)[0] is None
        assert download_cache.get_apk("reddit", "2026.48.0", "universal", 123)[0] is None



def test_discard_apk_removes_the_persistent_cache_entry(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    with mock.patch.dict(os.environ, {"DOWNLOAD_CACHE_DIR": str(tmp_path / "cache"), "DOWNLOAD_CACHE": ""}):
        apk = work / "messenger.apk"
        apk.write_bytes(b"wrong build")
        download_cache.put_apk("messenger", "580.0.0.49.91", "arm64-v8a", 346013387, apk)
        cached, _ = download_cache.get_apk("messenger", "580.0.0.49.91", "arm64-v8a", 346013387)
        assert cached is not None
        cached.unlink()
        download_cache.discard_apk("messenger", "580.0.0.49.91", "arm64-v8a", 346013387)
        assert download_cache.get_apk("messenger", "580.0.0.49.91", "arm64-v8a", 346013387)[0] is None

def test_old_versions_are_pruned(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with mock.patch.dict(os.environ, {"DOWNLOAD_CACHE_DIR": str(tmp_path / "cache"), "DOWNLOAD_CACHE": ""}):
        for n in range(5):
            f = tmp_path / f"a-{n}.apk"
            f.write_bytes(b"x")
            download_cache.put_apk("a", f"1.{n}", "universal", None, f)
            arch_dir = tmp_path / "cache" / "apks" / "a" / "universal"
            os.utime(arch_dir / f"1.{n}", (n, n + 1000))
        download_cache._prune_versions(arch_dir)
        assert sorted(p.name for p in arch_dir.iterdir()) == ["1.2", "1.3", "1.4"]


def test_only_release_assets_are_cached_and_cache_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    url = "https://github.com/MorpheApp/morphe-patches/releases/download/v2.5.0/patches-2.5.0.mpp"
    f = tmp_path / "patches-2.5.0.mpp"
    f.write_bytes(b"mpp")
    with mock.patch.dict(os.environ, {"DOWNLOAD_CACHE_DIR": str(tmp_path / "cache"), "DOWNLOAD_CACHE": ""}):
        download_cache.put_resource(url, f)
        download_cache.put_resource("https://example.com/latest.jar", f)
        f.unlink()
        assert download_cache.get_resource(url).read_bytes() == b"mpp"
        assert download_cache.get_resource("https://example.com/latest.jar") is None
    with mock.patch.dict(os.environ, {"DOWNLOAD_CACHE_DIR": str(tmp_path / "cache"), "DOWNLOAD_CACHE": "off"}):
        assert download_cache.get_resource(url) is None


def test_download_resource_uses_the_cache(tmp_path, monkeypatch):
    from src import downloader
    monkeypatch.chdir(tmp_path)
    url = "https://github.com/o/r/releases/download/v1/tool.jar"
    with mock.patch.dict(os.environ, {"DOWNLOAD_CACHE_DIR": str(tmp_path / "cache"), "DOWNLOAD_CACHE": ""}):
        src = tmp_path / "tool.jar"
        src.write_bytes(b"jar")
        download_cache.put_resource(url, src)
        src.unlink()
        with mock.patch.object(downloader.session, "get", side_effect=AssertionError("network used")):
            path = downloader.download_resource(url)
        assert path.read_bytes() == b"jar"


def test_files_below_the_published_pair_are_dropped(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with mock.patch.dict(os.environ, {"DOWNLOAD_CACHE_DIR": str(tmp_path / "cache"), "DOWNLOAD_CACHE": ""}):
        for ver in ("2026.47.0", "2026.48.0", "2026.49.0"):
            f = tmp_path / f"reddit-{ver}.apk"
            f.write_bytes(b"x")
            download_cache.put_apk("reddit", ver, "universal", None, f)
        urls = {
            tag: f"https://github.com/MorpheApp/morphe-patches/releases/download/{tag}/patches.mpp"
            for tag in ("v2.4.0-dev.15", "v2.4.0", "v2.5.0")
        }
        other = "https://github.com/Other/patches/releases/download/v1.0.0/patches.mpp"
        f = tmp_path / "patches.mpp"
        f.write_bytes(b"m")
        for url in [*urls.values(), other]:
            download_cache.put_resource(url, f)
        download_cache.prune_below_published("reddit", "2026.48.0", "MorpheApp/morphe-patches", "2.4.0")
        assert download_cache.get_apk("reddit", "2026.47.0", "universal")[0] is None
        assert download_cache.get_apk("reddit", "2026.48.0", "universal")[0] is not None
        assert download_cache.get_apk("reddit", "2026.49.0", "universal")[0] is not None
        assert download_cache.get_resource(urls["v2.4.0-dev.15"]) is None
        assert download_cache.get_resource(urls["v2.4.0"]) is not None
        assert download_cache.get_resource(urls["v2.5.0"]) is not None
        assert download_cache.get_resource(other) is not None
