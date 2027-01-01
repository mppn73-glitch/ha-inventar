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
print("sicher:", js("isSecureContext"), "Kamera möglich:", js("!!(navigator.mediaDevices&&navigator.mediaDevices.getUserMedia)"))
print("Drucken ersetzt:", js("String(window.print).indexOf('FFApp')>0"))
js("document.querySelector('[data-uid=u_admin]').click()")
for _ in range(3): js("document.querySelector('[data-digit=\"0\"]').click()")
js("document.getElementById('pin-submit').click()"); time.sleep(3)
js("if(document.getElementById('pd-1')){document.getElementById('pd-1').value=document.getElementById('pd-2').value='480273';document.getElementById('pd-ok').click()}"); time.sleep(4)  # Start-PIN muss geändert werden
bild("2-angemeldet.png")
js("__ff.go('category',__ff.state().categories[0])"); time.sleep(1); bild("3-blatt.png")
js("document.getElementById('ki-sheet')?document.getElementById('ki-sheet').click():document.getElementById('ph-pick').click()"); time.sleep(5)
print("Kamera läuft:", js("document.querySelector('#lcam video').videoWidth")); bild("4-kamera.png")
adb("input keyevent 4"); time.sleep(1); print("Zurück schließt Kamera:", js("!document.getElementById('lcam').classList.contains('an')"))
adb("input keyevent 4"); time.sleep(1); print("Zurück:", js("__ff.state().activeView"))
adb("input keyevent 4"); time.sleep(1); print("Zurück:", js("__ff.state().activeView"))
js("document.getElementById('btn-export').click()"); time.sleep(3); print("Downloads:", adb("ls -l /sdcard/Download"))
js("__ff.go('category',__ff.state().categories[0])"); js("document.getElementById('ph-pick').click()"); time.sleep(3)
js("document.querySelector('#lcam .galerie').click()"); time.sleep(4); print("Galerie:", vorne()); bild("5-galerie.png")
adb("input keyevent 4"); time.sleep(2); bild("5b-danach.png")
js("document.getElementById('prev-sheet').click()"); time.sleep(1); js("document.getElementById('preview-print').click()"); time.sleep(12); print("Druck:", vorne()); bild("6-druck.png")
adb("input keyevent 4"); time.sleep(3)
print("Vorschau zu nach Zurück:", adb("input keyevent 4") or time.sleep(1) or js("document.getElementById('preview-modal').classList.contains('hidden')"))
print("Druckbereich danach leer:", js("document.getElementById('print-root').innerHTML===''"))
adb("cmd uimode night no"); adb("settings put system accelerometer_rotation 0"); adb("settings put system user_rotation 1"); time.sleep(3)
print("Nach dem Drehen noch angemeldet:", js("!document.getElementById('app-screen').classList.contains('hidden')")); bild("7-quer.png")
adb("settings put system user_rotation 0")

adb("am start -n at.ffneukirchen.app/at.ffneukirchen.pruefkartei.MainActivity"); time.sleep(3)
js("window.ffDruckTest=[];window.ffDruck=function(a,t){ffDruckTest.push(a+': '+t)};var c=document.createElement('canvas');c.width=400;c.height=100;ffEtikett(JSON.stringify([c.toDataURL('image/png').split(',')[1]]))")
time.sleep(4); bild("9-etikett.png"); print("Etikettendruck ohne Drucker:", js("ffDruckTest.join(' | ')"))
