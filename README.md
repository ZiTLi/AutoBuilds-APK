<div align="center">

# 🔧 AutoBuilds APK

[![Ежедневная сборка](https://img.shields.io/github/actions/workflow/status/ZiTLi/AutoBuilds-APK/patch.yml?label=Daily%20Build&style=for-the-badge)](https://github.com/ZiTLi/AutoBuilds-APK/actions/workflows/patch.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue?style=for-the-badge&logo=python)](https://www.python.org/)
[![Лицензия](https://img.shields.io/github/license/ZiTLi/AutoBuilds-APK?style=for-the-badge)](LICENSE)

**Патченные APK (Morphe / ReVanced), собранные и опубликованные GitHub Actions**

[🌐 Сайт со сборками](https://zitli.github.io/AutoBuilds-APK/) · [📦 Релизы](https://github.com/ZiTLi/AutoBuilds-APK/releases) · [▶️ Actions](https://github.com/ZiTLi/AutoBuilds-APK/actions)

</div>

---

## 🌐 Сайт

[**zitli.github.io/AutoBuilds-APK**](https://zitli.github.io/AutoBuilds-APK/) — каталог для ПК и Android.

- Строка на приложение: иконка, версия APK и патчей, дата, размер, кнопки **«Скачать»** (прямой APK) и **«Импорт»** (в [Obtainium](https://github.com/ImranR98/Obtainium)). Новые релизы сверху.
- Поиск и фильтры по каналу (AUTO / DEV), источнику патчей и категории; фильтры сохраняются в адресе.
- Импорт пачкой: все, отфильтрованные или отмеченные через «Выбрать».
- Страница приложения: описание, пакет, репозиторий патчей, «Что нового», включённые и выключенные патчи, прошлые версии.
- Переключатель темы ☀️/🌙. Иконки берутся из Google Play при деплое, иначе цветная буква.

## 📱 Приложения

Ежедневно (канал **AUTO**, ~04:47 по Киеву):

| Приложение | Патчи | Приложение | Патчи |
|---|---|---|---|
| YouTube | `rvx` | Reddit | `morphe` |
| YouTube Music | `rvx` | TikTok | `icysymmetra` |
| Google Photos | `akash-sriram` | WPS Office | `haigh` |

Вручную (канал **DEV**, 28 пар, workflow **Manual Patch and Update**):

| Приложение | Патчи | Приложение | Патчи |
|---|---|---|---|
| YouTube | `morphe` | YouTube Music | `morphe` |
| Instagram | `piko` | X | `piko-dev` |
| Threads | `chiggi`, `hushthreads` | Facebook | `hushfacebook` |
| Messenger | `hushmessenger` | Pinterest | `hushpinterest` |
| Discord | `venus` | Telegram | `rahul9999xda` |
| Viber | `hxreborn` | Truecaller | `heval`, `loki` |
| Twitch | `seythegamer` | SoundCloud | `2kshoka` |
| Prime Video | `semicoloncolonel` | Google Maps | `bearinmindcat` |
| Google News | `waylo` | Podcast | `waylo` |
| Proton VPN | `hxreborn` | Lightroom | `mightymich` |
| Nova Launcher | `dropped` | RAR | `rushiranpise` |
| Dialer | `taknok` | FX File Explorer | `heval` |
| Windy | `fakh` | XRecorder | `rimixyz` |

Полный список — [`patch-config.json`](patch-config.json), архитектуры (`arm64-v8a`, `armeabi-v7a`, `universal`) — [`arch-config.json`](arch-config.json).

## ⚙️ Как работает автосборка

Каждое приложение публикуется в свой релиз (APK + манифест с Package ID и версиями). Пара «версия приложения + версия патчей» в релизе — **нижняя граница**, ниже сборка не опускается никогда.

1. Сначала новейшая версия приложения с новейшими патчами, затем более старые версии приложения (не ниже опубликованной).
2. Если не вышло — предыдущие релизы патчей (до 20; для `"tag": "latest"` только стабильные), тоже не ниже опубликованных.
3. Та же пара повторно не публикуется: приложение пропускается, запуск остаётся зелёным. Исключение: вышла новая версия инструмента сборки (morphe-desktop, morphe-cli, revanced-cli, внутри них патчер). Тогда та же пара перевыпускается на новом инструменте.
4. Пара, на которой упали патчи, пишется в [`failed-pairs.json`](failed-pairs.json) вместе с версией инструмента и не пробуется до выхода новой версии приложения, патчей или инструмента (записи живут 60 дней). Ошибки скачивания не запоминаются.
   Журнал неудачных сборок для сайта (какой патч упал, ошибка, номер запуска, причина сборки, инструмент) пишется в [`build-failures.json`](build-failures.json): 60 дней, до 200 записей. Сводка по каждому приложению (что в релизе, что новейшее из версий приложения, патчей и инструмента, и почему выбрано ниже) — в [`build-report.json`](build-report.json).
5. Кеш загрузок `~/.cache/autobuilds` (3 последние версии APK, файлы патчей и CLI) переносится между запусками; `DOWNLOAD_CACHE=off` отключает.

APK качаются по очереди с APKMirror, APKPure, Aptoide, Uptodown, APKFab, AndroidAPKsBox, GitHub, Codeberg и APKCombo. Если зеркало отдаёт тот же `versionName` с другим `versionCode`, чем требуют патчи, берётся следующее.

**Галочки ручного запуска Auto Build:**

| Галочка | Что делает |
|---|---|
| `force_full_rebuild` | Пересобрать всё, даже ту же пару (ниже опубликованного всё равно нельзя). Пробует и пары из `failed-pairs.json`. |
| `updater` | Только с `force_full_rebuild`: разово встроить апдейтер во все пересобранные приложения. |
| `update_manual` | Заодно обновить DEV-сборки, у которых уже есть релиз; их доп. патчи (апдейтер) сохраняются. |

**Каналы.** Канал меняется только полем `"auto"` в `patch-config.json` (`true` — AUTO, `false` — DEV). `last_channel` обновляется сам и при смене канала вызывает пересборку. DEV-релизы: тег `dev-…`, суффикс `DEV` в названии, `-dev` в имени APK; Package ID тот же, переимпорт в Obtainium не нужен. Новая пара, опубликованная вручную, сама добавляется в конфиг с `"auto": false`.

**Changelog.** Описание релиза и «Что нового» берутся из последнего релиза репозитория патчей — с GitHub, Codeberg или GitLab. Репозитории инструментов (роль `tool`, `*-cli`, `*-desktop`, `*-manager`) пропускаются; нужный можно задать ролью `patch_changelog`. `"tag": ""` — новейший релиз включая пре-релизы, `"latest"` — только стабильный. Если changelog разбит по приложениям, остаётся раздел нужного приложения и общие разделы.

### Импорт в Obtainium

Каждое приложение отслеживается по странице `feed/<slug>.html` (источник HTML). `slug` — постоянное публичное имя пары: по умолчанию имя приложения, для второй сборки того же приложения задаётся полем `"slug"` в `patch-config.json` (например `youtube-morphe`). Источник патчей в публичные имена не входит: страница, тег `<slug>-v<версия>-v<патчи>`, APK `<slug>-v<версия>-v<патчи>[-dev].apk` и манифест `manifest[-dev]-<slug>.json` не меняются при смене источника, достаточно поменять `source` у пары. После смены источника нижней границей остаётся только версия приложения (номера патчей разных авторов не сравниваются). Obtainium читает страницу без JavaScript, берёт все `.apk`-ссылки, фильтрует по `apkFilterRegEx` и выбирает последнюю. Поэтому:

- адреса `feed/*.html` **не меняются** (они сохранены у пользователей);
- ссылка на текущий APK стоит прямо в HTML, других `.apk`-ссылок на странице нет (старые версии ведут на страницы релизов).

`scripts/build_site.py` проверяет это для каждой страницы; если проверка или весь скрипт упали, публикуются простые страницы из `update_obtainium.py`.

## 🛠️ Настройка

| Что | Где |
|---|---|
| Приложения и каналы | `patch-config.json` |
| Где качать APK | `apps/<платформа>/<app>.json` (пустой `version` = новейшая совместимая) |
| Источник патчей | `sources/<source>.json` (патчи — `"tag": ""`, CLI — `"latest"`) |
| Включить / выключить патчи | `patches/<app>-<source>.txt` (`+имя` / `-имя`) |
| Архитектуры | `arch-config.json` |
| Описание, категория, иконка на сайте | [`site/meta.json`](site/meta.json) (ключ `app` или `app-source`; `icon` перекрывает Google Play) |

**Выпадающий список ручной сборки** строится из `patch-config.json`: после правки конфига запустите `python scripts/generate_manual_targets.py` (меняет только блок `GENERATED TARGETS` в `manual-patch.yml`).

**Новое приложение:** добавьте `sources/<source>.json` (если нужно) и `apps/<платформа>/<app>.json`, затем запустите **Manual Patch and Update** с `custom_target` = `app:source`. После публикации пара сама попадает в `patch-config.json` (канал DEV), на сайт и в список Obtainium. **Удалить приложение:** workflow **Remove App**.

**Автообновление внутри приложения:** галочка `updater` в ручной сборке вторым проходом встраивает универсальный патч из [`updater-patch/`](updater-patch/README.md) — бейдж версии на экране и экран «О сборке» с установкой обновления из релизов. Подробности — в его README.

## 🔄 Workflows

| Workflow | Запуск | Назначение |
|---|---|---|
| **Auto Build and Release Morphe** (`patch.yml`) | ежедневно 04:47 Киев, вручную | Сборка канала AUTO, релизы, фиды Obtainium |
| **Manual Patch and Update** (`manual-patch.yml`) | вручную | Пара из выпадающего списка или любая через `custom_target`, выбор версии и архитектуры, без ограничений автосборки |
| **Deploy site and Obtainium feeds** (`deploy-pages.yml`) | push, после сборок | Сборка сайта и публикация на GitHub Pages |
| **Updater Patch** (`updater-patch.yml`) | изменения в `updater-patch/` | Сборка патча, тест на эмуляторах Android 8/11/15, релиз `updater-patch` |
| **Validate Build Channels** (`validate-channels.yml`) | push, PR | Проверка скриптов и тесты |
| **Remove App** (`remove-app.yml`) | вручную, `confirm` = `DELETE` | Полностью убирает приложение (`viber`) или одну пару (`youtube:morphe`): релизы и теги, `patch-config.json`, `arch-config.json`, конфиги скачивания, патчей и источника (если он больше никому не нужен), фиды, списки Obtainium, сайт, журналы, кеш загрузок |
| **Reset Releases** (`reset-releases.yml`) | вручную, `confirm` = `DELETE` | Удаляет все релизы и теги, кроме `updater-patch` (чистый старт) |

<details>
<summary>📁 Структура репозитория</summary>

```text
.github/workflows/    GitHub Actions
apps/<платформа>/      Откуда качать APK
sources/  patches/    Источники патчей и их параметры
src/                  Загрузка, кеш, патчинг, подпись
scripts/              Проверка обновлений, релизы, changelog, сайт
site/meta.json        Описания и категории для сайта
docs/                 GitHub Pages: assets/ и feed/ (фиды и страницы приложений)
updater-patch/        Патч автообновления (Morphe, .mpp)
tests/                Тесты (pytest)
keystore/             Ключ подписи
failed-pairs.json     Пары, на которых упали патчи
build-failures.json   Журнал неудачных сборок (страница ошибок на сайте)
build-report.json     Сводка: опубликовано vs новейшее и почему
obtainium-apps.json   Список для массового импорта в Obtainium
obtainium-status.json Текущие каналы приложений
```

</details>

<details>
<summary>💻 Локальная сборка</summary>

Нужны Python 3.11+, Java 21, Android SDK Build-Tools (`zipalign`, `apksigner`).

```bash
git clone https://github.com/ZiTLi/AutoBuilds-APK.git && cd AutoBuilds-APK
pip install -r requirements.txt
APP_NAME=youtube SOURCE=rvx ARCH=arm64-v8a python -m src
pip install pytest && python -m pytest tests   # тесты
```

| Переменная | Описание |
|---|---|
| `APP_NAME`, `SOURCE` | Пара из `patch-config.json` (обязательно) |
| `ARCH` | По умолчанию из `arch-config.json`, иначе `universal` |
| `CHANNEL` | `auto` (по умолчанию) или `dev` |
| `GITHUB_TOKEN` | Чтобы не упираться в лимиты GitHub API |
| `ANDROID_HOME` | Путь к Android SDK |
| `FLARESOLVERR_URL` | FlareSolverr для сайтов за Cloudflare (необязательно) |
| `DOWNLOAD_CACHE` | `off` — без кеша загрузок |

</details>

## ⚠️ Отказ от ответственности

Проект — инструмент автоматизации и не связан с Google, Morphe, ReVanced или издателями приложений. APK собираются из сторонних приложений и патчей: используйте на свой риск и соблюдайте их лицензии. Некоторым сборкам без root нужен GmsCore.

<div align="center">

**Если проект пригодился, поставьте ⭐**

</div>
