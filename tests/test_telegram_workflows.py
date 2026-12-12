"""CI safety rules for the owner's Telegram session and the build jobs that
run third-party patch tools (text checks: PyYAML is not a project dependency)."""
import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def _jobs(text):
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"\n(?=  [A-Za-z0-9_-]+:\n)", "\n" + body)
    jobs = {}
    for part in parts:
        match = re.match(r"\s*([\w-]+):", part)
        if match and not part.lstrip().startswith("#"):
            jobs[match.group(1)] = part
    return jobs


def _all_jobs():
    for wf in sorted(WORKFLOWS.glob("*.yml")):
        for name, body in _jobs(wf.read_text(encoding="utf-8")).items():
            yield wf.name, name, body


def test_session_only_in_the_isolated_fetch_jobs():
    found = []
    for wf, name, body in _all_jobs():
        if "secrets.TG_SESSION" not in body:
            continue
        found.append((wf, name))
        assert re.search(r"\n    environment: telegram\n", body), (wf, name)
        assert "contents: read" in body and "contents: write" not in body, (wf, name)
        assert not re.search(r"python -m src(?![.\w])", body) and "java" not in body.lower(), (wf, name)
        assert "persist-credentials: false" in body, (wf, name)
        runs = re.findall(r"\n        run: (.*)", body)
        assert any(r.startswith("python scripts/fetch_telegram_apks.py ") for r in runs), (wf, name)
    assert sorted(found) == [("manual-updater.yml", "fetch-telegram"), ("patch.yml", "fetch-telegram")]


def test_other_telegram_secrets_stay_in_their_steps():
    for wf, name, body in _all_jobs():
        for step in re.split(r"\n(?=      - (?:name|uses):)", body):
            if "secrets.TG_BOT_TOKEN" in step:
                assert "- name: Notify Telegram" in step and "continue-on-error: true" in step, (wf, name)
            if "secrets.TG_API_" in step and "secrets.TG_SESSION" not in step:
                assert "secrets.TG_BOT_TOKEN" in step, (wf, name)


def test_build_jobs_are_read_only():
    """Jobs that run third-party patch tools get a read-only token and keep no git credentials."""
    for wf, name, body in _all_jobs():
        if not re.search(r"python -m src(?![.\w])", body):  # the build itself, not python -m src.<module>
            continue
        assert re.search(r"permissions:\s*\n\s+contents: read", body), (wf, name)
        assert "contents: write" not in body, (wf, name)
        assert "persist-credentials: true" not in body, (wf, name)
        assert "git push" not in body and "git_push_retry" not in body, (wf, name)
        assert "git commit" not in body, (wf, name)


def test_builds_survive_a_missing_telegram_job():
    patch = (WORKFLOWS / "patch.yml").read_text(encoding="utf-8")
    manual = (WORKFLOWS / "manual-updater.yml").read_text(encoding="utf-8")
    assert "needs: [check-updates, fetch-telegram]" in patch and "!cancelled()" in _jobs(patch)["build-apps"]
    assert "needs: [telegram-check, fetch-telegram]" in manual and "!cancelled()" in _jobs(manual)["manual-build"]
