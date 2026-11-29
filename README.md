<div align="right">🇷🇺 **Русский** · [🇬🇧 English](README-ENG.md)</div>

<div align="center">

# 🔧 Автоматическая сборка Android-приложений

[![Ежедневная сборка](https://img.shields.io/github/actions/workflow/status/ZiTLi/AutoBuilds-APK/patch.yml?label=Daily%20Build&style=for-the-badge)](https://github.com/ZiTLi/AutoBuilds-APK/actions/workflows/patch.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue?style=for-the-badge&logo=python)](https://www.python.org/)
[![Лицензия](https://img.shields.io/github/license/ZiTLi/AutoBuilds-APK?style=for-the-badge)](LICENSE)

**Автоматическая сборка Android APK через GitHub Actions**

Несколько источников патчей · Разные архитектуры · Автоматическая публикация

</div>

---

## 📚 Содержание

- [Быстрый старт](#-быстрый-старт)
- [Импорт в Obtainium](#-добавление-приложений-в-obtainium)
- [Поддерживаемые приложения](#-поддерживаемые-приложения)
- [Возможности](#-возможности)
- [Как это работает](#-как-это-работает)
- [Настройка](#️-настройка)
- [GitHub Actions](#-github-actions)
- [Локальная сборка](#-локальная-сборка)
- [Отказ от ответственности](#️-отказ-от-ответственности)

---

## ⚡ Быстрый старт

Готовые сборки публикуются в [**последнем релизе**](https://github.com/ZiTLi/AutoBuilds-APK/releases/tag/latest). Автоматическая сборка запускается ежедневно в **06:00 UTC**. Также её можно запустить вручную на [странице Actions](https://github.com/ZiTLi/AutoBuilds-APK/actions/workflows/patch.yml).

### Добавление приложений в Obtainium

<div align="center">

### ➕ Импортировать все настроенные приложения в Obtainium

**[➕ Импортировать все настроенные приложения в Obtainium](obtainium://apps/%5B%7B%22id%22%3A%22com.google.android.youtube%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-(%3F!music-).*-anddea-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-.*-anddea-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.youtube%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20(RVX)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-(%3F!music-).*-rvx-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(RVX)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-.*-rvx-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22cn.wps.moffice_eng%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22WPS%20Office%20(GinaArena)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Ewps-office-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.photos%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22Google%20Photos%20(Akash-Sriram)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Egoogle-photos-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%5D)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-.*-anddea-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-.*-anddea-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.youtube%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20(RVX)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-rvx-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(RVX)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-rvx-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22cn.wps.moffice_eng%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22WPS%20Office%20(GinaArena)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Ewps-office-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.photos%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22Google%20Photos%20(Akash-Sriram)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Egoogle-photos-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%5D)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22cn.wps.moffice_eng%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22WPS%20Office%20(GinaArena)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Ewps-office-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%2C%7B%22id%22%3A%22com.google.android.apps.photos%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22Google%20Photos%20(Akash-Sriram)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Egoogle-photos-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D%5D)**

</div>

Или импортировать приложения по отдельности:

<details>
<summary>Импортировать приложения по отдельности</summary>

- [YouTube (Anddea)](obtainium://app/%7B%22id%22%3A%22com.google.android.youtube%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D)
- [YouTube Music (Anddea)](obtainium://app/%7B%22id%22%3A%22com.google.android.apps.youtube.music%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22YouTube%20Music%20(Anddea)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Eyoutube-music-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D)
- [WPS Office (GinaArena)](obtainium://app/%7B%22id%22%3A%22cn.wps.moffice_eng%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22WPS%20Office%20(GinaArena)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Ewps-office-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D)
- [Google Photos (Akash-Sriram)](obtainium://app/%7B%22id%22%3A%22com.google.android.apps.photos%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FZiTLi%2FAutoBuilds-APK%22%2C%22author%22%3A%22ZiTLi%22%2C%22name%22%3A%22Google%20Photos%20(Akash-Sriram)%22%2C%22additionalSettings%22%3A%22%7B%5C%22apkFilterRegEx%5C%22%3A%5C%22%5Egoogle-photos-.*%5C%5C%5C%5C.apk%24%5C%22%2C%5C%22autoApkFilterByArch%5C%22%3Atrue%7D%22%7D)

</details>

Также можно [скачать JSON-конфигурацию Obtainium](https://raw.githubusercontent.com/ZiTLi/AutoBuilds-APK/main/obtainium-apps.json) и импортировать её через раздел Import/Export в Obtainium.

Для YouTube и YouTube Music Anddea и RVX добавлены отдельными профилями: фильтры Obtainium не смешивают APK разных источников. Установить одновременно две версии одного приложения нельзя — они используют одинаковый package ID. Каждая запись отслеживает этот GitHub-репозиторий и отбирает APK по имени файла соответствующей сборки. Obtainium будет проверять наличие новых сборок и предлагать обновления. При переходе по ссылке появится подтверждение импорта — приложения не устанавливаются автоматически.

### Поддерживаемые приложения

Актуальный список приложений и источников патчей находится в [`patch-config.json`](patch-config.json). Поддерживаемые архитектуры настраиваются в [`arch-config.json`](arch-config.json): `arm64-v8a`, `armeabi-v7a` и `universal`, если для приложения доступна соответствующая сборка.

---

## ✨ Возможности

- **Автоматическая сборка:** ежедневно по расписанию или вручную.
- **Несколько источников патчей:** для каждого приложения задаётся собственный источник.
- **Сборки под разные архитектуры:** целевые архитектуры настраиваются отдельно для приложений.
- **Резервные источники APK:** загрузчик может переключаться между APKMirror, APKPure и Uptodown.
- **Инкрементальная сборка:** неизменившиеся приложения сохраняются в релизе; пересобираются только те, которым требуется обновление.
- **GitHub Releases:** APK и `manifest.json` публикуются в релиз этого репозитория с тегом `latest`.
- **Подпись APK:** готовые файлы подписываются перед публикацией.

## 🧭 Как это работает

1. GitHub Actions считывает `patch-config.json` и `arch-config.json`.
2. Скрипт проверки обновлений сравнивает версии приложений и состояние источников патчей с манифестом релиза.
3. Собираются только необходимые сочетания приложения и архитектуры.
4. Данные сборок объединяются в `manifest.json`.
5. Новые APK и манифест загружаются в [GitHub Releases](https://github.com/ZiTLi/AutoBuilds-APK/releases/tag/latest).
6. APK, на которые больше не ссылается манифест, удаляются после успешной загрузки новых файлов.

APK хранятся как вложения релиза, **а не в истории Git**. Для публикации используется встроенный `GITHUB_TOKEN`; аккаунт и токен GitLab не нужны.

## 🛠️ Структура репозитория

```text
.github/workflows/   Сценарии GitHub Actions
apps/                Настройки источников APK
patches/             Списки параметров патчей для приложений
sources/             Настройки источников патчей
src/                 Основная логика загрузки и сборки
scripts/             Проверка обновлений, записи сборок и публикация релиза
patch-config.json    Список приложений и источников патчей
arch-config.json     Матрица архитектур
obtainium-apps.json  Конфигурация для массового импорта в Obtainium
requirements.txt     Зависимости Python
```

## ⚙️ Настройка

### Выбор приложений и источников патчей

Измените `patch-config.json`:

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

### Архитектуры

В `arch-config.json` указываются целевые архитектуры для каждого приложения. Сборщик использует заданные варианты и предусмотренный порядок резервного перехода между архитектурами. APK с более узкой архитектурой не выдаётся за универсальную сборку.

### Параметры патчей

Файлы в `patches/` определяют, какие патчи включать или исключать. Символ `+` в начале строки принудительно включает параметр, а `-` исключает его.

## 🔄 GitHub Actions

- **Auto Build and Release (`patch.yml`):** запускается ежедневно в 06:00 UTC или вручную. Проверяет обновления, собирает необходимые APK и обновляет общий релиз.
- **Manual build (`manual-patch.yml`):** позволяет выбрать приложения, архитектуры и версии; публикация в релиз зависит от параметров запуска.

## 💻 Локальная сборка

<details>
<summary>Инструкция для разработчиков</summary>

Требования: Python 3.11+, Java 21, Android SDK Build-Tools (`zipalign` и `apksigner`), а также зависимости из `requirements.txt`.

```bash
git clone https://github.com/ZiTLi/AutoBuilds-APK.git
cd AutoBuilds-APK
pip install -r requirements.txt
APP_NAME=youtube SOURCE=anddea ARCH=arm64-v8a python -m src
```

</details>

## 🤝 Участие в проекте

Предложения, сообщения об ошибках и Pull Request приветствуются. По возможности проверяйте изменения и указывайте, какого приложения, источника патчей и архитектуры они касаются.

## ⚠️ Отказ от ответственности

- Репозиторий предоставляет инструменты автоматизации сборки и не связан с Google, командой Morphe или другими издателями приложений.
- APK создаются из сторонних приложений и источников патчей. Используйте их на свой риск.
- Вы самостоятельно отвечаете за соблюдение лицензий и условий использования. Не распространяйте программы с нарушением этих условий.
- Для работы некоторых сборок без root могут потребоваться соответствующие компоненты GmsCore.

---

<div align="center">

**Если проект оказался полезен, поставьте ⭐**

</div>
