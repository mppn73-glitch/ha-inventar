#!/usr/bin/env bash
# Läuft am Android-Emulator bei GitHub
set -x
O=$PWD/aus; P=at.ffneukirchen.app
adb install -r "$O/test.apk"
adb shell pm grant $P android.permission.CAMERA
adb shell pm grant $P android.permission.BLUETOOTH_CONNECT
adb logcat -c
curl -sS -m 5 http://localhost:8098/api/info > "$O/server.txt" 2>&1; tail -5 /tmp/ff/log >> "$O/server.txt"
# Netz im Emulator ist manchmal erst später da
for i in $(seq 1 20); do adb shell "echo | nc -w 2 10.0.2.2 8098" && break; sleep 3; done; echo "Netz nach Versuch $i" >> "$O/server.txt"
adb shell am start -W -n $P/at.ffneukirchen.pruefkartei.MainActivity
sleep 15
adb exec-out screencap -p > "$O/1-start.png"
S=$(adb shell cat /proc/net/unix | grep -o 'webview_devtools_remote_[0-9]*' | head -1)
adb forward tcp:9222 localabstract:$S
python3 ff_handy_app/test/pruefen.py > "$O/ergebnis.txt" 2>&1
# Server weg: Meldung muss kommen
pkill -f ff_pruefkartei/server.py
adb shell am force-stop $P; adb shell am start -W -n $P/at.ffneukirchen.pruefkartei.MainActivity; sleep 8
adb exec-out screencap -p > "$O/8-offline.png"
adb logcat -d | grep -E "AndroidRuntime|chromium|$P" | tail -80 > "$O/log.txt"
exit 0
