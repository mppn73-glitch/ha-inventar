"""Einsätze der eigenen Feuerwehr vom WASTL-Infoscreen (FF Krems) – nur lesen.

Ablauf wie bei der offenen App „Grisu NÖ“: Der Server ruft Einsatz.ashx auf und
bekommt einen Aktivierungscode samt Sitzungs-Cookie. Sobald der Code im
Infoscreen-Adminbereich freigeschaltet ist, liefert dieselbe Adresse die Einsätze.

Es wird ausschließlich gelesen (GET), nie eine Rückmeldung geschickt.
Name und Telefonnummer des Melders werden verworfen, Einsätze nicht gespeichert.
"""
import datetime as dt
import http.cookiejar
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request

BASE = os.environ.get("FF_WASTL_URL", "https://infoscreen.florian10.info/OWS/Infoscreen/")
UA = "FF-Pruefkartei (Home Assistant App, FF Neukirchen an der Wild)"
QUELLE = "WASTL"
TAKT = 20            # Sekunden zwischen zwei Abfragen, egal wie viele Geräte zusehen
VERALTET = 300       # nach 5 Minuten ohne Antwort alte Einsätze nicht mehr zeigen
MAX_STUNDEN = 12     # danach springt der Fernseher zurück, auch wenn der Einsatz noch läuft
TEST_SEK = 180

_LOCK = threading.Lock()
_GEO = {}
S = {"dir": "/data", "aktiv": False, "karte": True, "jar": None, "t": 0, "t_ok": 0,
     "status": "aus", "roh": "", "code": "", "err": "", "liste": [], "test_bis": 0, "test_start": ""}


class _KeinFremdziel(urllib.request.HTTPRedirectHandler):
    """Weiterleitungen nur innerhalb desselben Servers, damit das Cookie dort bleibt."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        a, b = urllib.parse.urlparse(BASE), urllib.parse.urlparse(newurl)
        if (a.scheme, a.netloc) != (b.scheme, b.netloc):
            raise RuntimeError("Infoscreen leitet auf eine fremde Adresse weiter")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _pfad(name):
    return os.path.join(S["dir"], name)


def init(data_dir):
    S["dir"] = data_dir
    try:
        with open(_pfad("wastl.json"), encoding="utf-8") as f:
            d = json.load(f)
        S["aktiv"], S["karte"] = bool(d.get("aktiv")), bool(d.get("karte", True))
    except Exception:
        pass
    S["jar"] = http.cookiejar.LWPCookieJar(_pfad("wastl_cookies.txt"))
    try:
        S["jar"].load(ignore_discard=True, ignore_expires=True)
    except Exception:
        pass


def _speichern():
    p = _pfad("wastl.json")
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"aktiv": S["aktiv"], "karte": S["karte"]}, f)
    os.replace(p + ".tmp", p)


def _cookies_speichern():
    p = _pfad("wastl_cookies.txt")
    fd = os.open(p, os.O_WRONLY | os.O_CREAT, 0o600)
    os.close(fd)
    S["jar"].save(ignore_discard=True, ignore_expires=True)
    os.chmod(p, 0o600)


def _holen():
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(S["jar"]), _KeinFremdziel())
    req = urllib.request.Request(BASE + "Einsatz.ashx", headers={"User-Agent": UA, "Accept": "application/json"})
    vorher = {(c.name, c.value) for c in S["jar"]}
    with op.open(req, timeout=12) as r:
        roh = r.read(2 * 1024 * 1024)
    if {(c.name, c.value) for c in S["jar"]} != vorher:
        _cookies_speichern()
    d = json.loads(roh.decode("utf-8-sig"))
    if not isinstance(d, dict) or not d.get("CurrentState"):
        raise RuntimeError("Unerwartete Antwort vom Infoscreen")
    return d


# ------------------------------------------------------------------ Umwandeln
def _s(e, k):
    v = e.get(k)
    return "" if v is None else " ".join(str(v).split())


def ohne_telefon(t):
    """Rufnummern aus dem Bemerkungstext entfernen (Datum und Uhrzeit bleiben)."""
    return re.sub(r"(?<![\d.:])(?:\+|00|0)\d(?:[ /()\-]{0,3}\d){5,}", "[Tel. entfernt]", t)


def _zeit(v):
    m = re.match(r"(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)", str(v or ""))
    return m.group(1) + "T" + m.group(2) if m else ""


def _anzahl(v):
    if isinstance(v, (list, tuple)):
        return len(v)
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def _adresse(e):
    # Kürzel wie "(HO)" oder "-WN" hängt WASTL an Straßennamen an
    str_ = re.sub(r"\s*\([A-ZÄÖÜ]{2,3}\)$|\s+WN$|-(?:BN|WN)$", "", _s(e, "Strasse"))
    nr = _s(e, "Nummer1").replace(".000", "")
    ort = (_s(e, "Plz") + " " + _s(e, "Ort")).strip()
    such = ", ".join(x for x in ((str_ + " " + nr).strip(), ort) if x)
    nr = "/".join(x for x in (nr, _s(e, "Nummer2"), _s(e, "Nummer3")) if x)
    zeige = [(str_ + " " + nr).strip(), ort]
    obj = _s(e, "Objekt")
    if obj and obj != ".":
        zeige.insert(0, obj)
    ab = _s(e, "Abschnitt").replace("BasisAbschnitt", "").strip()
    if ab:
        zeige.append("Abschnitt " + ab)
    return ", ".join(x for x in zeige if x), such


def umwandeln(e, jetzt):
    """Nur ausdrücklich genannte Felder übernehmen – Melder und MelderTelefon nie."""
    start = _zeit(e.get("EinsatzErzeugt"))
    adr, such = _adresse(e)
    titel = (_s(e, "Alarmstufe") + " " + _s(e, "Meldebild")).strip() or "EINSATZ"
    aktiv = True
    if start:
        alter = (jetzt - dt.datetime.strptime(start, "%Y-%m-%dT%H:%M:%S")).total_seconds()
        aktiv = alter < MAX_STUNDEN * 3600
    ff = []
    for d in e.get("Dispositionen") or []:
        if not isinstance(d, dict):
            continue
        st = ("eingerückt", "EinTime") if d.get("EinTime") else ("ausgerückt", "AusTime") if d.get("AusTime") \
            else ("alarmiert", "AlarmTime") if d.get("AlarmTime") or d.get("IsEigenalarmiert") else ("disponiert", "DispoTime")
        ff.append({"name": _s(d, "Name"), "status": st[0], "zeit": _zeit(d.get(st[1]))[11:16]})
    rs = e.get("Rsvp") if isinstance(e.get("Rsvp"), dict) else {}
    return {"quelle": QUELLE, "id": _s(e, "EinsatzID"), "aktiv": aktiv,
            "start": start or jetzt.strftime("%Y-%m-%dT%H:%M:%S"), "text": titel,
            "info": ohne_telefon(_s(e, "Bemerkung"))[:400], "adresse": adr, "such": such, "lat": None, "lon": None,
            "gruppen": [], "feuerwehren": ff[:30], "ja": _anzahl(rs.get("Yes")), "nein": _anzahl(rs.get("No")),
            "komme": [], "kommeNicht": [], "offen": 0}


def _ort_suchen(a, geocode):
    """Kartenpunkt über OpenStreetMap; bei Fehlern nach 2 Minuten neu versuchen."""
    q = a["such"]
    if not q:
        return
    g = _GEO.get(q)
    if not g or (not g["ok"] and time.time() - g["t"] > 120):
        g = {"t": time.time(), "ok": False, "p": None}
        try:
            tr = geocode(q + ", Niederösterreich")
            g.update(ok=bool(tr), p=(tr[0]["lat"], tr[0]["lon"]) if tr else None)
        except Exception:
            pass
        if len(_GEO) > 50:
            _GEO.clear()
        _GEO[q] = g
    if g["p"]:
        a["lat"], a["lon"] = g["p"]


# ------------------------------------------------------------------ Abfrage
def abfragen(jetzt, geocode, sofort=False):
    """Fragt höchstens alle TAKT Sekunden nach und merkt sich das Ergebnis nur im Arbeitsspeicher."""
    with _LOCK:
        if not S["aktiv"] or (time.time() - S["t"] < (3 if sofort else TAKT)):
            return
        S["t"] = time.time()
        try:
            d = _holen()
            roh = str(d["CurrentState"]).strip()[:30]
            S.update(err="", roh=roh, t_ok=time.time())
            if roh.lower() in ("token", "waiting"):
                S.update(status="wartet", code=str(d.get("Token") or "")[:40], liste=[])
            else:
                daten = d.get("EinsatzData") if roh.lower() == "data" else []
                if isinstance(daten, dict):
                    daten = [daten]
                lst = [umwandeln(e, jetzt) for e in daten or [] if isinstance(e, dict)]
                lst.sort(key=lambda x: x["start"], reverse=True)
                if S["karte"]:
                    for a in lst[:5]:
                        _ort_suchen(a, geocode)
                S.update(status="verbunden", code="", liste=lst)
        except Exception as e:
            S["err"] = str(e)[:200] or e.__class__.__name__
            if time.time() - S["t_ok"] > VERALTET:
                S["liste"] = []


def alarme(jetzt):
    out = [{k: v for k, v in a.items() if k != "such"} for a in S["liste"]] if S["aktiv"] else []
    if time.time() < S["test_bis"]:
        a = umwandeln({"EinsatzID": "TEST", "EinsatzErzeugt": S["test_start"], "Alarmstufe": "TEST",
                       "Meldebild": "Probealarm – kein echter Einsatz", "Ort": "Neukirchen an der Wild", "Plz": "3595",
                       "Bemerkung": "Nur zum Ausprobieren, verschwindet nach 3 Minuten von selbst",
                       "Dispositionen": [{"Name": "Neukirchen an der Wild", "AlarmTime": S["test_start"]}]}, jetzt)
        a.pop("such")
        a.update(lat=48.681, lon=15.556)
        out.insert(0, a)
    return out


def test_starten(jetzt):
    S.update(test_bis=time.time() + TEST_SEK, test_start=jetzt.strftime("%Y-%m-%dT%H:%M:%S"))


def einschalten(an):
    with _LOCK:
        S.update(aktiv=bool(an), t=0, t_ok=0, liste=[], err="", code="", status="wartet" if an else "aus", roh="")
        _speichern()


def karte(an):
    S["karte"] = bool(an)
    if not an:
        for a in S["liste"]:
            a["lat"] = a["lon"] = None
    _speichern()


def trennen():
    """Zugang vergessen: Beim nächsten Einschalten gibt es einen neuen Code."""
    einschalten(False)
    with _LOCK:
        S["jar"].clear()
        try:
            os.remove(_pfad("wastl_cookies.txt"))
        except OSError:
            pass


def info(mit_code=False):
    d = {"aktiv": S["aktiv"], "status": S["status"], "err": S["err"] if S["aktiv"] else ""}
    if mit_code:
        d.update(code=S["code"], karte=S["karte"], roh=S["roh"], anzahl=len(S["liste"]),
                 stand=int(time.time() - S["t_ok"]) if S["t_ok"] else None, test=time.time() < S["test_bis"])
    return d
