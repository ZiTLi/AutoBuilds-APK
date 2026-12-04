#!/usr/bin/env bash
# Universality test of the updater patch on one emulator.
# usage: emulator_test.sh <prepared dir> <results dir> <api level>
#
# For every prepared app: install build v1.0.0, start it, wait for the update
# banner, press "Update", confirm the system installer, and check that the
# app was replaced by build v1.0.1 that it downloaded itself.
set -uo pipefail

DIR="$1"; OUT="$2"; API="$3"
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$OUT"
RESULTS="$OUT/results-api$API.jsonl"
: > "$RESULTS"

adb wait-for-device
adb shell settings put global window_animation_scale 0 || true
adb shell settings put global transition_animation_scale 0 || true
adb shell settings put global animator_duration_scale 0 || true
adb shell settings put global package_verifier_enable 0 || true
adb shell settings put global verifier_verify_adb_installs 0 || true
# A freshly booted emulator can be up before its network is: wait for DNS.
for _ in $(seq 1 30); do
  adb shell ping -c 1 -W 2 github.com >/dev/null 2>&1 && break
  sleep 2
done

shot() { adb exec-out screencap -p > "$OUT/$1-api$API-$2.png" 2>/dev/null || true; }

dump_ui() {
  rm -f "$OUT/ui.xml"
  adb shell rm -f /sdcard/ui.xml >/dev/null 2>&1
  adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1 || true
  adb pull /sdcard/ui.xml "$OUT/ui.xml" >/dev/null 2>&1 && [ -s "$OUT/ui.xml" ]
}

tap_text() { # tap_text REGEX [PACKAGE_REGEX]
  dump_ui || return 1
  local xy
  xy=$(python3 "$HERE/ui_find.py" "$OUT/ui.xml" "$@") || return 1
  adb shell input tap $xy
}

diagnose() { # print what the job log needs to explain a failure (artifacts may be unreachable)
  echo "--- updater log ($1)"; cat "$OUT/$1-api$API-updater.log"
  echo "--- related logcat ($1)"
  grep -iE "AutoBuilds|PackageInstaller|InstallStart|BackgroundActivityStart|Background activity|ActivityTaskManager: START|FATAL|uiautomator" "$OUT/$1-api$API-full.log" | grep -v "RuntimeInit\|boot image\|lock profiling\|main entry\|Shutting down VM" | tail -n 60
  echo "--- screen texts"
  dump_ui && python3 - "$OUT/ui.xml" <<'PY'
import sys, xml.etree.ElementTree as ET
try:
    for n in ET.parse(sys.argv[1]).getroot().iter("node"):
        t = n.get("text") or n.get("content-desc")
        if t: print(n.get("package"), "|", t, "|", n.get("resource-id"))
except Exception as e: print(e)
PY
}

installed_version() {
  adb shell dumpsys package "$1" | sed -n 's/.*versionName=//p' | head -n1 | tr -d '\r'
}

result() { # result ID STATUS DETAIL SECONDS
  python3 - "$@" >> "$RESULTS" <<'PY'
import json, sys
app, status, detail, seconds = sys.argv[1:5]
print(json.dumps({"app": app, "status": status, "detail": detail, "seconds": int(seconds)}))
PY
}

python3 - "$DIR/apps.json" > "$OUT/apps.tsv" <<'PY'
import json, sys
for a in json.load(open(sys.argv[1]))["apps"]:
    print("\t".join([a["id"], a["package"], a["installed_version"], a["update_version"]]))
PY

while IFS=$'\t' read -r -u 3 ID PKG V1 V2; do
  echo "::group::$ID ($PKG) on API $API"
  START=$SECONDS
  adb uninstall "$PKG" >/dev/null 2>&1 || true
  if ! adb install -r -g "$DIR/install/$ID.apk" > "$OUT/$ID-api$API-install.txt" 2>&1; then
    # Some apps need a newer Android than this emulator: that is not a failure of the patch.
    if grep -q "INSTALL_FAILED_OLDER_SDK\|INSTALL_FAILED_NO_MATCHING_ABIS" "$OUT/$ID-api$API-install.txt"; then
      result "$ID" skipped "$(tail -n1 "$OUT/$ID-api$API-install.txt")" 0
    else
      result "$ID" failed "install: $(tail -n1 "$OUT/$ID-api$API-install.txt")" 0
    fi
    echo "::endgroup::"; continue
  fi
  adb shell appops set "$PKG" REQUEST_INSTALL_PACKAGES allow >/dev/null 2>&1 || true
  # Apps such as RAR send the user to "All files access" at first start; grant it like a user would.
  adb shell appops set "$PKG" MANAGE_EXTERNAL_STORAGE allow >/dev/null 2>&1 || true
  # Only this app's log lines from now on (logcat -c fails on some images).
  adb logcat -c >/dev/null 2>&1 || true
  BASE=$(adb logcat -d -s AutoBuildsUpdater:I 2>/dev/null | wc -l)
  FULLBASE=$(adb logcat -d 2>/dev/null | wc -l)
  ulog() { adb logcat -d -s AutoBuildsUpdater:I 2>/dev/null | tail -n +$((BASE+1)); }
  flog() { adb logcat -d 2>/dev/null | tail -n +$((FULLBASE+1)); }
  # Android 13+: show the update screen in Russian, as on the users' phones (per-app locale).
  if [ "$API" -ge 33 ]; then
    adb shell cmd locale set-app-locales "$PKG" --user 0 --locales ru-RU >/dev/null 2>&1 || true
  fi
  adb shell monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1

  shown=""
  for i in $(seq 1 45); do
    if ulog | grep -Eq "Update screen shown|Banner shown"; then shown=1; break; fi
    # The app opened a system screen over itself (a permission page): go back to the app,
    # as a user would; the banner then shows on the app's own screen.
    if [ $((i % 10)) -eq 0 ] && ulog | grep -q "update available"; then
      adb shell input keyevent KEYCODE_BACK
    fi
    sleep 2
  done
  ulog > "$OUT/$ID-api$API-updater.log"
  if [ -z "$shown" ]; then
    shot "$ID" no-banner
    flog > "$OUT/$ID-api$API-full.log"
    result "$ID" failed "banner not shown" $((SECONDS-START))
    diagnose "$ID"
    echo "::endgroup::"; continue
  fi
  sleep 2
  shot "$ID" banner
  # The screenshot also goes into the job log (artifacts are not always reachable), base64.
  if [ -f "$OUT/$ID-api$API-banner.png" ]; then
    echo "::group::screenshot $ID api$API (base64 png)"
    echo "SCREENSHOT-BEGIN $ID-api$API"; base64 -w0 "$OUT/$ID-api$API-banner.png"; echo; echo "SCREENSHOT-END"
    echo "::endgroup::"
  fi

  # Press our "Update" button. uiautomator cannot read some apps (a terminal that
  # never goes idle), so fall back to the position the banner logs.
  press_update() {
    if tap_text "Update|Обновить|Обновление|Retry|Повторить" "$PKG"; then
      # On a metered network the screen asks once more before downloading.
      sleep 2; tap_text "Download|Загрузить" "$PKG" || true
      return 0
    fi
    local xy
    xy=$(ulog | sed -n 's/.*[A-Za-z] button at \([0-9]*\),\([0-9]*\).*/\1 \2/p' | tail -n1)
    [ -n "$xy" ] && adb shell input tap $xy
  }
  if ! press_update; then
    flog > "$OUT/$ID-api$API-full.log"
    result "$ID" failed "Update button not found" $((SECONDS-START))
    diagnose "$ID"
    echo "::endgroup::"; continue
  fi

  updated=""; presses=1; seen_lines=0
  for _ in $(seq 1 60); do
    if [ "$(installed_version "$PKG")" = "$V2" ]; then updated=1; break; fi
    if dump_ui; then
      if python3 "$HERE/ui_find.py" "$OUT/ui.xml" "Allow from this source" >/dev/null; then
        # The app sent the user to "Install unknown apps": allow it and go back.
        xy=$(python3 "$HERE/ui_find.py" "$OUT/ui.xml" "Allow from this source")
        adb shell input tap $xy; sleep 1; adb shell input keyevent KEYCODE_BACK
      elif xy=$(python3 "$HERE/ui_find.py" "$OUT/ui.xml" "Allow|Разрешить" "$PKG"); then
        # Installs are not allowed yet: the screen's permission check offers Allow.
        adb shell input tap $xy
      elif xy=$(python3 "$HERE/ui_find.py" "$OUT/ui.xml" "update|install|ok|next" "packageinstaller"); then
        # The installer dialog: let it settle, then confirm.
        sleep 2; adb shell input tap $xy
      fi
    fi
    # The user (or a stray tap) cancelled the installer: the banner offers Update again.
    lines=$(ulog | grep -c "Install status 3" || true)
    if [ "$lines" -gt "$seen_lines" ] && [ "$presses" -lt 3 ]; then
      seen_lines=$lines; presses=$((presses+1)); sleep 2; press_update || true
    fi
    sleep 3
  done
  ulog > "$OUT/$ID-api$API-updater.log"
  if [ -n "$updated" ]; then
    # Right after a package replace the launcher intent may not start the app yet: retry.
    for _ in 1 2 3; do
      adb shell monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
      sleep 6
      adb shell dumpsys window 2>/dev/null | grep -E "mCurrentFocus|mFocusedApp" | grep -q "$PKG" && break
    done
    shot "$ID" after-update
    # The updated build is the newest one: its version chip must be green.
    if [ "$API" -ge 33 ] && [ -f "$OUT/$ID-api$API-after-update.png" ]; then
      echo "SCREENSHOT-BEGIN $ID-api$API-after"; base64 -w0 "$OUT/$ID-api$API-after-update.png"; echo; echo "SCREENSHOT-END"
    fi
    result "$ID" passed "$V1 -> $V2" $((SECONDS-START))
  else
    shot "$ID" not-updated
    flog > "$OUT/$ID-api$API-full.log"
    result "$ID" failed "still $(installed_version "$PKG")" $((SECONDS-START))
    diagnose "$ID"
  fi
  adb uninstall "$PKG" >/dev/null 2>&1 || true
  echo "::endgroup::"
done 3< "$OUT/apps.tsv"

cat "$RESULTS"
# Fail the job when any app failed.
! grep -q '"status": "failed"' "$RESULTS"
