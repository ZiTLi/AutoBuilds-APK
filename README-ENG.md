<div align="right">[🇷🇺 Русский](README.md) · 🇬🇧 **English**</div>

<div align="center">

# 🔧 Automated Android Build Pipeline

[![Daily Build](https://img.shields.io/github/actions/workflow/status/ZiTLi/AutoBuilds-APK/patch.yml?label=Daily%20Build&style=for-the-badge)](https://github.com/ZiTLi/AutoBuilds-APK/actions/workflows/patch.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue?style=for-the-badge&logo=python)](https://www.python.org/)
[![License](https://img.shields.io/github/license/ZiTLi/AutoBuilds-APK?style=for-the-badge)](LICENSE)

**Config-driven Android APK builds with GitHub Actions**

Multi-source · Multiple architectures · Automatic releases

</div>

---

## 📚 Contents

- [Quick start](#-quick-start)
- [Obtainium import](#-add-apps-to-obtainium)
- [Supported apps](#-supported-apps)
- [Features](#-features)
- [How it works](#-how-it-works)
- [Configuration](#️-configuration)
- [GitHub Actions](#-github-actions)
- [Local build](#-local-build)
- [Disclaimer](#️-disclaimer)

---

## ⚡ Quick start

Builds are published to the rolling [**latest release**](https://github.com/ZiTLi/AutoBuilds-APK/releases/tag/latest). The scheduled workflow runs daily at **06:00 UTC**. You can also start a build manually from the [Actions page](https://github.com/ZiTLi/AutoBuilds-APK/actions/workflows/patch.yml).

### Add apps to Obtainium

Use the bulk-import link on an Android device with [Obtainium](https://github.com/ImranR98/Obtainium) installed:

<div align="center">

### ➕ Import all configured apps into Obtainium

**[➕ Import all configured apps into Obtainium](obtainium://apps/%5B%7B%22id%22%3A%22com.google.android.youtube%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-(%3F!music-).*-anddea-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-.*-anddea-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.youtube%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20(RVX)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-(%3F!music-).*-rvx-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(RVX)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-.*-rvx-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22cn.wps.moffice_eng%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22WPS%20Office%20(GinaArena)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Ewps-office-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.photos%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22Google%20Photos%20(Akash-Sriram)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Egoogle-photos-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%5D)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-.*-anddea-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-.*-anddea-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.youtube%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20(RVX)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-rvx-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(RVX)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-rvx-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22cn.wps.moffice_eng%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22WPS%20Office%20(GinaArena)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Ewps-office-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.photos%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22Google%20Photos%20(Akash-Sriram)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Egoogle-photos-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%5D)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22cn.wps.moffice_eng%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22WPS%20Office%20(GinaArena)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Ewps-office-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.photos%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22Google%20Photos%20(Akash-Sriram)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Egoogle-photos-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%5D)**

</div>

Or import apps individually:

<details>
<summary>Import apps individually</summary>

- [YouTube (Anddea)](obtainium://app/%7B%22id%22%3A%22com.google.android.youtube%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D)
- [YouTube Music (Anddea)](obtainium://app/%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D)
- [WPS Office (GinaArena)](obtainium://app/%7B%22id%22%3A%22cn.wps.moffice_eng%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22WPS%20Office%20(GinaArena)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Ewps-office-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D)
- [Google Photos (Akash-Sriram)](obtainium://app/%7B%22id%22%3A%22com.google.android.apps.photos%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22Google%20Photos%20(Akash-Sriram)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Egoogle-photos-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D)

</details>

You can also [download the Obtainium configuration JSON](https://raw.githubusercontent.com/ZiTLi/AutoBuilds-APK/main/obtainium-apps.json) and import it from Obtainium's Import/Export screen.

YouTube and YouTube Music have separate Anddea and RVX profiles; their Obtainium filters keep the APK sources separate. You cannot install both variants of the same app side by side because they share the same package ID. Each entry points to this GitHub repository and filters release assets by the relevant build filename. Obtainium checks this repository for new builds and offers them as updates. The import opens a confirmation screen; it does not silently install apps.

### Supported apps

The current app/source list is maintained in [`patch-config.json`](patch-config.json). CPU architectures are configured in [`arch-config.json`](arch-config.json): `arm64-v8a`, `armeabi-v7a`, and `universal`, where supported.

---

## ✨ Features

- **Automated builds:** scheduled daily and manually triggerable.
- **Multiple patch sources:** each app can use its own configured patch repository.
- **Architecture-aware builds:** build targets are controlled per app.
- **Download fallbacks:** APK sources can fall back between APKMirror, APKPure, and Uptodown.
- **Incremental builds:** unchanged apps are carried forward; only apps requiring a rebuild are processed.
- **GitHub Releases:** APKs and `manifest.json` are published to this repository's `latest` release.
- **Signed APKs:** build outputs are signed before publication.

## 🧭 How it works

1. GitHub Actions reads `patch-config.json` and `arch-config.json`.
2. The update checker compares the current app and patch-source state with the release manifest.
3. Required app/architecture combinations are built.
4. Build records are merged into `manifest.json`.
5. New APKs and the manifest are uploaded to [GitHub Releases](https://github.com/ZiTLi/AutoBuilds-APK/releases/tag/latest).
6. APK assets no longer referenced by the manifest are removed after successful uploads.

APK files are release assets, **not files committed to Git history**. Publishing uses the workflow's built-in `GITHUB_TOKEN`; no GitLab account or token is needed.

## 🛠️ Repository layout

```text
.github/workflows/   GitHub Actions workflows
apps/                APK download-source definitions
patches/             Per-app patch option lists
sources/             Patch-source definitions
src/                 Build and download logic
scripts/             Update checks, build records and release publishing
patch-config.json    Enabled app/patch-source pairs
arch-config.json     Architecture matrix
obtainium-apps.json  Obtainium bulk-import configuration
requirements.txt     Python dependencies
```

## ⚙️ Configuration

### App and patch-source selection

Edit `patch-config.json`:

```json
{
  "patch_list": [
    { "app_name": "youtube", "source": "anddea" },
    { "app_name": "youtube-music", "source": "anddea" },
    { "app_name": "youtube", "source": "rvx" },
    { "app_name": "youtube-music", "source": "rvx" },
    { "app_name": "wps-office", "source": "ginarena" },
    { "app_name": "google-photos", "source": "akash-sriram" }
  ]
}
```

### Architectures

Edit `arch-config.json` to select supported targets for each app. The builder uses the configured architecture targets and its fallback policy; it does not label a lower-ABI APK as universal.

### Patch options

Files in `patches/` control patch inclusion and exclusion. A leading `+` forces inclusion; a leading `-` excludes an option.

## 🔄 Workflows

- **Auto Build and Release (`patch.yml`):** scheduled daily at 06:00 UTC and available through manual dispatch. It checks for updates, builds the required APKs and updates the rolling release.
- **Manual build (`manual-patch.yml`):** allows selected apps, architectures and versions to be built, with release publication controlled by the workflow inputs.

## 💻 Local build

<details>
<summary>Developer instructions</summary>

Requirements: Python 3.11+, Java 21, Android SDK Build-Tools (`zipalign` and `apksigner`), and the dependencies in `requirements.txt`.

```bash
git clone https://github.com/ZiTLi/AutoBuilds-APK.git
cd AutoBuilds-APK
pip install -r requirements.txt
APP_NAME=youtube SOURCE=anddea ARCH=arm64-v8a python -m src
```

</details>

## 🤝 Contributing

Issues and pull requests are welcome. Please test changes where possible and describe the affected app, patch source and architecture.

## ⚠️ Disclaimer

- This repository provides build automation; it is not affiliated with Google, the Morphe Team, or other app publishers.
- APKs are generated from third-party apps and patch sources. Use them at your own risk.
- You are responsible for complying with applicable licenses and terms. Do not redistribute software in ways that violate them.
- Some non-root builds may require the appropriate GmsCore implementation to function.

---

<div align="center">

**If this project is useful, consider giving it a ⭐**

</div>
