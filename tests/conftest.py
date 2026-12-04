"""Shared test setup."""
import pytest


@pytest.fixture(autouse=True)
def _no_download_cache(monkeypatch, tmp_path):
    # Builds in tests must never read or fill the real download cache
    # (src/download_cache.py); the cache tests set their own folder.
    monkeypatch.setenv("DOWNLOAD_CACHE", "off")
    monkeypatch.setenv("DOWNLOAD_CACHE_DIR", str(tmp_path / "download-cache"))
