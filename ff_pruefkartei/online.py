"""Wer ist gerade in der Prüfkartei angemeldet und wann war jemand zuletzt da?

Gemerkt wird pro Person nur der letzte Zeitpunkt (online.json), kein Verlauf,
kein Gerät und keine Adresse.
"""
import json
import os
import threading
import time

FENSTER = 75         # Sekunden ohne Meldung gelten noch als online (Browser melden sich alle 10 s, im Hintergrund seltener)
SPEICHERN_ALLE = 60  # schont die Platte
_LOCK = threading.Lock()
P = {"dir": "/data", "zuletzt": {}, "aktiv": {}, "gespeichert": 0}


def init(data_dir):
    P["dir"] = data_dir
    try:
        with open(os.path.join(data_dir, "online.json"), encoding="utf-8") as f:
            P["zuletzt"] = {str(k): int(v) for k, v in json.load(f).items()}
    except Exception:
        P["zuletzt"] = {}


def _speichern():
    p = os.path.join(P["dir"], "online.json")
    try:
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump(P["zuletzt"], f)
        os.replace(p + ".tmp", p)
        P["gespeichert"] = time.time()
    except OSError:
        pass


def melden(token, uid):
    now = time.time()
    with _LOCK:
        neu = token not in P["aktiv"]
        P["aktiv"][token] = (uid, now)
        P["zuletzt"][uid] = int(now)
        if neu or now - P["gespeichert"] > SPEICHERN_ALLE:
            _speichern()


def abmelden(token):
    with _LOCK:
        if P["aktiv"].pop(token, None):
            _speichern()


def liste(users):
    """Alle aktiven Benutzer: zuerst wer online ist, dann nach letztem Besuch."""
    now = time.time()
    with _LOCK:
        for t in [t for t, (u, z) in P["aktiv"].items() if now - z > FENSTER]:
            del P["aktiv"][t]
        da = {}
        for u, z in P["aktiv"].values():
            da[u] = da.get(u, 0) + 1
        out = [{"id": k, "name": str(u.get("name") or ""), "geraete": da.get(k, 0),
                "vor": max(0, int(now - P["zuletzt"][k])) if k in P["zuletzt"] else None}
               for k, u in (users or {}).items() if isinstance(u, dict) and u.get("aktiv") is not False]
    out.sort(key=lambda x: (not x["geraete"], x["vor"] is None, 0 if x["geraete"] else x["vor"] or 0, x["name"].lower()))
    return out
