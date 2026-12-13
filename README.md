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
- Поиск и фильтры по каналу (Release / Pre-release), источнику патчей и категории; фильтры сохраняются в адресе.
- Импорт пачкой: все, отфильтрованные или отмеченные через «Выбрать».
- Страница приложения: описание, пакет, репозиторий патчей, «Что нового», включённые и выключенные патчи, прошлые версии.
- Статус сборок — в закреплённой верхней панели; отчёт показывает последние 20 результатов с датой и временем и переключается между общей лентой и группировкой по приложениям.
- Переключатель темы ☀️/🌙. Иконки берутся из Google Play при деплое, иначе цветная буква.

## 📱 Приложения

Ежедневно (канал **Release**, ~04:47 по Киеву):

| Приложение | Патчи | Приложение | Патчи |
|---|---|---|---|
| YouTube | `rvx` | Reddit | `morphe` |
| YouTube Music | `rvx` | TikTok | `icysymmetra` |
| Google Photos | `akash-sriram` | WPS Office | `haigh` |

Ещё около сотни пар «приложение:источник» — в канале **Pre-release**, собираются вручную. Полный список — [`patch-config.json`](patch-config.json), архитектуры (`arm64-v8a`, `armeabi-v7a`, `universal`) — [`arch-config.json`](arch-config.json).

## ⚙️ Как работает автосборка

Каждое приложение публикуется в свой релиз (APK + манифест с Package ID и версиями). Пара «версия приложения + версия патчей» в релизе — **нижняя граница**, ниже сборка не опускается никогда.

1. Сначала новейшая версия приложения с новейшими патчами, затем более старые версии приложения (не ниже опубликованной).
2. Если не вышло — предыдущие релизы патчей (до 20; для `"tag": "latest"` только стабильные), тоже не ниже опубликованных.
3. Та же пара повторно не публикуется: приложение пропускается, запуск остаётся зелёным. Исключение: вышла новая версия инструмента сборки (morphe-desktop, morphe-cli, revanced-cli, внутри них патчер). Тогда та же пара перевыпускается на новом инструменте.
4. Пара, на которой упали патчи, пишется в [`failed-pairs.json`](failed-pairs.json) вместе с версией инструмента и не пробуется до выхода новой версии приложения, патчей или инструмента (записи живут 60 дней). Ошибки скачивания не запоминаются.
   Журнал неудачных сборок для сайта (какой патч упал, ошибка, номер запуска, причина сборки, инструмент) пишется в [`build-failures.json`](build-failures.json): 60 дней, до 200 записей. Сводка по каждому приложению (что в релизе, что новейшее из версий приложения, патчей и инструмента, и почему выбрано ниже) и история последних 20 результатов сборки — в [`build-report.json`](build-report.json). На странице отчёта историю можно переключать между общей лентой и группировкой по приложениям.
5. Кеш загрузок `~/.cache/autobuilds` (3 последние версии APK, файлы патчей и CLI) переносится между запусками; `DOWNLOAD_CACHE=off` отключает.

APK качаются по очереди с APKMirror, APKPure, Aptoide, Uptodown, APKFab, AndroidAPKsBox, GitHub, Codeberg и APKCombo. Если зеркало отдаёт тот же `versionName` с другим `versionCode`, чем требуют патчи, берётся следующее.

**Галочки ручного запуска Auto Build:**

| Галочка | Что делает |
|---|---|
| `force_full_rebuild` | Пересобрать всё, даже ту же пару (ниже опубликованного всё равно нельзя). Пробует и пары из `failed-pairs.json`. |
| `updater` | Только с `force_full_rebuild`: разово встроить апдейтер во все пересобранные приложения. |
| `update_manual` | Заодно обновить Pre-release-сборки, у которых уже есть релиз; их доп. патчи (апдейтер) сохраняются. |

**Каналы.** Канал меняется только полем `"channel"` в `patch-config.json` (`"release"` — Release, `"prerelease"` — Pre-release; старое поле `"auto": true/false` тоже понимается). `last_channel` обновляется сам и при смене канала вызывает пересборку. Pre-release — это обычный релиз GitHub с отметкой «Pre-release»: тег, название, имя APK и манифеста те же, что у Release (`rar-v7.23.build134-v1.23.1`, `rar-v7.23.build134-v1.23.1.apk`, `manifest-rar.json`). При смене канала с теми же версиями публикуется тот же релиз, меняется только отметка. Старые релизы с тегом `dev-…` и `-dev` в имени APK по-прежнему считаются Pre-release. Package ID тот же, переимпорт в Obtainium не нужен. Новая пара, опубликованная вручную, сама добавляется в конфиг с `"channel": "prerelease"`. Старые значения `auto` / `dev` в манифестах, журналах и отчётах читаются как `release` / `prerelease`.

**Changelog.** Описание релиза и «Что нового» берутся из последнего релиза репозитория патчей — с GitHub, Codeberg или GitLab. Репозитории инструментов (роль `tool`, `*-cli`, `*-desktop`, `*-manager`) пропускаются; нужный можно задать ролью `patch_changelog`. `"tag": ""` — новейший релиз включая пре-релизы, `"latest"` — только стабильный. Если changelog разбит по приложениям, остаётся раздел нужного приложения и общие разделы.

### Импорт в Obtainium

Каждое приложение отслеживается по странице `feed/<slug>.html` (источник HTML). `slug` — постоянное публичное имя пары: по умолчанию имя приложения, для второй сборки того же приложения задаётся полем `"slug"` в `patch-config.json` (например `youtube-morphe`). Источник патчей в публичные имена не входит: страница, тег `<slug>-v<версия>-v<патчи>`, APK `<slug>-v<версия>-v<патчи>.apk` и манифест `manifest-<slug>.json` не меняются при смене источника, достаточно поменять `source` у пары. После смены источника нижней границей остаётся только версия приложения (номера патчей разных авторов не сравниваются). Obtainium читает страницу без JavaScript, берёт все `.apk`-ссылки, фильтрует по `apkFilterRegEx` и выбирает последнюю. Поэтому:

- адреса `feed/*.html` **не меняются** (они сохранены у пользователей);
- ссылка на текущий APK стоит прямо в HTML, других `.apk`-ссылок на странице нет (старые версии ведут на страницы релизов).

`scripts/build_site.py` проверяет это для каждой страницы; если проверка или весь скрипт упали, публикуются простые страницы из `update_obtainium.py`.

## 🛠️ Настройка

| Что | Где |
|---|---|
| Приложения и каналы | `patch-config.json` |
| Где качать APK | `apps/<платформа>/<app>.json` (пустой `version` = новейшая совместимая; `apps/telegram/` — из Telegram-канала, см. [Telegram](#️-telegram)) |
| Источник патчей | `sources/<source>.json` (патчи — `"tag": ""`, CLI — `"latest"`) |
| Включить / выключить патчи | `patches/<app>-<source>.txt` (`+имя` / `-имя`) |
| Архитектуры | `arch-config.json` |
| Описание, категория, иконка на сайте | [`site/meta.json`](site/meta.json) (ключ `app` или `app-source`; `icon` перекрывает Google Play) |

**Новое приложение:** добавьте `sources/<source>.json` (если нужно) и `apps/<платформа>/<app>.json`, затем запустите **Manual Patch and Update** с `custom_target` = `app:source`. После публикации пара сама попадает в `patch-config.json` (канал Pre-release), на сайт и в список Obtainium. **Удалить приложение:** workflow **Remove App**.

**Автообновление внутри приложения:** галочка `updater` в ручной сборке вторым проходом встраивает универсальный патч из [`updater-patch/`](updater-patch/README.md) — бейдж версии на экране и экран «О сборке» с установкой обновления из релизов. Подробности — в его README.

## ✈️ Telegram

Две вещи: **источник APK** (сборки, которые выходят только в Telegram-канале, например бета Plus Messenger из [@plusmsgrupdates](https://t.me/plusmsgrupdates)) и **посты о новых сборках** в [@AutoBuildsAPK](https://t.me/AutoBuildsAPK) с прикреплённым APK.

### Где настраивается

| Что | Где |
|---|---|
| Ключи (один раз) | `TG_SESSION` — только в **Environment `telegram`** (см. ниже). `TG_API_ID`, `TG_API_HASH`, `TG_BOT_TOKEN` — обычные секреты репозитория (Settings → Secrets and variables → Actions) |
| Включить / выключить посты, куда постить | [`telegram-notify.json`](telegram-notify.json): `"enabled": true/false`, `"chat": "@AutoBuildsAPK"` |
| Откуда качать APK | `apps/telegram/<app>.json`: `channel` (без `@`), `file_pattern` (имя файла, группа `version`), `scan_limit` |

Посты идут для **всех** приложений, в том числе новых. Пост уходит, когда опубликована сборка, у которой изменилось хоть что-то: приложение, патчи, Updater или инструмент. Сбой Telegram публикацию не ломает: в логе будет только предупреждение.

### Первая настройка

1. **api_id и api_hash:** [my.telegram.org](https://my.telegram.org) → API development tools → создать приложение. Добавьте секреты `TG_API_ID` и `TG_API_HASH`.
2. **Environment `telegram`:** Settings → Environments → New environment → `telegram`. В нём: *Deployment branches and tags* → **Selected branches** → только `main`. Секрет `TG_SESSION` кладётся **в этот Environment** (Environment secrets), а не в общие секреты репозитория. Тогда его не получит ни один job, кроме `fetch-telegram`, и ни одна другая ветка.
3. **Сессия (`TG_SESSION`), только на своём компьютере:**
   ```
   pip install telethon==1.46.0
   python scripts/telegram_login.py
   ```
   Код из Telegram и пароль 2FA вводятся только там. Скопируйте напечатанную строку в секрет `TG_SESSION`, больше её никуда не вставляйте.
4. **Бот (`TG_BOT_TOKEN`):** [@BotFather](https://t.me/BotFather) → `/newbot`, токен в секрет `TG_BOT_TOKEN`. Добавьте бота **администратором** канала @AutoBuildsAPK с правом публикации.

### Безопасность

- `TG_SESSION` — это вход в ваш **личный** аккаунт, и 2FA её не защищает. Сессия используется только для чтения канала-источника. Посты отправляет бот.
- Сессию получает только отдельный job **`fetch-telegram`**: своя виртуальная машина, только код этого репозитория, Environment `telegram` только для `main`. Он скачивает APK и отдаёт сборке артефактом. Job со сборкой (там работают сторонние CLI и патчи) секретов Telegram не получает и работает с токеном **только на чтение** (`contents: read`, без сохранённых git-учётных данных). Что нужно записать в репозиторий после ручной сборки (конфигурация нового приложения), коммитит отдельный job `persist-config` после проверки по белому списку путей. В логи сессия не пишется.
- **Отозвать:** Telegram → Настройки → Устройства → «AutoBuilds CI» → Завершить сеанс. После этого сделайте новую сессию (шаг 3). Бота отзывают в @BotFather (`/revoke`).
- **Защитите `main`:** Settings → Rules → Rulesets → New branch ruleset → цель `main`: *Restrict deletions*, *Block force pushes*, *Require a pull request before merging*, *Require status checks to pass* (`Validate Build Channels`). В **Bypass list** добавьте **GitHub Actions** (иначе автосборка не сможет коммитить данные в `main`) и себя. Без защиты `main` любой, кто получил запись в репозиторий, может изменить код, который получит сессию.
- Форки и pull request из форков секретов не получают. Включите Settings → Actions → General → **«Require approval for all external contributors»**.
- Не вливайте чужие PR, которые меняют `.github/workflows/`, `src/telegram*.py` или `scripts/*telegram*.py`, не прочитав их.

## 🔄 Workflows

| Workflow | Запуск | Назначение |
|---|---|---|
| **Auto Build and Release Morphe** (`patch.yml`) | ежедневно 04:47 Киев, вручную | Сборка канала Release, релизы, фиды Obtainium |
| **Manual Patch and Update** (`manual-patch.yml`) | вручную | Любая пара `app:source`, выбор версии и архитектуры, без ограничений автосборки |
| **Deploy site and Obtainium feeds** (`deploy-pages.yml`) | push, после сборок | Сборка сайта и публикация на GitHub Pages |
| **Updater Patch** (`updater-patch.yml`) | изменения в `updater-patch/` | Сборка патча, тест на эмуляторах Android 8/11/15, релиз `updater-patch` |
| **Validate Build Channels** (`validate-channels.yml`) | push, PR | Проверка скриптов и тесты |
| **Remove App** (`remove-app.yml`) | вручную, `confirm` = `DELETE` | Полностью убирает приложение (`viber`) или одну пару (`youtube:morphe`): релизы и теги, `patch-config.json`, `arch-config.json`, конфиги скачивания, патчей и источника (если он больше никому не нужен), фиды, списки Obtainium, сайт, журналы, кеш загрузок |
| **Reset Releases** (`reset-releases.yml`) | вручную: `cleanup_old` + `CLEANUP` или `full_reset` + `DELETE` | `cleanup_old` оставляет по последнему релизу на приложение и канал, `full_reset` удаляет все релизы и теги, кроме `updater-patch` (чистый старт). Оба режима удаляют и временные тестовые релизы Updater Patch (`updater-ci-<run id>`) с их тегами, если их запуск уже закончился |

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
build-report.json     Сводка сборок и история последних 20 результатов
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
| `CHANNEL` | `release` — Release (по умолчанию) или `prerelease` — Pre-release (старые `auto` / `dev` тоже понимаются) |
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
