# AutoBuilds updater — универсальный патч автообновления

Патч для [Morphe](https://github.com/MorpheApp) (`.mpp`), который добавляет в **любое** приложение:

- **плашку с версией** — маленький бейдж у правого края каждого экрана: зелёный, если стоит последняя сборка, красный, если вышла новая; по нажатию открывается экран «О сборке», бейдж можно перетащить вверх-вниз (опция `versionChip=false` его отключает);
- **экран «О сборке»** — когда в этом репозитории опубликована более новая сборка этого же приложения, поверх приложения открывается экран: иконка и название, карточка «Версия» с бейджем (Стабильная / Предрелиз), строка «Доступно обновление: X» с кнопкой «Обновление» и прогрессом загрузки, ссылки (релиз, GitHub, страница сборки, все сборки) и кнопка «Закрыть»;
- **самообновление** — по кнопке «Обновление» приложение само скачивает свой новый APK из релиза и ставит его поверх через системный `PackageInstaller` (данные сохраняются, подпись у всех сборок одна).

Проект создан из шаблона [MorpheApp/morphe-patches-template](https://github.com/MorpheApp/morphe-patches-template).

## Почему работает везде

Патч не ищет и не меняет код самого приложения (никаких fingerprint-ов, которые ломаются с новыми версиями). Он:

1. добавляет в APK DEX-расширение (`extensions/extension`);
2. объявляет в `AndroidManifest.xml` `ContentProvider` из этого расширения и добавляет разрешения `INTERNET` и `REQUEST_INSTALL_PACKAGES`.

Android сам создаёт все провайдеры манифеста до `Application.onCreate()`, поэтому расширение запускается в приложении на чём угодно: Views, Jetpack Compose, Flutter, React Native. Плашка добавляется в `DecorView` текущего окна, который есть у любой Activity.

## Как приложение узнаёт об обновлении

Сборочный пайплайн при публикации пишет рядом со страницей Obtainium JSON-фид
`https://zitli.github.io/AutoBuilds-APK/feed/<app>-<source>.json`:

```json
{
  "package_id": "com.google.android.youtube",
  "app_version": "20.12.4",
  "patch_version": "1.3.0",
  "apks": [{ "arch": "universal", "url": "https://github.com/ZiTLi/AutoBuilds-APK/releases/download/.../x.apk" }]
}
```

Расширение сравнивает его с собственным `versionName` (`"<версия приложения> v<версия патча>"`, его ставит пайплайн): сначала версия приложения, потом версия патча. Проверка — не чаще раза в 3 часа (опция), «Закрыть» (или «Назад») скрывает экран для этой версии на сутки. Перед установкой проверяется, что скачанный APK — это тот же пакет.

## Опции патча

| Ключ | По умолчанию | Значение |
|---|---|---|
| `updateUrl` | — (обязательно) | URL JSON-фида |
| `arch` | `universal` | архитектура сборки; скачивается APK той же архитектуры |
| `checkIntervalMinutes` | `180` | минимальный интервал проверок, `0` — при каждом запуске |

## Сборка

```bash
cd updater-patch
./gradlew :patches:buildAndroid   # -> patches/build/libs/patches-<version>.mpp
```

Нужны Java 21, Android SDK и GitHub-токен с `read:packages` (`gpr.user`/`gpr.key` в `~/.gradle/gradle.properties` или `GITHUB_ACTOR`/`GITHUB_TOKEN`), потому что Gradle-плагин Morphe лежит в GitHub Packages.

Workflow **Updater Patch** (`.github/workflows/updater-patch.yml`) собирает патч при каждом изменении `updater-patch/`, прогоняет тест универсальности и на `main` при новой версии (`version` в `gradle.properties`) публикует `.mpp` в пре-релиз `updater-patch`, откуда его берёт `sources/updater.json`.

В сборку патч попадает только через переключатель **updater** в workflow **Manual Patch and Update**.

## Тест универсальности

`ci/prepare_test_apps.py` берёт свежие APK нескольких открытых приложений на разных технологиях (Fossify Calculator на Kotlin Views, Seal на Jetpack Compose, LocalSend на Flutter), патчит их только этим патчем и делает две сборки: `v1.0.0` и `v1.0.1`. `ci/emulator_test.sh` на эмуляторах Android 8.0 (API 26), 11 (API 30) и 15 (API 35) ставит `v1.0.0`, ждёт экран обновления, нажимает «Update» (на Android 15 экран на русском, его скриншот печатается в лог в base64), подтверждает системный установщик и проверяет, что приложение заменилось на `v1.0.1`. Скриншоты и логи — в артефактах запуска, таблица — в Summary.

Экран — полноэкранный диалог поверх текущей Activity: это отдельное окно, поэтому он одинаково выглядит в приложениях на Views, Compose и Flutter, и в манифест не нужно добавлять Activity.
