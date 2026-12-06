"""APKMirror reuses the solving browser's User-Agent with its cookies.

Cloudflare ties cf_clearance to the User-Agent that earned it; without the
browser's User-Agent the final download.php request was answered with 403.
"""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import apkmirror, flaresolverr  # noqa: E402

BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/142.0 Safari/537.36"


class _Challenge:
    status_code = 403
    headers = {"cf-mitigated": "challenge"}
    text = "Just a moment... cloudflare"


def test_flaresolverr_user_agent_is_adopted_with_its_cookies():
    session = mock.MagicMock()
    session.headers = {"User-Agent": "curl-cffi-impersonated"}
    session.get.return_value = _Challenge()
    solved = {"html": "<html>release</html>", "cookies": {"cf_clearance": "x"},
              "user_agent": BROWSER_UA, "url": "https://www.apkmirror.com/apk/a/"}
    with mock.patch.object(apkmirror, "session", session), \
         mock.patch.object(apkmirror, "_blocked_by_cloudflare", False), \
         mock.patch.object(apkmirror, "_use_trawl", False), \
         mock.patch("src.trawl.fetch", return_value=None), \
         mock.patch.object(flaresolverr, "solve", return_value=solved), \
         mock.patch("time.sleep"):
        apkmirror._cf_get("https://www.apkmirror.com/apk/a/")
    assert session.headers["User-Agent"] == BROWSER_UA
    session.cookies.set.assert_any_call("cf_clearance", "x", domain=".apkmirror.com")


def test_missing_user_agent_keeps_the_session_one():
    session = mock.MagicMock()
    session.headers = {"User-Agent": "curl-cffi-impersonated"}
    apkmirror.session, saved = session, apkmirror.session
    try:
        apkmirror._adopt_browser_user_agent("")
        apkmirror._adopt_browser_user_agent(None)
    finally:
        apkmirror.session = saved
    assert session.headers["User-Agent"] == "curl-cffi-impersonated"
