"""Data written with the old channel names ("auto", "dev") is read with the new ones."""
import json
from datetime import datetime, timezone

from src import build_failures, build_report, failed_pairs
from src.channel import channel_for_entry, channel_id, normalize_channel


def test_old_names_map_to_new_ones():
    assert normalize_channel("auto") == "release"
    assert normalize_channel("dev") == "prerelease"
    assert channel_id("AUTO") == "release" and channel_id("Dev") == "prerelease"
    assert channel_for_entry({"auto": True}) == "release"
    assert channel_for_entry({"auto": False}) == "prerelease"
    assert channel_for_entry({"channel": "dev"}) == "prerelease"


def test_build_report_rekeys_old_entries_and_reasons():
    report = {"apps": {"x|s|auto": {"app": "x", "source": "s", "channel": "auto", "status": "skipped"}}}
    new = [{"app": "y", "source": "s", "channel": "dev", "status": "published"}]
    merged = build_report.merge(report, new, reasons={"y|s|dev": ["new patch"]},
                                publish_failed={"y|s|dev"}, now="2026-12-06T00:00:00Z")
    assert set(merged["apps"]) == {"x|s|release", "y|s|prerelease"}
    assert merged["apps"]["x|s|release"]["channel"] == "release"
    y = merged["apps"]["y|s|prerelease"]
    assert y["reasons"] == ["new patch"] and y["status"] == "failed"


def test_build_failures_journal_uses_new_names():
    now = datetime(2026, 12, 6, tzinfo=timezone.utc)
    old = [{"app": "x", "source": "s", "channel": "auto", "at": "2026-12-05T10:00:00Z"}]
    new = [{"app": "y", "source": "s", "channel": "dev", "at": "2026-12-06T00:00:00Z"}]
    merged = build_failures.merge(old, new, reasons={"y|s|dev": ["r"]}, now=now)
    assert [i["channel"] for i in merged] == ["prerelease", "release"]
    assert merged[0]["reasons"] == ["r"]


def test_failed_pairs_memory_with_old_keys(tmp_path):
    path = tmp_path / "failed.json"
    path.write_text(json.dumps({"x|s|dev": [{"a": 1}], "x|s|prerelease": [{"b": 2}]}))
    data = failed_pairs.load(path)
    assert list(data) == ["x|s|prerelease"] and len(data["x|s|prerelease"]) == 2
