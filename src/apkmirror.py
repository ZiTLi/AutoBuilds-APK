import re
import time
import logging
from bs4 import BeautifulSoup
from urllib.parse import quote
from src import session, utils

base_url = "https://www.apkmirror.com"
_blocked_by_cloudflare = False
_use_trawl = False
_main_page_cache: dict[str, tuple[int, bytes]] = {}
_last_version_published_at: str | None = None


def get_version_published_at(version: str, app_name: str, config: dict) -> str | None:
    """Return the publication date extracted from the selected APKMirror release page."""
    return _last_version_published_at


def _extract_release_published_at(soup) -> str | None:
    for selector, attribute in (
        ('meta[property="article:published_time"]', "content"),
        ('meta[property="og:published_time"]', "content"),
        ('meta[name="date"]', "content"),
        ("time[datetime]", "datetime"),
    ):
        node = soup.select_one(selector)
        value = node.get(attribute) if node else None
        if value:
            return value.strip()
    return None


class ApkMirrorBlocked(RuntimeError):
    """APKMirror declined this runner before it served an application page."""


def _app_slug_candidates(config: dict) -> list[str]:
    """Return the small set of valid-looking APKMirror app slugs to try.

    On APKMirror the publisher slug and app slug are sometimes identical
    (for example ``/apk/pinterest/pinterest/``), while a human-readable app
    title can be much longer.  Trying the publisher as a final fallback fixes
    those genuine 404s without a site-wide search or browser automation.
    """
    candidates = [
        config.get("app_slug"),
        config.get("name"),
        config.get("org"),
    ]
    return list(dict.fromkeys(slug for slug in candidates if slug))


def _adopt_browser_user_agent(user_agent):
    """Send the solving browser's User-Agent with the synced cookies.

    Cloudflare binds cf_clearance to the User-Agent that earned it. The pages
    came through FlareSolverr/trawl, but the APK itself (download.php) is
    fetched by the shared curl_cffi session, which kept its own impersonated
    User-Agent, so APKMirror answered 403 on the final download.
    """
    if user_agent and session.headers.get("User-Agent") != user_agent:
        session.headers["User-Agent"] = user_agent


def _cf_get(url, **kwargs):
    """Fetch with Cloudflare handling via the CI browser service.

    When APKMirror serves a Turnstile challenge, route the request through
    trawl (the browser-rendering service already in CI). Once a challenge is
    seen, stay in trawl mode for the rest of the build instead of abandoning
    APKMirror: cookies from the rendered page are reused, and trawl is used
    again if a later request gets challenged.
    """
    global _blocked_by_cloudflare, _use_trawl
    if _blocked_by_cloudflare:
        raise ApkMirrorBlocked("APKMirror blocked this runner earlier in the build")

    kwargs.setdefault("timeout", 20)

    def _via_trawl():
        """Render the page through trawl and sync cookies to the session."""
        from src import trawl

        rendered = trawl.fetch(url)
        if rendered:
            for name, value in rendered.cookies.items():
                session.cookies.set(name, value, domain=".apkmirror.com")
            _adopt_browser_user_agent(getattr(rendered, "user_agent", None))
            logging.info("APKMirror page obtained through the CI browser service")
            return rendered
        return None

    def _via_flaresolverr():
        """Render the page through FlareSolverr (started by the CI workflows).

        The workflows already run FlareSolverr for the other providers, so use
        it as the second browser fallback when APKMirror serves a challenge.
        Its cookies are synced so the following page requests can go direct.
        """
        from src import flaresolverr

        result = flaresolverr.solve(url, timeout=60)
        if not result or not result.get("html"):
            return None
        html = result["html"]
        # FlareSolverr can report success while still returning the challenge
        # page (for example when the IP stays blocked). Never treat that as
        # content: the caller would cache "Just a moment..." as a release page.
        lowered = html.lower()
        if any(
            marker in lowered
            for marker in ("just a moment", "attention required", "verify you are human")
        ):
            logging.debug("FlareSolverr returned a challenge page for %s", url)
            return None
        cookies = result.get("cookies") or {}
        for name, value in cookies.items():
            session.cookies.set(name, value, domain=".apkmirror.com")
        _adopt_browser_user_agent(result.get("user_agent"))
        logging.info("APKMirror page obtained through FlareSolverr")
        return flaresolverr.FlareSolverrResponse(
            url=result.get("url") or url,
            html=result["html"],
            cookies=cookies,
        )

    def _is_challenge(response) -> bool:
        if response.status_code != 403:
            return False
        body = response.text[:2000].lower()
        return response.headers.get("cf-mitigated") == "challenge" or "cloudflare" in body

    # If a previous request needed trawl, try direct first (cookies may hold),
    # then fall back to trawl without giving up on APKMirror.
    if _use_trawl:
        response = session.get(url, **kwargs)
        if not _is_challenge(response):
            return response
        try:
            rendered = _via_trawl()
            if rendered:
                return rendered
        except Exception as exc:
            logging.debug("APKMirror browser-service retry failed: %s", exc)

    response = session.get(url, **kwargs)
    for backoff in (5, 10):
        if response.status_code != 429:
            break
        delay = min(max(int(response.headers.get("Retry-After") or backoff), backoff), 15)
        logging.info(f"APKMirror rate-limited (429) on {url}; retrying in {delay}s")
        time.sleep(delay)
        response = session.get(url, **kwargs)
    if response.status_code == 429:
        _blocked_by_cloudflare = True
        logging.warning("APKMirror persisted in rate-limiting (429); skipping APKMirror for this build")
        raise ApkMirrorBlocked("APKMirror rate-limited (429)")
    if _is_challenge(response):
        # CI jobs provide browser services: trawl (optional, TRAWL_URL) and
        # FlareSolverr (the service the workflows already start for the other
        # providers). Try them instead of giving up on APKMirror: the correct
        # build for apps such as Facebook is only served here, while the
        # fallback mirrors may only have an older/legacy build of that version.
        for label, browser in (("trawl", _via_trawl), ("FlareSolverr", _via_flaresolverr)):
            try:
                rendered = browser()
            except Exception as exc:
                logging.debug("APKMirror %s fallback failed: %s", label, exc)
                rendered = None
            if rendered:
                if label == "trawl":
                    _use_trawl = True
                return rendered
        _blocked_by_cloudflare = True
        logging.warning(
            "APKMirror served a Cloudflare challenge and no browser service "
            "could fetch the page; skipping APKMirror for this build."
        )
        raise ApkMirrorBlocked("APKMirror Cloudflare challenge")
    return response

def extract_base_version(version: str) -> str:
    """Extract base version from CLI version string which may include variant.
    
    E.g., "18.0.3.954559732-release-arm64-v8a" -> "18.0.3.954559732"
          "351.11 - Stable" -> "351.11"
    """
    cleaned = (version or "").strip()
    m = re.match(
        r'^(\d[\d.]*\d(?:\(\d+\)|\s+build\s+\d+)?)(?:\s*-\s*(?:stable|release|beta|alpha|arm64|armeabi|universal|x86|noarch|dpi).*)?$',
        cleaned,
        re.IGNORECASE,
    )
    if m:
        return m.group(1).strip()
    # Fallback: split on known variant markers
    for marker in [' - stable', '-release-', '-beta-', '-alpha-', '-arm64', '-armeabi', '-universal-', '-x86', '-noarch']:
        if marker in cleaned.lower():
            idx = cleaned.lower().find(marker)
            return cleaned[:idx].strip()
    return cleaned


def _get_main_page(main_url: str) -> tuple[int, bytes]:
    """Fetch an app main page once per get_download_link invocation."""
    if main_url in _main_page_cache:
        return _main_page_cache[main_url]
    response = _cf_get(main_url)
    result = (response.status_code, response.content)
    _main_page_cache[main_url] = result
    return result


def get_build_number_for_version(version: str, config: dict) -> tuple[str | None, str]:
    """Fetch build number for a specific version from APKMirror.
    Returns (build_number, format_type) where format_type is 'parentheses' or 'build_suffix'.
    Returns the LOWEST build number found, since patches are typically made for initial builds."""
    try:
        main_url = f"{base_url}/apk/{config['org']}/{config['name']}/"
        status, content = _get_main_page(main_url)
        if status == 200:
            soup = BeautifulSoup(content, "html.parser")
            # Collect all build numbers for this version
            builds_found = []
            for link in soup.find_all('a', href=True):
                text = link.get_text()
                if version in text:
                    # Format 1: "32.30.0(1575420)" -> parentheses
                    build_match = re.search(rf'{re.escape(version)}\((\d+)\)', text)
                    if build_match:
                        builds_found.append((build_match.group(1), 'parentheses'))
                    # Format 2: "6.6 build 006" -> build suffix
                    build_match = re.search(rf'{re.escape(version)}\s+build\s+(\d+)', text, re.IGNORECASE)
                    if build_match:
                        builds_found.append((build_match.group(1), 'build_suffix'))
            
            # Return the lowest build number (patches are typically for initial builds)
            if builds_found:
                # Sort by build number (as integer) and return the lowest
                builds_found.sort(key=lambda x: int(x[0]))
                return builds_found[0]
    except Exception as e:
        logging.debug(f"Could not fetch build number: {e}")
    return None, None

def discover_app_main_url(config: dict) -> str | None:
    """Use APKMirror's search endpoint to discover the correct main app page URL when
    the configured 'org/name' combination doesn't match APKMirror's actual URL slugs.
    
    For example, config has org='duolingo', name='duolingo' but the actual page is at
    /apk/duolingo/duolingo-duolingo/. This function searches APKMirror and finds the
    correct main page URL by matching the org and the package name (most reliable).
    
    Returns the full main page URL if found, or None if discovery fails."""
    try:
        org = config.get('org', '')
        name = config.get('name', '')
        package = config.get('package', '')
        
        # Build search query - use package name if available (most precise), else app name
        # Strip ".apk" or trailing dashes from name for cleaner search
        query_terms = []
        if package:
            query_terms.append(package)
        if name:
            query_terms.append(name.replace('-', ' '))
        
        for query in query_terms:
            search_url = f"{base_url}/?post_type=app_release&searchtype=app&s={quote(query)}"
            logging.info(f"Searching APKMirror for app: {search_url}")
            
            try:
                response = _cf_get(search_url)
                if response.status_code != 200:
                    continue
                
                soup = BeautifulSoup(response.content, "html.parser")
                
                # Find all /apk/{org}/{slug}/ links - these are candidate main app pages
                # We prioritize matches under the same 'org' as the config
                found_links = set()
                for link in soup.find_all('a', href=True):
                    href = link['href']
                    # Match pattern /apk/{org}/{slug}/ but NOT /apk/{org}/{slug}/{anything-else}
                    m = re.match(r'^(/apk/[a-z0-9._-]+/[a-z0-9._-]+/)$', href)
                    if m:
                        found_links.add(m.group(1))
                
                if not found_links:
                    continue
                
                # Prefer links under the configured org
                org_links = [link for link in found_links if link.startswith(f"/apk/{org}/")]
                
                # Among org-matching links, find the one most likely to be the right app
                # Strategy: pick one whose slug contains the configured name as a substring
                # If multiple, prefer the shorter slug (more "exact" match)
                candidates = org_links if org_links else list(found_links)
                
                # Filter candidates: prefer those containing 'name' in the slug
                name_matches = [link for link in candidates if name and name in link]
                if name_matches:
                    candidates = name_matches
                
                # Sort by slug length (shorter = more specific match)
                candidates.sort(key=lambda x: len(x))
                
                if candidates:
                    discovered = base_url + candidates[0]
                    logging.info(f"✓ Discovered main app page via search: {discovered}")
                    return discovered
            except ApkMirrorBlocked:
                raise
            except Exception as e:
                logging.debug(f"Error during search query '{query}': {e}")
                continue
        
        logging.debug("No matching app found via search")
        return None
        
    except Exception as e:
        logging.debug(f"Error in discover_app_main_url: {e}")
        return None

def _scrape_release_url_from_soup(
    soup,
    version: str,
    config: dict,
    build_number: str = None,
    build_format: str = None,
    allow_prerelease: bool = False,
    strict_app: bool = False,
) -> str | None:
    """Scan a BeautifulSoup-parsed APKMirror page for a release link matching the version.
    Returns the full release page URL if found, else None."""
    # Generate version variations (original + stripped of leading zeros like 26.04.05 -> 26.4.5)
    version_variants = [version]
    clean_v = ".".join(str(int(p)) if p.isdigit() else p for p in version.split('.'))
    if clean_v != version:
        version_variants.append(clean_v)

    app_slug = (config.get('name') or config.get('app_slug') or '').lower()
    org_slug = (config.get('org') or '').lower()
    release_prefix = (config.get('release_prefix') or '').lower()
    exclude = (config.get('exclude_variant') or '').lower()
    want_wear = "wear" in app_slug or "wear" in release_prefix
    want_tv = any(t in app_slug or t in release_prefix for t in ("android-tv", "-tv"))

    for v in version_variants:
        version_parts = v.split('.')
        # Match full exact version; only allow trimming a trailing '.0' (e.g. 2.5.0 -> 2.5),
        # never strip non-zero patch digits (6.7.9 -> 6.7 would falsely match 6.7.8).
        depths = [len(version_parts)]
        if len(version_parts) >= 3 and version_parts[-1] == '0':
            depths.append(len(version_parts) - 1)

        for i in depths:
            current_ver = ".".join(version_parts[:i])
            current_ver_dash = "-".join(version_parts[:i])

            candidates = []
            for link in soup.find_all('a', href=True):
                href = link['href'].lower()
                if not href.startswith('/apk/'):
                    continue
                # Prevent sibling Wear OS / Android TV variants from matching phone apps
                if not want_wear and re.search(r'(?:^|[/-])wear-os(?:[/-]|$)', href):
                    continue
                if not want_tv and re.search(r'(?:^|[/-])android-tv(?:[/-]|$)', href):
                    continue
                # Ensure the link belongs to this app (prevents matching sidebar popular links)
                exact_app_match = (
                    (app_slug and f"/{app_slug}/" in href)
                    or (release_prefix and f"/{release_prefix}-" in href)
                )
                belongs = exact_app_match or (
                    not strict_app and org_slug and f"/apk/{org_slug}/" in href
                )
                if (app_slug or org_slug or release_prefix) and not belongs:
                    continue

                if exclude and exclude in href:
                    continue
                if not allow_prerelease and re.search(r'(?:^|[/-])(?:beta|alpha)(?:[/-]|$)', href):
                    continue

                # Match bounded version, also allowing directly appended 5+ digit versionCodes
                # like busuu's 32-41-01667052-release slug.
                ver_pattern = re.escape(current_ver_dash)
                if not re.search(rf'(?:^|[/-]){ver_pattern}(?:[/-]|\d{{5,}}(?=[/-]|$)|$)', href):
                    continue

                tier = 1
                if build_number and i == len(version_parts):
                    if build_format == 'build_suffix':
                        if not re.search(rf'{ver_pattern}-build-0*{int(build_number)}(?:[/-]|$)', href):
                            continue
                        tier = 0
                    elif (
                        f"{current_ver_dash}{build_number}" in href
                        or f"{current_ver_dash}-{build_number}" in href
                        or f"({build_number})" in link.get_text()
                    ):
                        tier = 0

                app_priority = 0 if exact_app_match else 1
                priority = 0 if href.rstrip('/').endswith('-release') else 1
                candidates.append((tier, app_priority, priority, len(link['href']), link['href']))

            if candidates:
                candidates.sort()
                chosen = candidates[0][4]
                full_url = base_url + chosen
                logging.info(f"✓ Found release page on main listing for {current_ver}: {full_url}")
                return full_url

    return None

def find_release_page_from_main(
    version: str,
    config: dict,
    build_number: str = None,
    build_format: str = None,
    allow_prerelease: bool = False,
) -> str | None:
    """Scrape the main app listing page on APKMirror to find the correct release page URL
    for a specific version. This avoids URL construction from config fields, which may not
    match APKMirror's actual URL slugs (e.g., 'duolingo' vs 'duolingo-language-lessons').
    
    Strategy:
    1. Try the configured main page (org/name from config)
    2. If that 404s, use APKMirror search to discover the correct main page URL
    3. Search APKMirror releases directly (finds older releases off page 1)
    
    Returns the full release page URL if found, or None if scraping fails."""
    try:
        # Step 1: Try configured main page first (works for most apps)
        main_url = f"{base_url}/apk/{config['org']}/{config['name']}/"
        main_status, main_content = _get_main_page(main_url)
        search_cfg = config
        strict_search = False

        if main_status == 200:
            strict_search = True
            soup = BeautifulSoup(main_content, "html.parser")
            result = _scrape_release_url_from_soup(
                soup, version, config, build_number, build_format, allow_prerelease
            )
            if result:
                return result
            logging.debug(f"Main page accessible but no version match: {main_url}")
        else:
            logging.info(f"Configured main page returned {main_status}: {main_url}")
        
        # Step 2: Only discover alternate main URL when configured main_url failed
        if main_status != 200:
            discovered_url = discover_app_main_url(config)
            if discovered_url and discovered_url != main_url:
                logging.info(f"Trying discovered main page: {discovered_url}")
                d_resp = _cf_get(discovered_url)
                if d_resp.status_code == 200:
                    strict_search = True
                    disc_parts = discovered_url.rstrip("/").split("/")
                    if len(disc_parts) >= 2:
                        search_cfg = {**config, "name": disc_parts[-1]}
                    d_soup = BeautifulSoup(d_resp.content, "html.parser")
                    result = _scrape_release_url_from_soup(
                        d_soup, version, search_cfg, build_number, build_format, allow_prerelease
                    )
                    if result:
                        return result

        # Step 3: Release-level search fallback for older versions off page 1
        ver_query = f"{version} build {build_number}" if (build_number and build_format == "build_suffix") else version
        queries = []
        if config.get("package"):
            queries.append(f"{config['package']} {ver_query}")
        if config.get("name"):
            queries.append(f"{config['name'].replace('-', ' ')} {ver_query}")
        for q in dict.fromkeys(queries):
            if _blocked_by_cloudflare:
                break
            search_url = f"{base_url}/?post_type=app_release&searchtype=apk&s={quote(q)}"
            logging.info(f"Searching APKMirror releases: {search_url}")
            s_resp = _cf_get(search_url)
            if s_resp.status_code == 200:
                s_soup = BeautifulSoup(s_resp.content, "html.parser")
                result = _scrape_release_url_from_soup(
                    s_soup,
                    version,
                    search_cfg,
                    build_number,
                    build_format,
                    allow_prerelease,
                    strict_app=strict_search,
                )
                if result:
                    return result
        
        logging.debug(f"Could not find release page URL from main listing for version {version}")
        return None
        
    except ApkMirrorBlocked:
        raise
    except Exception as e:
        logging.debug(f"Error scraping main page for release URL: {e}")
        return None

_PRERELEASE = re.compile(r'(?:^|[-_. ])(?:beta|alpha)(?:$|[-_. ])', re.IGNORECASE)


def _has_version_token(text: str, ver: str) -> bool:
    """``ver`` (dotted or dashed) appears in ``text`` as a whole version."""
    if not text or not ver:
        return False
    for cand in (ver, ver.replace(".", "-")):
        if re.search(rf"(?<![\d.]){re.escape(cand)}(?![\d.])", text):
            return True
    return False


def _split_build_number(version: str, config: dict) -> tuple[str, str | None, str | None]:
    """Split "32.30.0(1575420)" / "6.6 build 002" into (version, build, format).

    Without a build in the string, ask APKMirror whether this version has one.
    """
    match = re.search(r'\((\d+)\)$', version)
    if match:
        return version[:match.start()], match.group(1), 'parentheses'
    match = re.search(r'\s+build\s+(\d+)$', version, re.IGNORECASE)
    if match:
        return version[:match.start()], match.group(1), 'build_suffix'
    build_number, build_format = get_build_number_for_version(version, config)
    if build_number:
        logging.info(f"Found build number {build_number} for version {version} (format: {build_format})")
    return version, build_number, build_format


def _release_url_candidates(config: dict, ver_str: str) -> list[str]:
    """Guessed release page URLs for one dashed version string, best first."""
    release_name = config.get('release_prefix', config['name'])
    # URL-encode the release name to handle unicode characters like ․
    encoded_release_name = quote(release_name, safe='')
    org = config.get('org', '')
    encoded_org = quote(org, safe='')
    urls = []
    for app_slug in _app_slug_candidates(config):
        encoded_name = quote(app_slug, safe='')
        prefix = f"{base_url}/apk/{org}/{encoded_name}/"
        names = [encoded_release_name]
        if release_name != app_slug:
            names.append(encoded_name)
        if org and org != release_name and org != app_slug:
            names.append(encoded_org)
        # Prefer the explicit release slug; it is more stable than a display
        # name and supports apps whose title changes over time.
        for suffix in ("-release/", "/"):
            urls.extend(f"{prefix}{name}-{ver_str}{suffix}" for name in names)
    return list(dict.fromkeys(urls))


def _url_version_strings(version_parts: list[str], depth: int, build_number: str | None,
                         build_format: str | None) -> tuple[str, str]:
    """(dashed, dotted) version for a URL guess; the build is appended at full depth."""
    ver_str = "-".join(version_parts[:depth])
    ver_dot = ".".join(version_parts[:depth])
    if build_number and depth == len(version_parts):
        if build_format == 'build_suffix':
            ver_str = f"{ver_str}-build-{build_number}"          # 6-6-build-006
        else:
            parts = version_parts[:depth]
            parts[-1] = parts[-1] + build_number                 # 32-30-01575420
            ver_str = "-".join(parts)
    return ver_str, ver_dot


def _is_exact_release_page(soup, version_checks: list[str]) -> bool:
    """The page has a variants table and names one of ``version_checks``."""
    if soup.find('div', class_='variants-table') is None:
        return False
    checks = [c for c in dict.fromkeys(version_checks) if c]
    page_text = soup.get_text()
    if any(_has_version_token(page_text, c) for c in checks):
        return True
    title_tag = soup.find('title')
    nodes = [*soup.find_all(['h1', 'h2', 'h3']), *([title_tag] if title_tag else [])]
    return any(_has_version_token(node.get_text(), c) for node in nodes for c in checks)


def _probe_release_urls(config: dict, version: str, build_number: str | None,
                        build_format: str | None):
    """Guess release page URLs from the config.

    Returns (soup, exact): the exact release page, or a page with a variants
    table that may list several versions (exact False), or (None, False).
    Raises ApkMirrorBlocked when the site stopped answering.
    """
    global _blocked_by_cloudflare
    version_parts = version.split('.')
    # Exact version, plus a trailing '.0' trim; never drop non-zero parts.
    depths = [len(version_parts)]
    if len(version_parts) >= 3 and version_parts[-1] == '0':
        depths.append(len(version_parts) - 1)

    fallback_soup = None
    # Consecutive raw network failures (timeouts/connection errors), as
    # opposed to real HTTP responses. A 404 means the guess was simply wrong.
    # Two timeouts in a row mean apkmirror.com is not responding for this
    # runner, so stop rather than spend 20s per remaining guess; the caller
    # falls through to the next configured source.
    consecutive_network_errors = 0
    for depth in depths:
        ver_str, ver_dot = _url_version_strings(version_parts, depth, build_number, build_format)
        version_checks = [version, version.replace('.', '-'), ver_str, ver_dot]
        if build_number:
            if build_format == 'build_suffix':
                version_checks.append(f"{version} build {build_number}")
                version_checks.append(f"{version.replace('.', '-')}-build-{build_number}")
            else:
                version_checks.append(f"{version}({build_number})")

        for url in _release_url_candidates(config, ver_str):
            if _blocked_by_cloudflare:
                raise ApkMirrorBlocked("APKMirror blocked this runner")
            logging.info(f"Checking potential release URL: {url}")
            try:
                response = _cf_get(url)
            except ApkMirrorBlocked:
                raise
            except Exception as e:
                logging.warning(f"Error checking {url}: {str(e)[:50]}")
                consecutive_network_errors += 1
                if consecutive_network_errors >= 2:
                    logging.warning(
                        "apkmirror.com is not responding (2 consecutive network "
                        "errors) - giving up on URL guessing for this build"
                    )
                    _blocked_by_cloudflare = True
                    raise ApkMirrorBlocked("apkmirror.com is not responding")
                continue
            consecutive_network_errors = 0
            if response.status_code == 404:
                logging.info(f"URL not found (404): {url}")
                continue
            if response.status_code != 200:
                logging.warning(f"URL {url} returned status {response.status_code}")
                continue
            soup = BeautifulSoup(response.content, "html.parser")
            if _is_exact_release_page(soup, version_checks):
                logging.info(f"✓ Correct version page found: {response.url}")
                return soup, True
            logging.warning(f"Page found but not a variant release for version {version}: {url}")
            if fallback_soup is None and soup.find('div', class_='variants-table') is not None:
                fallback_soup = soup
                logging.warning("Saved as fallback page (may list multiple versions)")
    return fallback_soup, False


def _find_release_page(app_name: str, version: str, config: dict, build_number: str | None,
                       build_format: str | None, scraped_url: str | None):
    """The release page for ``version``: (soup, exact) or (None, False).

    First ``scraped_url``, the release link listed on the app's main page
    (APKMirror's slugs often differ from config values, e.g. 'duolingo' vs
    'duolingo-language-lessons'), then URLs guessed from the config.
    Raises ApkMirrorBlocked when the site declined this runner.
    """
    if scraped_url:
        logging.info(f"Trying scraped release URL: {scraped_url}")
        try:
            response = _cf_get(scraped_url)
            if response.status_code == 200:
                soup = BeautifulSoup(response.content, "html.parser")
                if _has_version_token(soup.get_text(), version):
                    logging.info(f"✓ Scraped release page validated: {response.url}")
                    return soup, True
                logging.warning(f"Scraped URL returned page but version {version} not found in content")
        except ApkMirrorBlocked:
            raise
        except Exception as e:
            logging.warning(f"Error fetching scraped URL: {e}")

    # Once Cloudflare has challenged or rate-limited this runner, generated
    # URL probes cannot succeed: stop so the configured fallback runs at once.
    if _blocked_by_cloudflare:
        raise ApkMirrorBlocked("APKMirror blocked this runner")

    logging.info("Scraping didn't find the page, falling back to URL construction...")
    soup, exact = _probe_release_urls(config, version, build_number, build_format)
    if soup is not None and not exact:
        logging.warning(f"Using fallback page for {app_name} {version} (may contain multiple versions)")
    return soup, exact


def _is_header_row(row_text: str) -> bool:
    r = row_text.lower()
    return 'variant' in r and 'arch' in r


def _is_download_href(href: str) -> bool:
    return (('-android-apk-download' in href or href.rstrip('/').endswith('-download'))
            and not href.endswith('#disqus_thread'))


class _VariantPicker:
    """Chooses the best download row on a release page for one config."""

    def __init__(self, soup, config: dict, target_arch: str, version: str):
        self.config = config
        self.target_arch = (target_arch or 'universal').lower()
        self.raw_target_arch = target_arch
        self.version = version
        table = soup.find('div', class_='variants-table')
        rows = table.find_all('div', class_='table-row') if table else []
        if not rows:
            rows = [r for r in soup.find_all('div', class_='table-row')
                    if any(_is_download_href(a['href']) for a in r.find_all('a', href=True))]
        self.rows = rows

    def _row_matches(self, row_text: str, type_override: str | None = None, *,
                     ignore_dpi: bool = False, ignore_type: bool = False) -> bool:
        r = row_text.lower()
        if 'variant' in r and 'arch' in r and 'version' in r:
            return False  # header row

        c_type = (type_override if type_override is not None
                  else (self.config.get('type') or '')).lower()
        if not ignore_type and c_type and c_type not in r:
            return False

        t_arch = self.target_arch
        if t_arch in ('universal', 'noarch'):
            if not any(a in r for a in ('universal', 'noarch', 'arm64-v8a', 'armeabi-v7a', 'arm64', 'arm')):
                return False
        elif t_arch not in r and 'universal' not in r and 'noarch' not in r:
            return False

        if ignore_dpi:
            return True
        c_dpi = (self.config.get('dpi') or 'nodpi').lower()
        if c_dpi in ('nodpi', '120-640dpi', 'all', '') or c_dpi in r:
            return True  # all DPIs acceptable for universal/nodpi/bundle
        dpi_num = re.fullmatch(r'(\d+)dpi', c_dpi)
        if not dpi_num:
            return False
        target_dpi = int(dpi_num.group(1))
        return any(int(lo) <= target_dpi <= int(hi)
                   for lo, hi in re.findall(r'(\d+)-(\d+)dpi', r))

    @staticmethod
    def _row_link(row) -> str | None:
        for a in row.find_all('a', href=True):
            if _is_download_href(a['href']):
                return base_url + a['href']
        link = row.find('a', class_='accent_color')
        if link and 'href' in link.attrs and not link['href'].endswith('#disqus_thread'):
            return base_url + link['href']
        return None

    def _arch_priority(self, row_text: str) -> int:
        r = row_text.lower()
        t_arch = self.target_arch
        if t_arch not in ('universal', 'noarch'):
            return 0 if t_arch in r else 1
        if 'universal' in r or 'noarch' in r:
            return 0
        if 'arm64-v8a' in r or 'arm64' in r:
            return 1
        return 2

    @staticmethod
    def _android_priority(row_text: str) -> int:
        """Prefer the newest Android baseline a variant targets.

        Facebook ships one arm64 bundle per minimum Android version (Android 9+,
        Android 11+, ...). HushFacebook (and newer patches generally) only work
        on the newer packaging, so the highest "Android N+" row must win over
        the first row that merely matches the ABI. Unknown/missing values sort
        last (0) so an explicit version always takes precedence.
        """
        versions = [int(n) for n in re.findall(r"android\s*(\d+)", row_text.lower())]
        return -max(versions) if versions else 0

    def _version_code_priority(self, row_text: str) -> int:
        """Prefer the build whose versionCode the patch bundle declares.

        APKMirror can list several uploads for one version string (different
        rollouts, e.g. 707615019 and 707615136). Patching the wrong upload
        fails on missing structures, so an exact match with the CLI's
        ``versionCodes:`` wins; otherwise prefer the newest (highest) code.
        """
        # Cell text runs together (e.g. "...707615136Download"), so digits must
        # only be bounded by other digits, not by \b.
        codes = [int(n) for n in re.findall(r"(?<!\d)\d{6,10}(?!\d)", row_text)]
        preferred = utils.preferred_version_code(self.raw_target_arch)
        if preferred and preferred in codes:
            return -10**12
        return -(max(codes) if codes else 0)

    def best(self, require_version: bool = True, type_override: str | None = None, *,
             ignore_dpi: bool = False, ignore_type: bool = False) -> str | None:
        candidates = []
        for idx, row in enumerate(self.rows):
            row_text = row.get_text()
            if _is_header_row(row_text):
                continue
            if require_version and not _has_version_token(row_text, self.version):
                continue
            if not self._row_matches(row_text, type_override=type_override,
                                     ignore_dpi=ignore_dpi, ignore_type=ignore_type):
                continue
            link = self._row_link(row)
            if link:
                key = (self._arch_priority(row_text), self._android_priority(row_text),
                       self._version_code_priority(row_text), idx)
                candidates.append((key, link, row_text))
        if not candidates:
            return None
        _, link, row_text = min(candidates, key=lambda c: c[0])
        logging.info("APKMirror selected variant: %s", row_text.strip().replace("\n", " ")[:140])
        return link

    def choose(self, app_name: str, exact_page: bool) -> str | None:
        """Exact version first; on an exact release page, loosen step by step."""
        link = self.best(require_version=True)
        if link or not exact_page:
            return link
        config = self.config
        # An app that moved from standalone APKs to split APKM bundles.
        if (config.get('type') or '').lower() == 'apk':
            link = self.best(require_version=True, type_override='bundle')
            if link:
                logging.info(f"APKMirror: using BUNDLE variant for {app_name} {self.version}")
                return link
        # Row text may omit the version when the release title carries it.
        link = self.best(require_version=False)
        if link:
            return link
        # DPI is a soft preference: a row without the configured range still installs.
        link = self.best(require_version=False, ignore_dpi=True)
        if link:
            logging.warning(
                "APKMirror: no variant matched dpi %r for %s %s; selected on type+arch only",
                (config.get('dpi') or 'nodpi'), app_name, self.version,
            )
            return link
        # Some releases label split bundles as another type (APK vs BUNDLE).
        link = self.best(require_version=False, ignore_dpi=True, ignore_type=True)
        if link:
            logging.warning(
                "APKMirror: no variant matched type %r for %s %s; selected the best arch row",
                (config.get('type') or ''), app_name, self.version,
            )
        return link

    def log_rows(self) -> None:
        logging.info(f"APKMirror: inspected {len(self.rows)} variant row(s)")
        for idx, row in enumerate(self.rows[:8]):
            logging.info(f"  row {idx}: {row.get_text(' ', strip=True)[:160]}")


def _follow_download_page(variant_url: str) -> str | None:
    """Variant page -> download page -> the final download.php link."""
    try:
        response = _cf_get(variant_url)
        response.raise_for_status()
        size = len(response.content)
        logging.info(f"URL:{response.url} [{size}/{size}] -> Variant Page")
        sub_url = BeautifulSoup(response.content, "html.parser").find('a', class_='downloadButton')
        if not sub_url:
            return None
        response = _cf_get(base_url + sub_url['href'])
        response.raise_for_status()
        size = len(response.content)
        logging.info(f"URL:{response.url} [{size}/{size}] -> Download Page")
        button = BeautifulSoup(response.content, "html.parser").find('a', id='download-link')
        if button:
            return base_url + button['href']
    except Exception as e:
        logging.error(f"Error in download flow: {e}")
    return None


def get_download_link(version: str, app_name: str, config: dict, arch: str = None) -> str:
    global _blocked_by_cloudflare, _last_version_published_at
    _last_version_published_at = None
    _blocked_by_cloudflare = False
    _main_page_cache.clear()
    if not version:
        logging.error(f"No version provided for {app_name}")
        return None
    # Strip the variant suffix ("18.0.3.954559732-release-arm64-v8a" ->
    # "18.0.3.954559732"); the variant is used for filtering, not URLs.
    original_version = version
    want_prerelease = bool(_PRERELEASE.search(original_version))
    version = extract_base_version(version)
    if version != original_version:
        logging.info(f"Stripped variant from version: {original_version} -> {version}")

    target_arch = arch if (arch and arch != "universal") else config.get('arch', 'universal')
    criteria = [config['type'], target_arch, config['dpi']]

    version, build_number, build_format = _split_build_number(version, config)
    if _blocked_by_cloudflare:
        return None

    scraped_url = find_release_page_from_main(
        version, config, build_number, build_format, allow_prerelease=want_prerelease
    )
    try:
        soup, exact_page = _find_release_page(
            app_name, version, config, build_number, build_format, scraped_url)
    except ApkMirrorBlocked:
        return None
    if soup is None:
        logging.error(f"Could not find any release page for {app_name} {version}")
        return None
    if exact_page:
        _last_version_published_at = _extract_release_published_at(soup)

    picker = _VariantPicker(soup, config, target_arch, version)
    variant_url = picker.choose(app_name, exact_page)
    if not variant_url:
        logging.error(f"No variant found for {app_name} {version} with criteria {criteria}")
        picker.log_rows()
        return None
    return _follow_download_page(variant_url)


def get_architecture_criteria(arch: str) -> dict:
    """Map architecture names to APKMirror criteria"""
    arch_mapping = {
        "arm64-v8a": "arm64-v8a",
        "armeabi-v7a": "armeabi-v7a", 
        "universal": "universal"
    }
    return arch_mapping.get(arch, "universal")
    
def get_latest_version(app_name: str, config: dict) -> str:
    global _blocked_by_cloudflare
    _blocked_by_cloudflare = False
    # First try: get from main app page (e.g. /apk/org/name/)
    try:
        main_url = f"{base_url}/apk/{config['org']}/{config['name']}/"
        response = _cf_get(main_url)
        if response.status_code == 200:
            soup = BeautifulSoup(response.content, "html.parser")
            for h5 in soup.find_all("h5", class_="appRowTitle"):
                row_text = h5.get_text(strip=True)
                if any(skip in row_text.lower() for skip in ["wear os", "daydream", "automotive", "android tv", "beta", "alpha"]):
                    continue
                match = re.search(r'(\d+(\.\d+)+)', row_text)
                if match:
                    return match.group(1)
    except Exception:
        pass
    
    # Original method (keep exactly as you had it)
    url = f"{base_url}/uploads/?appcategory={config['name']}"
    
    response = _cf_get(url)
    response.raise_for_status()
    content_size = len(response.content)
    logging.info(f"URL:{response.url} [{content_size}/{content_size}] -> \"-\" [1]")
    soup = BeautifulSoup(response.content, "html.parser")

    app_rows = soup.find_all("div", class_="appRow")
    version_pattern = re.compile(r'\d+(\.\d+)*(-[a-zA-Z0-9]+(\.\d+)*)*')

    for row in app_rows:
        title_h5 = row.find("h5", class_="appRowTitle")
        if not title_h5 or not title_h5.a:
            continue
        version_text = title_h5.a.get_text(strip=True) or ""
        if "alpha" not in version_text.lower() and "beta" not in version_text.lower():
            match = version_pattern.search(version_text)
            if match:
                version = match.group()
                version_parts = version.split('.')
                base_version_parts = []
                for part in version_parts:
                    if part.isdigit():
                        base_version_parts.append(part)
                    else:
                        break
                if base_version_parts:
                    base_version = '.'.join(base_version_parts)
                    
                    # Check for build number in parentheses like "32.30.0(1575420)"
                    build_match = re.search(r'\((\d+)\)', version_text)
                    if build_match:
                        build_number = build_match.group(1)
                        return f"{base_version}({build_number})"
                    
                    return base_version

    return None
