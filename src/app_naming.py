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


def _validate_version_fields(app_version: str, patch_version: str) -> None:
    for field, value in (("app_version", app_version), ("patch_version", patch_version)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")
        if "\n" in value or "\r" in value:
            raise ValueError(f"{field} must be a single-line string")


def build_release_title(app_name: str, app_version: str, patch_version: str) -> str:
    """Build the canonical title used for the GitHub release."""
    _validate_version_fields(app_version, patch_version)
    return f"{get_app_label(app_name)} {app_version.strip()} v{patch_version.strip()}"


def build_compact_version(app_version: str, patch_version: str) -> str:
    """Build the short "<app_version> v<patch_version>" string used for the
    APK's own versionName. Deliberately omits the app label (unlike
    build_release_title, which still carries it for the GitHub release
    title) - keep it that way, since Obtainium's version-extraction regex
    reconciles this exact string against what it reads from the APK."""
    _validate_version_fields(app_version, patch_version)
    return f"{app_version.strip()} v{patch_version.strip()}"
