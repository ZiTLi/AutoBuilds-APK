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

shot() { adb exec-out screencap -p > "$OUT/$1-api$API-$2.png" 2>/dev/null || true; }

dump_ui() {
  adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1 || return 1
  adb pull /sdcard/ui.xml "$OUT/ui.xml" >/dev/null 2>&1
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
  grep -iE "AutoBuilds|PackageInstaller|InstallStart|BackgroundActivityStart|Background activity|ActivityTaskManager: START|AndroidRuntime|FATAL" "$OUT/$1-api$API-full.log" | tail -n 60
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
  adb logcat -c
  adb shell monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1

  shown=""
  for _ in $(seq 1 45); do
    if adb logcat -d -s AutoBuildsUpdater:I | grep -q "Banner shown"; then shown=1; break; fi
    sleep 2
  done
  adb logcat -d -s AutoBuildsUpdater:* > "$OUT/$ID-api$API-updater.log"
  if [ -z "$shown" ]; then
    shot "$ID" no-banner
    adb logcat -d > "$OUT/$ID-api$API-full.log"
    diagnose "$ID"
    result "$ID" failed "banner not shown" $((SECONDS-START))
    echo "::endgroup::"; continue
  fi
  sleep 2
  shot "$ID" banner

  if ! tap_text "Update|Обновить" "$PKG"; then
    result "$ID" failed "Update button not found" $((SECONDS-START))
    echo "::endgroup::"; continue
  fi

  updated=""
  for _ in $(seq 1 60); do
    if [ "$(installed_version "$PKG")" = "$V2" ]; then updated=1; break; fi
    # Confirm the system installer when it asks.
    tap_text "update|install|ok|next" "packageinstaller" >/dev/null 2>&1 || true
    sleep 3
  done
  adb logcat -d -s AutoBuildsUpdater:* > "$OUT/$ID-api$API-updater.log"
  if [ -n "$updated" ]; then
    adb shell monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
    sleep 6
    shot "$ID" after-update
    result "$ID" passed "$V1 -> $V2" $((SECONDS-START))
  else
    shot "$ID" not-updated
    adb logcat -d > "$OUT/$ID-api$API-full.log"
    diagnose "$ID"
    result "$ID" failed "still $(installed_version "$PKG")" $((SECONDS-START))
  fi
  adb uninstall "$PKG" >/dev/null 2>&1 || true
  echo "::endgroup::"
done 3< "$OUT/apps.tsv"

cat "$RESULTS"
# Fail the job when any app failed.
! grep -q '"status": "failed"' "$RESULTS"
