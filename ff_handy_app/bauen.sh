#!/usr/bin/env bash
# Baut die App nur mit den Android-Werkzeugen, ohne weitere Pakete.  Aufruf: bauen.sh ausgabe.apk [--debug-mode]
set -euo pipefail
cd "$(dirname "$0")"
BT=$(ls -d "$ANDROID_HOME"/build-tools/*/ | grep -v rc | sort -V | tail -1)
PL="$ANDROID_HOME/platforms/android-34/android.jar"
W=$(mktemp -d)
"$BT/aapt2" compile --dir res -o "$W/res.zip"
"$BT/aapt2" link -I "$PL" --manifest AndroidManifest.xml --rename-manifest-package at.ffneukirchen.app --java "$W/gen" -o "$W/app.apk" ${2:-} "$W/res.zip"
mkdir "$W/klassen"
javac -encoding UTF-8 -source 11 -target 11 -Xlint:-options -classpath "$PL" -d "$W/klassen" $(find src "$W/gen" -name '*.java')
"$BT/d8" --release --min-api 29 --lib "$PL" --output "$W" $(find "$W/klassen" -name '*.class')
(cd "$W" && zip -q -j app.apk classes.dex)
"$BT/zipalign" -f -p 4 "$W/app.apk" "$1"
cp "$BT/lib/apksigner.jar" "$(dirname "$1")/apksigner.jar"
