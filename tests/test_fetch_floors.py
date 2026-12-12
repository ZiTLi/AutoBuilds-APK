import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fetch_telegram_apks as f  # noqa: E402


def test_floor_is_the_oldest_published_version_of_the_app():
    m = json.dumps([
        {"app_name": "plus-messenger", "built_version": "13.4.6.0"},
        {"app_name": "plus-messenger", "built_version": "13.4.4.0"},
        {"app_name": "google-maps", "built_version": "1.0"},   # no telegram config
    ])
    assert f.matrix_floors(m) == {"plus-messenger": "13.4.4.0"}


def test_unknown_published_version_means_no_floor():
    m = json.dumps([{"app_name": "plus-messenger", "built_version": ""},
                    {"app_name": "plus-messenger", "built_version": "13.4.6.0"}])
    assert f.matrix_floors(m) == {"plus-messenger": ""}
