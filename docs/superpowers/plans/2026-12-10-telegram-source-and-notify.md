# Telegram: источник APK и уведомления — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Скачивать бету Plus Messenger из Telegram-канала под личной сессией и постить каждую новую публикацию с APK в `@AutoBuildsAPK` ботом.

**Architecture:** Новая платформа скачивания `telegram` (`src/telegram.py`) подключается первой в `download_methods`, но работает только для приложений с `apps/telegram/<app>.json`. Уведомления — чистый модуль форматирования `src/telegram_notify.py` + CLI `scripts/notify_telegram.py`, вызываемый после публикации в `patch.yml` и `manual-updater.yml`. Версии инструмента и Updater прокидываются build_meta → build record → manifest → feed, чтобы следующий пост знал «было».

**Tech Stack:** Python 3.11, Telethon 1.46.0 (MTProto), pytest 9.2.0, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-10-telegram-source-and-notify-design.md`

## Global Constraints

- `telethon==1.46.0` точной версией в `requirements.txt`.
- Секреты: `TG_API_ID`, `TG_API_HASH`, `TG_SESSION` (личная сессия), `TG_BOT_TOKEN` — секреты репозитория; передаются только в `env:` шага, которому нужны. `TG_SESSION` — только шаги сборки; `TG_BOT_TOKEN` — только шаги уведомления.
- Никогда не печатать и не писать на диск значение `TG_SESSION`/`TG_BOT_TOKEN`; не логировать объект клиента.
- Нет секрета → пропуск с `logging.warning`/`::warning::`, без падения.
- Личная сессия только читает канал-источник; все отправки — ботом.
- Ошибка уведомления никогда не роняет публикацию (`continue-on-error: true` + `|| echo "::warning::…"`).
- Пре-релизы в постах не помечаются.
- Дата поста — Europe/Kyiv, формат `dd.mm.yy`.
- Ссылки: репо `https://github.com/ZiTLi/AutoBuilds-APK`, сайт `https://zitli.github.io/AutoBuilds-APK/`, страница `https://zitli.github.io/AutoBuilds-APK/feed/<slug>.html`.
- Конфиг уведомлений `telegram-notify.json`: `{"enabled": true, "chat": "@AutoBuildsAPK"}`.
- Тесты запускать: `python -m pytest tests -q` (локально — в venv, системный pip не собирает `pyaes`).

## Review Focus

1. Приложение без `apps/telegram/<app>.json` — платформа `telegram` не трогает сеть и не синтезирует конфиг (иначе личная сессия дёргается для всех ~40 приложений). → тест в Task 1.
2. Сообщения канала без файла / с файлом другого имени / несколько файлов одной версии — берётся самый свежий совпавший документ, остальные игнорируются. → тест в Task 1.
3. Старый фид без `updater_version`/`tool_version` (первый пост после внедрения) — строки без стрелки, пост отправляется. → тест в Task 3.
4. Подпись длиннее 1024 символов (длинное описание) — текст отдельным сообщением, файл ответом. → тест в Task 3 (`split_caption`).
5. `enabled: false`, отсутствующий/битый `telegram-notify.json`, нет `TG_BOT_TOKEN` — ничего не отправляется, код выхода 0. → тест в Task 3.

---

### Task 1: Платформа скачивания `telegram`

**Files:**
- Create: `src/telegram.py`, `apps/telegram/plus-messenger.json`, `tests/test_telegram_source.py`
- Modify: `requirements.txt` (добавить `telethon==1.46.0`), `src/downloader.py` (импорт, `download_telegram`, ветка в `download_platform`), `src/__main__.py:374` (`download_telegram` первым), `tests/test_source_fallback.py:30` (`METHOD_NAMES` + `"download_telegram"` первым)

**Interfaces:**
- Produces:
  - `telegram.version_from_name(file_name: str, pattern: str) -> str | None` — группа `version` из `re.match(pattern, file_name)`.
  - `telegram.find_messages(app_name: str, config: dict) -> list[tuple[str, object]]` — `[(version, message)]`, новые первыми, один (самый свежий) на версию; пусто без секретов.
  - `telegram.get_latest_version(app_name, config) -> str | None`
  - `telegram.get_version_published_at(version, app_name, config) -> str | None` — ISO-дата сообщения.
  - `telegram.download(version: str, app_name: str, config: dict) -> Path | None` — файл в текущей папке под оригинальным именем.
  - `telegram.has_config(app_name: str) -> bool` — существует ли `apps/telegram/<app>.json`.
  - `telegram._client()` — `TelegramClient(StringSession(TG_SESSION), int(TG_API_ID), TG_API_HASH, device_model="AutoBuilds CI")` или `None`, если любой секрет пуст. Единственная точка, читающая секреты; тесты подменяют её.
  - `downloader.download_telegram(app_name, cli, patches, arch=None, override_version=None)` — та же сигнатура, что `download_apkmirror`.

`apps/telegram/plus-messenger.json`:
```json
{"channel": "plusmsgrupdates", "file_pattern": "^beta_plus-.*-(?P<version>\\d+(?:\\.\\d+){3})-\\d+\\.apk$", "scan_limit": 200, "package": "org.telegram.plus", "arch": "arm64-v8a + armeabi-v7a", "version": ""}
```

- [ ] **Step 1: Write failing tests** (`tests/test_telegram_source.py`, клиент — фейк с `iter_messages(channel, limit)` и `download_media(msg, file)`, сообщения — `SimpleNamespace(file=SimpleNamespace(name=...), date=datetime(...))`)

```python
PAT = r"^beta_plus-.*-(?P<version>\d+(?:\.\d+){3})-\d+\.apk$"

def test_version_from_name():
    assert telegram.version_from_name("beta_plus-armHockey-13.4.6.0-22828.apk", PAT) == "13.4.6.0"
    assert telegram.version_from_name("plus-13.4.6.0.apk", PAT) is None

def test_find_messages_newest_per_version_skips_non_matching(fake_client):
    # сообщения (новые первыми): текст без файла, 13.4.6.0#22828, foo.zip, 13.4.6.0#22800, 13.4.3.0#22700
    found = telegram.find_messages("plus-messenger", CFG)
    assert [v for v, _ in found] == ["13.4.6.0", "13.4.3.0"]
    assert found[0][1].file.name.endswith("22828.apk")

def test_no_secrets_skips_without_network(monkeypatch):
    for k in ("TG_SESSION", "TG_API_ID", "TG_API_HASH"):
        monkeypatch.delenv(k, raising=False)
    assert telegram.find_messages("plus-messenger", CFG) == []
    assert telegram.download("13.4.6.0", "plus-messenger", CFG) is None

def test_download_telegram_skips_app_without_config(monkeypatch):
    called = []
    monkeypatch.setattr(telegram, "_client", lambda: called.append(1))
    assert downloader.download_telegram("youtube", "cli", "patches") == (None, None, [])
    assert called == []

def test_download_returns_file(fake_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    p = telegram.download("13.4.6.0", "plus-messenger", CFG)
    assert p.name == "beta_plus-armHockey-13.4.6.0-22828.apk" and p.is_file()
```

- [ ] **Step 2: Run** `python -m pytest tests/test_telegram_source.py -q` → FAIL (`No module named src.telegram`).

- [ ] **Step 3: Implement `src/telegram.py`.** Клиент используется синхронно (`with client:`; Telethon sync-обёртка `telethon.sync`). `download` не проходит через HTTP-кэш. В `download_platform` ветка: если у `platform_module` есть `download`, вызывать `platform_module.download(version, app_name, config)` вместо получения ссылок и `_download_links`; остальной путь (`ensure_usable_apk`, ABI, метаданные) общий. `download_telegram` возвращает `(None, None, [])`, если `not telegram.has_config(app_name)`, до любого другого вызова. `"telegram"` **не** добавлять в списки `_load_app_config` (стр. 513/523).

- [ ] **Step 4: Run** `python -m pytest tests -q` → всё PASS (включая обновлённый `test_source_fallback.py`).

- [ ] **Step 5: Commit** `feat: Telegram channel as APK download source`

---

### Task 2: Версии инструмента и Updater до фида

**Files:**
- Modify: `src/__main__.py` (`_write_build_meta`: поле `"tool"`), `scripts/record_build.py:~285` (копировать `tool` в record), `scripts/publish_app_release.py:~184` (в entry: `"tool"`, `"extra_patch_details"`), `scripts/update_obtainium.py:~130` (в feed: `"tool_version"`, `"updater_version"`)
- Test: `tests/test_record_build.py`, `tests/test_prerelease_publish.py` или новый `tests/test_feed_versions.py`

**Interfaces:**
- Consumes: `build_report._cli_text(current_tool)` → `"morphe-desktop 2.6.3"`; `extra_patches.last_applied` → `[{"source": "updater", "version": "1.7.1", "patches": [...]}]`.
- Produces: build record / manifest entry поля `tool: str`, `extra_patch_details: list[dict]`; фид `docs/feed/<slug>.json` поля `tool_version: str` (`""` если нет), `updater_version: str`. Хелпер `src.extra_patches.updater_version(details: list[dict]) -> str` — `version` первого элемента с `source == "updater"`, иначе `""` (переиспользуется в Task 4).

- [ ] **Step 1: Write failing tests** — record содержит `tool` из `build_meta.json`; `update_obtainium` пишет `tool_version == "morphe-desktop 2.6.4"` и `updater_version == "1.7.1"` для манифеста с такими полями, и `""` для манифеста без них.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** `_write_build_meta` получает `tool: str = ""` (передать `build_report._cli_text(current_tool)` из вызова на стр. 609; `current_tool` уже определён выше).
- [ ] **Step 4: Run** `python -m pytest tests -q` → PASS.
- [ ] **Step 5: Commit** `feat: record build tool and updater versions in manifest and feed`

---

### Task 3: Текст поста и правила отправки

**Files:**
- Create: `src/telegram_notify.py`, `tests/test_telegram_notify.py`, `telegram-notify.json`

**Interfaces:**
- Consumes: `get_app_label(app)` (`src/app_naming.py`), `meta_for(meta, app, source)` (`scripts/build_site.py:354` — перенести в `src/` не нужно, скопировать 4 строки допустимо только если импорт тянет тяжёлое; предпочтительно импорт), `site/meta.json`.
- Produces:
  - `load_config(path=Path("telegram-notify.json")) -> dict | None` — `None`, если файла нет, JSON битый, `enabled` не `true` или `chat` пуст.
  - `Versions` = `dict` с ключами `app`, `patch`, `updater`, `tool` (строки, `""` = неизвестно/нет).
  - `has_changes(before: Versions, after: Versions) -> bool` — `True`, если хоть одно известное «было» отличается от «стало» или хоть одно «было» неизвестно при известном «стало».
  - `build_post(app: str, source: str, slug: str, before: Versions, after: Versions, now: datetime, description: str) -> str` — HTML.
  - `hashtags(label: str, source: str) -> str` — `"#PlusMessenger #plusmessenger"`: из каждой части убрать всё, кроме `\w`.
  - `split_caption(text: str, limit: int = 1024) -> tuple[str | None, str]` — `(подпись к файлу, отдельный текст)`: `len(text) <= limit` → `(text, "")`, иначе `(None, text)`.
  - `description_for(app, source) -> str` — `description` из `site/meta.json`, иначе `f"Пропатченная сборка {label} с патчами {source}."`.

Точный текст (копия из спеки; строка Updater — только если `after["updater"]`; «было» пусто или равно «стало» → без стрелки):

```
<b>Plus Messenger</b> · plusmessenger
Обновление от 10.12.26

Plus Messenger: 13.4.3.0 → 13.4.6.0
plusmessenger (патч): 2.4.0 → 2.7.0
Updater: 1.7.0 → 1.7.1
Инструмент: morphe-desktop 2.6.3 → 2.6.4

<a href="https://github.com/ZiTLi/AutoBuilds-APK">GitHub</a> | <a href="https://zitli.github.io/AutoBuilds-APK/">Сайт</a> | <a href="https://zitli.github.io/AutoBuilds-APK/feed/plus-messenger.html">Скачать с сайта</a>

Описание: <description, HTML-экранированное>

#PlusMessenger #plusmessenger
```

- [ ] **Step 1: Write failing tests**

```python
def test_post_matches_spec_example():
    text = build_post("plus-messenger", "plusmessenger", "plus-messenger",
                      {"app": "13.4.3.0", "patch": "2.4.0", "updater": "1.7.0", "tool": "morphe-desktop 2.6.3"},
                      {"app": "13.4.6.0", "patch": "2.7.0", "updater": "1.7.1", "tool": "morphe-desktop 2.6.4"},
                      datetime(2026, 12, 10, 12, tzinfo=KYIV), "Desc")
    assert text == EXPECTED  # блок выше с "Desc"

def test_unchanged_and_unknown_lines_have_no_arrow():
    text = build_post(..., before={"app": "13.4.6.0", "patch": "2.7.0", "updater": "", "tool": ""},
                      after={"app": "13.4.6.0", "patch": "2.7.0", "updater": "1.7.1", "tool": "morphe-desktop 2.6.4"}, ...)
    assert "Plus Messenger: 13.4.6.0\n" in text and "Updater: 1.7.1\n" in text and "→" not in text

def test_no_updater_line_without_updater():
    assert "Updater" not in build_post(..., after={..., "updater": ""}, ...)

def test_has_changes():
    same = {"app": "1", "patch": "2", "updater": "3", "tool": "t"}
    assert not has_changes(same, dict(same))
    assert has_changes(same, {**same, "tool": "t2"})
    assert has_changes({**same, "tool": ""}, same)   # старый фид

def test_config_disabled_missing_broken(tmp_path):
    assert load_config(tmp_path / "nope.json") is None
    (tmp_path / "a.json").write_text('{"enabled": false, "chat": "@x"}'); assert load_config(tmp_path / "a.json") is None
    (tmp_path / "b.json").write_text('{oops'); assert load_config(tmp_path / "b.json") is None
    (tmp_path / "c.json").write_text('{"enabled": true, "chat": "@x"}'); assert load_config(tmp_path / "c.json")["chat"] == "@x"

def test_split_caption():
    assert split_caption("a" * 1024) == ("a" * 1024, "")
    assert split_caption("a" * 1025) == (None, "a" * 1025)

def test_hashtags():
    assert hashtags("Plus Messenger", "plusmessenger") == "#PlusMessenger #plusmessenger"
    assert hashtags("YouTube Music", "morphe-patches") == "#YouTubeMusic #morphe_patches"
```

- [ ] **Step 2: Run** `python -m pytest tests/test_telegram_notify.py -q` → FAIL.
- [ ] **Step 3: Implement `src/telegram_notify.py`** (чистые функции, без сети) и `telegram-notify.json` = `{"enabled": true, "chat": "@AutoBuildsAPK"}`. В `hashtags` дефис → `_`, прочие не-`\w` удалить.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: Telegram post text and notification rules`

---

### Task 4: CLI отправки и подключение в workflows

**Files:**
- Create: `scripts/notify_telegram.py`, `tests/test_notify_telegram_cli.py`
- Modify: `.github/workflows/patch.yml` (шаг «Build APK» env; новый шаг после «Publish independent release…»), `.github/workflows/manual-updater.yml` (шаг сборки в `manual-build` env; новый шаг перед `download_app_manifests.py` в publish-job — вынести вызов в отдельный шаг между `publish_app_release.py` и синхронизацией, т.е. разделить существующий шаг на два)

**Interfaces:**
- Consumes: всё из Task 3; build records `<records-dir>/<app>__<source>__*.json` (поля `apk`, `resolved_version`, `tool`, `extra_patch_details`); `src.channel.build_patch_version(apk_name, app, source)`; `src.channel.slug_for(app, source)`; старый фид `docs/feed/<slug>.json` (`app_version`, `patch_version`, `updater_version`, `tool_version`).
- Produces: `python scripts/notify_telegram.py --app A --source S --records-dir D --apks-dir D [--config telegram-notify.json] [--dry-run]`. Всегда exit 0; печатает `::warning::…` при пропуске/ошибке. `--dry-run` печатает текст поста и список файлов, не подключаясь к Telegram. Отправка: `TelegramClient(StringSession(), api_id, api_hash).start(bot_token=TG_BOT_TOKEN)`; `send_file(chat, files, caption=caption, parse_mode="html")` (несколько APK → список = альбом); если `caption is None` — `send_message(chat, text, parse_mode="html", link_preview=False)` и `send_file(..., reply_to=msg.id)`. `FloodWaitError` → `sleep(e.seconds)` и одна повторная попытка.

- [ ] **Step 1: Write failing tests** (CLI в `--dry-run` с временными records/feed/APK): печатает пост с `13.4.3.0 → 13.4.6.0`; без изменений → печатает «nothing changed», не пост; `enabled:false` → «disabled», exit 0; нет `TG_BOT_TOKEN` без `--dry-run` → `::warning::`, exit 0, клиент не создаётся (подменить `TelegramClient` и проверить, что не вызван).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement CLI.**
- [ ] **Step 4: Workflows.**
  - `patch.yml` «Build APK» env: `TG_API_ID: ${{ secrets.TG_API_ID }}`, `TG_API_HASH: ${{ secrets.TG_API_HASH }}`, `TG_SESSION: ${{ secrets.TG_SESSION }}`. То же — шаг сборки (`python -m src`) в `manual-updater.yml`.
  - `patch.yml`: новый шаг «Notify Telegram» после публикации, `if: always() && steps.<publish id>.outcome != 'skipped'`, `continue-on-error: true`, env `TG_API_ID`, `TG_API_HASH`, `TG_BOT_TOKEN`. Список успешно опубликованных пар шаг публикации пишет в `./published-pairs.txt` (`app:source:channel` по строке, из `succeeded`); шаг уведомления читает его и последовательно вызывает CLI с `--records-dir ./build_records --apks-dir ./release-apks`. Фид в этом job ещё старый (`sync-obtainium` — отдельный job позже).
  - `manual-updater.yml`: разделить шаг публикации — после `publish_app_release.py` вставить шаг «Notify Telegram» (`--records-dir ./manual-output/build_records --apks-dir ./manual-output/apks`), до `download_app_manifests.py`/`update_obtainium.py`, чтобы фид был ещё старым.
- [ ] **Step 5: Run** `python -m pytest tests -q` → PASS; `python -c "import yaml,sys;[yaml.safe_load(open(f)) for f in sys.argv[1:]]" .github/workflows/patch.yml .github/workflows/manual-updater.yml` → без ошибок.
- [ ] **Step 6: Commit** `feat: post published builds to Telegram`

---

### Task 5: Вход в аккаунт и инструкция

**Files:**
- Create: `scripts/telegram_login.py`
- Modify: `README.md` (раздел «Telegram»)

**Interfaces:**
- Produces: `python scripts/telegram_login.py` — запрашивает `api_id`, `api_hash` через `input()`, вызывает `TelegramClient(StringSession(), …, device_model="AutoBuilds CI").start()` (Telethon сам спросит телефон, код, пароль 2FA), печатает `client.session.save()` и подсказку, в какой секрет его вставить. Ничего не пишет на диск.

- [ ] **Step 1: Implement** скрипт (без тестов: интерактивный, оборачивает `start()`; проверка — `python scripts/telegram_login.py --help` печатает назначение и предупреждение «запускать только на своём компьютере»).
- [ ] **Step 2: README** — по-русски: три места настройки (секреты, `telegram-notify.json`, `apps/telegram/*.json`); как получить api_id/hash, сессию, бота и сделать его админом `@AutoBuildsAPK`; как выключить посты; как отозвать сессию («Настройки → Устройства → AutoBuilds CI»); включить «Require approval for all external contributors»; не вливать чужие PR, меняющие `.github/workflows/`, `src/telegram*.py`, `scripts/*telegram*.py`.
- [ ] **Step 3: Run** `python -m pytest tests -q` → PASS.
- [ ] **Step 4: Commit** `docs: Telegram setup guide and login helper`
