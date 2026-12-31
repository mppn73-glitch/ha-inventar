import json, subprocess, time, urllib.request, websocket
ziel = [t for t in json.load(urllib.request.urlopen("http://localhost:9222/json")) if "localhost" in t["url"]][0]
print("Seite:", ziel["url"])
ws = websocket.create_connection(ziel["webSocketDebuggerUrl"], suppress_origin=True, timeout=40)
n = 0
def js(c):
    global n
    n += 1
    ws.send(json.dumps({"id": n, "method": "Runtime.evaluate", "params": {"expression": c, "awaitPromise": True, "returnByValue": True, "userGesture": True}}))
    while True:
        a = json.loads(ws.recv())
        if a.get("id") == n:
            r = a["result"]
            return r.get("exceptionDetails", {}).get("exception", {}).get("description") or r["result"].get("value")
def bild(name):
    open("aus/" + name, "wb").write(subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True).stdout)
def adb(*a):
    return subprocess.run(["adb", "shell", *a], capture_output=True, text=True).stdout.strip()
def vorne():
    return adb("dumpsys activity activities | grep -m1 -E 'ResumedActivity'")
print("sicher:", js("isSecureContext"), "Kamera möglich:", js("camOk()"))
print("Drucken ersetzt:", js("String(window.print).indexOf('FFApp')>0"))
js("document.querySelector('[data-uid=u_admin]').click()")
for _ in range(3): js("document.querySelector('[data-digit=\"0\"]').click()")
js("document.getElementById('pin-submit').click()"); time.sleep(3)
bild("2-angemeldet.png")
js("__ff.go('category',__ff.state().categories[0])"); time.sleep(1); bild("3-blatt.png")
js("document.getElementById('ki-sheet')?document.getElementById('ki-sheet').click():document.getElementById('ph-pick').click()"); time.sleep(5)
print("Kamera läuft:", js("!!CAM.strom && document.querySelector('#lcam video').videoWidth")); bild("4-kamera.png")
adb("input keyevent 4"); time.sleep(1); print("Zurück schließt Kamera:", js("!CAM.strom"))
adb("input keyevent 4"); time.sleep(1); print("Zurück:", js("__ff.state().activeView"))
adb("input keyevent 4"); time.sleep(1); print("Zurück:", js("__ff.state().activeView"))
js("doExport()"); time.sleep(3); print("Downloads:", adb("ls -l /sdcard/Download"))
js("__ff.go('category',__ff.state().categories[0])"); js("document.getElementById('ph-pick').click()"); time.sleep(3)
js("document.querySelector('#lcam .galerie').click()"); time.sleep(4); print("Galerie:", vorne()); bild("5-galerie.png")
adb("input keyevent 4"); time.sleep(2); js("camStop()")
js("printPages([kontrollPage()])"); time.sleep(8); print("Druck:", vorne()); bild("6-druck.png")
adb("input keyevent 4"); time.sleep(3)
print("Druckbereich danach leer:", js("document.getElementById('print-root').innerHTML===''"))
adb("cmd uimode night no"); adb("settings put system accelerometer_rotation 0"); adb("settings put system user_rotation 1"); time.sleep(3)
print("Nach dem Drehen noch angemeldet:", js("!document.getElementById('app-screen').classList.contains('hidden')")); bild("7-quer.png")
adb("settings put system user_rotation 0")
