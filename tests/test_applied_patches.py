"""Applied patch names from the patch CLI output (src/applied_patches.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import applied_patches as ap  # noqa: E402

MORPHE = """INFO: Skipping disabled: Spoof install source (default)
Spoof install source: Application.onCreate() not found — Layer 2 skipped.
INFO: Applied: Anti-delete messages
INFO: Applied: Remove ads
INFO: Applied: Remove ads
"""
REVANCED = 'INFO: "Hide ads" succeeded\nSEVERE: "Theme" failed:\nINFO: "Spoof client" succeeded\n'


def test_parse_morphe_and_revanced_output():
    assert ap.parse(MORPHE) == ["Anti-delete messages", "Remove ads"]
    assert ap.parse(REVANCED) == ["Hide ads", "Spoof client"]


def test_unknown_output_is_none_not_empty():
    assert ap.parse("") is None
    assert ap.parse(None) is None
    assert ap.parse("Applying 12 patches\nDone") is None


def test_release_notes_comment_round_trip():
    body = "## Сборка\n- Приложение: X\n" + ap.to_comment(["Remove ads", "Ünïcode", "Remove ads"]) + "\n\n## Изменения патчей\n..."
    assert ap.from_text(body) == ["Remove ads", "Ünïcode"]
    assert ap.to_comment(None) == ""
    assert ap.from_text("no comment here") is None


def test_extras_merge_and_round_trip():
    merged = ap.merge_extras([
        [{"source": "updater", "patches": ["AutoBuilds updater"], "version": "1.6.0"}],
        [{"source": "updater", "patches": ["AutoBuilds updater"], "version": "1.6.0"}],
        None])
    assert merged == [{"source": "updater", "patches": ["AutoBuilds updater"], "version": "1.6.0"}]
    body = "- Источник: x\n" + ap.extras_comment(merged) + "\n" + ap.to_comment(["A"])
    assert ap.extras_from_text(body) == merged
    assert ap.from_text(body) == ["A"]
    assert ap.extras_comment([]) == "" and ap.extras_from_text("") == []
