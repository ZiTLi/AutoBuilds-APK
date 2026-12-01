"""Canonical application display names shared by APKs and GitHub releases."""

APP_LABELS = {
    "wps-office": "WPS Office",
    "google-photos": "Google Photos",
    "youtube": "YouTube",
    "youtube-music": "YouTube Music",
    "tiktok": "TikTok",
}


def get_app_label(app_name: str) -> str:
    """Return the canonical display name used in dedicated release titles."""
    if not isinstance(app_name, str) or not app_name.strip():
        raise ValueError("app_name must be a non-empty string")
    key = app_name.strip()
    return APP_LABELS.get(key, key.replace("-", " ").title())


def build_release_title(app_name: str, app_version: str, patch_version: str) -> str:
    """Build the canonical title shared by GitHub releases and APK versionName."""
    for field, value in (("app_version", app_version), ("patch_version", patch_version)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")
        if "\n" in value or "\r" in value:
            raise ValueError(f"{field} must be a single-line string")
    return f"{get_app_label(app_name)} {app_version.strip()} v{patch_version.strip()}"
