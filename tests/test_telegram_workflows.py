"""The owner's Telegram session may reach only the step that runs our own
fetch script, never a step that runs third-party patch tools."""
import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def _steps(text):
    return re.split(r"\n(?=      - (?:name|uses):)", text)


def test_session_only_in_fetch_steps():
    found = 0
    for wf in WORKFLOWS.glob("*.yml"):
        for step in _steps(wf.read_text(encoding="utf-8")):
            if "secrets.TG_SESSION" not in step:
                continue
            found += 1
            assert "- name: Fetch APK from Telegram" in step, wf.name
            run = re.search(r"\n        run: (.*)", step).group(1).strip()
            assert run.startswith("python scripts/fetch_telegram_apks.py "), (wf.name, run)
    assert found == 2  # patch.yml and manual-updater.yml


def test_bot_token_only_in_notify_steps():
    for wf in WORKFLOWS.glob("*.yml"):
        for step in _steps(wf.read_text(encoding="utf-8")):
            if "secrets.TG_BOT_TOKEN" in step:
                assert "- name: Notify Telegram" in step and "continue-on-error: true" in step, wf.name
