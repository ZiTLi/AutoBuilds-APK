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

[**Открыть Obtainium и импортировать все 6 приложений](https://apps.obtainium.imranr.dev/redirect?r=obtainium%3A%2F%2Fapps%2F%255B%257B%2522id%2522%253A%2522com.google.android.youtube%2522%252C%2522url%2522%253A%2522https%253A%252F%252Fgithub.com%252FZiTLi%252FAutoBuilds-APK%2522%252C%2522author%2522%253A%2522ZiTLi%2522%252C%2522name%2522%253A%2522YouTube%2520(Anddea)%2522%252C%2522additionalSettings%2522%253A%2522%257B%255C%2522apkFilterRegEx%255C%2522%253A%255C%2522%255Eyoutube-v.*-anddea-v.*%255C%255C%255C%255C.apk%2524%255C%2522%252C%255C%2522autoApkFilterByArch%255C%2522%253Atrue%257D%2522%257D%252C%257B%2522id%2522%253A%2522com.google.android.apps.youtube.music%2522%252C%2522url%2522%253A%2522https%253A%252F%252Fgithub.com%252FZiTLi%252FAutoBuilds-APK%2522%252C%2522author%2522%253A%2522ZiTLi%2522%252C%2522name%2522%253A%2522YouTube%2520Music%2520(Anddea)%2522%252C%2522additionalSettings%2522%253A%2522%257B%255C%2522apkFilterRegEx%255C%2522%253A%255C%2522%255Eyoutube%255C%255C%255C%255C-music-v.*-anddea-v.*%255C%255C%255C%255C.apk%2524%255C%2522%252C%255C%2522autoApkFilterByArch%255C%2522%253Atrue%257D%2522%257D%252C%257B%2522id%2522%253A%2522cn.wps.moffice_eng%2522%252C%2522url%2522%253A%2522https%253A%252F%252Fgithub.com%252FZiTLi%252FAutoBuilds-APK%2522%252C%2522author%2522%253A%2522ZiTLi%2522%252C%2522name%2522%253A%2522WPS%2520Office%2520(GinaArena)%2522%252C%2522additionalSettings%2522%253A%2522%257B%255C%2522apkFilterRegEx%255C%2522%253A%255C%2522%255Ewps%255C%255C%255C%255C-office-v.*-ginarena-v.*%255C%255C%255C%255C.apk%2524%255C%2522%252C%255C%2522autoApkFilterByArch%255C%2522%253Atrue%257D%2522%257D%252C%257B%2522id%2522%253A%2522com.google.android.apps.photos%2522%252C%2522url%2522%253A%2522https%253A%252F%252Fgithub.com%252FZiTLi%252FAutoBuilds-APK%2522%252C%2522author%2522%253A%2522ZiTLi%2522%252C%2522name%2522%253A%2522Google%2520Photos%2520(Akash-Sriram)%2522%252C%2522additionalSettings%2522%253A%2522%257B%255C%2522apkFilterRegEx%255C%2522%253A%255C%2522%255Egoogle%255C%255C%255C%255C-photos-v.*-akash%255C%255C%255C%255C-sriram-v.*%255C%255C%255C%255C.apk%2524%255C%2522%252C%255C%2522autoApkFilterByArch%255C%2522%253Atrue%257D%2522%257D%252C%257B%2522id%2522%253A%2522com.google.android.youtube%2522%252C%2522url%2522%253A%2522https%253A%252F%252Fgithub.com%252FZiTLi%252FAutoBuilds-APK%2522%252C%2522author%2522%253A%2522ZiTLi%2522%252C%2522name%2522%253A%2522YouTube%2520(RVX)%2522%252C%2522additionalSettings%2522%253A%2522%257B%255C%2522apkFilterRegEx%255C%2522%253A%255C%2522%255Eyoutube-v.*-rvx-v.*%255C%255C%255C%255C.apk%2524%255C%2522%252C%255C%2522autoApkFilterByArch%255C%2522%253Atrue%257D%2522%257D%252C%257B%2522id%2522%253A%2522com.google.android.apps.youtube.music%2522%252C%2522url%2522%253A%2522https%253A%252F%252Fgithub.com%252FZiTLi%252FAutoBuilds-APK%2522%252C%2522author%2522%253A%2522ZiTLi%2522%252C%2522name%2522%253A%2522YouTube%2520Music%2520(RVX)%2522%252C%2522additionalSettings%2522%253A%2522%257B%255C%2522apkFilterRegEx%255C%2522%253A%255C%2522%255Eyoutube%255C%255C%255C%255C-music-v.*-rvx-v.*%255C%255C%255C%255C.apk%2524%255C%2522%252C%255C%2522autoApkFilterByArch%255C%2522%253Atrue%257D%2522%257D%255D)

Если ссылка не открывается автоматически, откройте её на Android-устройстве, где установлен Obtainium. Приложение должно показать экран подтверждения импорта.

[**Запасной вариант: скачать JSON-файл**](https://raw.githubusercontent.com/ZiTLi/AutoBuilds-APK/main/obtainium-apps.json) и импортировать его через **Obtainium → Import/Export → Import from file**.

В конфигурацию входят YouTube и YouTube Music от Anddea и RVX, WPS Office и Google Photos. Для каждой записи настроен отдельный фильтр APK по названию приложения и источнику патчей. Импорт добавляет источники в Obtainium, но не устанавливает APK автоматически.

YouTube Anddea/RVX и YouTube Music Anddea/RVX используют одинаковые package ID внутри каждой пары. Поэтому одновременно установить две сборки одного приложения нельзя — при переходе между источниками потребуется заменить установленную версию.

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
