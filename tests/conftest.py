"""Shared test setup."""
import pytest


@pytest.fixture(autouse=True)
def _no_download_cache(monkeypatch, tmp_path):
    # Builds in tests must never read or fill the real download cache
    # (src/download_cache.py); the cache tests set their own folder.
    monkeypatch.setenv("DOWNLOAD_CACHE", "off")
    monkeypatch.setenv("DOWNLOAD_CACHE_DIR", str(tmp_path / "download-cache"))


@pytest.fixture(autouse=True)
def _no_build_failure_journal(monkeypatch, tmp_path):
    # Builds in tests must not write build_failures/ into the repository.
    from src import build_failures
    monkeypatch.setattr(build_failures, "NEW_DIR", tmp_path / "build_failures")


@pytest.fixture(autouse=True)
def _no_build_report(monkeypatch, tmp_path):
    # Builds in tests must not write build_report/ into the repository.
    from src import build_report
    monkeypatch.setattr(build_report, "NEW_DIR", tmp_path / "build_report")
    build_report.reset()
    yield
    build_report.reset()
