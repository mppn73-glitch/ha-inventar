"""Energie-Berater: misst über Home Assistant mit, rechnet laufend und zeigt Tipps.
Die App schaltet nichts, sie schickt höchstens Nachrichten. Nur Python-Standardbibliothek."""
import json
import os
import sqlite3
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import melder
import netznoe
import rechnen

HA_API = os.environ.get("EB_HA_API", "http://supervisor/core/api")
ARCHIV = os.environ.get("EB_ARCHIV", "https://archive-api.open-meteo.com/v1/archive")
WETTER = os.environ.get("EB_WETTER", "https://api.open-meteo.com/v1/forecast")
DATA = os.environ.get("EB_DATA", "/data")
ERLAUBT = set(os.environ.get("EB_ERLAUBT", "172.30.32.2").split(","))
WWW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "www", "index.html")
Q, MAX_KW, TAKT = 900, 60.0, 10
PLAUSIBEL = 0.9    # so viel einer Viertelstunde muss gemessen sein

HAEUSER = {
    "H51": {"name": "Haus 51", "wr_kw": 6.0, "pv_kw": 12.0,
            "zaehler": "sensor.haus_51_stromzahler_wirkleistung",
            "pv_1": "sensor.haus_51_wechselrichter_wirkleistung", "pv_2": "sensor.wechselrichter_wirkleistung_2",
            "auto": "sensor.goe_344168_nrg_11",
            "akku": "sensor.mg_zs_ev_state_of_charge", "reichweite": "sensor.mg_zs_ev_electric_range", "schicht": True, "steckt": "binary_sensor.goe_344168_car_0", "nachbar": "H27", "zaehler_ende": "haus_51_stromzahler_wirkleistung", "pv_ende": "pv_51"},
    "H27": {"name": "Haus 27", "wr_kw": 10.0, "pv_kw": 22.0,
            "zaehler": "sensor.haus_27_stromzahler_haus_27_wirkleistung",
            "pv_1": "sensor.haus_27_wechselrichter_rechts_wirkleistung", "pv_2": "sensor.wechselrichter_wirkleistung_3",
            "auto": "sensor.goe_348231_nrg_11",
            "akku": "", "reichweite": "", "schicht": False, "steckt": "binary_sensor.goe_348231_car_0", "nachbar": "H51", "zaehler_ende": "haus_27_stromzahler_haus_27_wirkleistung", "pv_ende": "pv_27"},
}
STANDARD = {"haus": "H51", "wetter_prognose": True}


def optionen():
    o = dict(STANDARD)
    try:
        with open(os.path.join(DATA, "options.json"), encoding="utf-8") as f:
            o.update({k: v for k, v in json.load(f).items() if v not in (None, "")})
    except (OSError, ValueError):
        pass
    return o


OPT = optionen()
HAUS = dict(HAEUSER.get(OPT["haus"], HAEUSER["H51"]))
for _k in ("zaehler", "pv_1", "pv_2", "auto", "akku", "reichweite"):
    if OPT.get("sensor_" + _k):
        HAUS[_k] = OPT["sensor_" + _k].strip()
SENS = {k: HAUS[k] for k in ("zaehler", "pv_1", "pv_2", "auto")}
NACHBAR = HAEUSER[HAUS["nachbar"]]
NSENS = {}     # Sensoren des anderen Hauses, falls Remote Home-Assistant sie hierher holt


# ------------------------------------------------------------ Datenbank
DB_LOCK = threading.Lock()
DB = sqlite3.connect(os.path.join(DATA, "energie.db"), check_same_thread=False)
with DB_LOCK, DB:
    DB.execute("PRAGMA journal_mode=WAL")
    DB.execute("CREATE TABLE IF NOT EXISTS messung(t INTEGER PRIMARY KEY, bezug REAL, einsp REAL, pv REAL, auto REAL)")
    DB.execute("CREATE TABLE IF NOT EXISTS netz(t INTEGER PRIMARY KEY, bezug REAL, einsp REAL)")
    DB.execute("CREATE TABLE IF NOT EXISTS n_messung(t INTEGER PRIMARY KEY, bezug REAL, einsp REAL, pv REAL, auto REAL)")
    DB.execute("CREATE TABLE IF NOT EXISTS n_netz(t INTEGER PRIMARY KEY, bezug REAL, einsp REAL)")

    DB.execute("CREATE TABLE IF NOT EXISTS messfehler(tab TEXT, art TEXT, t INTEGER, kwh REAL, PRIMARY KEY(tab, art, t))")
    DB.execute("CREATE TABLE IF NOT EXISTS tagessumme(tab TEXT, art TEXT, tag TEXT, PRIMARY KEY(tab, art, tag))")

    for _t in ("netz", "n_netz"):          # ab 1.1: Anteil der Energiegemeinschaft
        _da = {x[1] for x in DB.execute(f"PRAGMA table_info({_t})")}
        for _s in ("eeg_bezug", "eeg_einsp"):
            if _s not in _da:
                DB.execute(f"ALTER TABLE {_t} ADD COLUMN {_s} REAL")


# vor = "" dieses Haus, "n_" das andere Haus
def speichern(zeilen, vor=""):
    with DB_LOCK, DB:
        DB.executemany(f"INSERT OR REPLACE INTO {vor}messung VALUES(?,?,?,?,?)", zeilen)


def messwerte(vor=""):
    with DB_LOCK:
        r = DB.execute(f"SELECT t,bezug,einsp,pv,auto FROM {vor}messung ORDER BY t").fetchall()
    return [dict(zip(("t", "bezug", "einsp", "pv", "auto"), x)) for x in r]


def alle_werte(mess, vor=""):
    """Netzbetreiber-Daten gehen vor, die eigene Messung füllt den Rest."""
    with DB_LOCK:
        netz = {t: r for t, *r in DB.execute(f"SELECT t,bezug,einsp,eeg_bezug,eeg_einsp FROM {vor}netz WHERE bezug IS NOT NULL AND einsp IS NOT NULL")}
    d = {x["t"]: x for x in mess}
    for t, (b, e, gb, ge) in netz.items():
        d[t] = {**d.get(t, {"pv": None, "auto": None}), "t": t, "bezug": b, "einsp": e, "eeg_b": gb, "eeg_e": ge}
    return [d[t] for t in sorted(d)]


# ------------------------------------------------------------ Home Assistant
def token():
    t = os.environ.get("SUPERVISOR_TOKEN", "")
    for p in ("/run/s6/container_environment/SUPERVISOR_TOKEN", "/var/run/s6/container_environment/SUPERVISOR_TOKEN"):
        if t:
            break
        try:
            with open(p) as f:
                t = f.read().strip()
        except OSError:
            pass
    return t


def ha(pfad, body=None, timeout=20):
    req = urllib.request.Request(HA_API + pfad, method="POST" if body is not None else "GET",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


EINHEIT = {}


def kw(wert, ent):
    try:
        v = float(wert) * {"W": 0.001, "MW": 1000.0}.get(EINHEIT.get(ent, "W"), 1.0)
    except (TypeError, ValueError):
        return None
    return v if abs(v) <= MAX_KW else None     # Huawei liefert beim Aufwachen manchmal Millionen


def zustand(ent):
    """(kW oder None, Sensor vorhanden?)"""
    try:
        s = ha("/states/" + urllib.parse.quote(ent), timeout=8)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None, False
        raise
    u = s.get("attributes", {}).get("unit_of_measurement")
    if u:
        EINHEIT[ent] = u
    return kw(s.get("state"), ent), True


def steckt():
    """Ist das Auto angesteckt? None, wenn die Wallbox es gerade nicht sagt."""
    try:
        return {"on": True, "off": False}.get(ha("/states/" + HAUS["steckt"], timeout=8).get("state"))
    except (urllib.error.URLError, ValueError, OSError):
        pass
    return None


SONNE = {"nacht": False, "t": 0}


def nacht():
    if time.time() - SONNE["t"] > 300:
        try:
            SONNE["nacht"] = ha("/states/sun.sun", timeout=8).get("state") == "below_horizon"
            SONNE["t"] = time.time()
        except Exception:
            pass
    return SONNE["nacht"]


def pv_aus(w, dunkel):
    if "pv_2" in w:
        return pv_summe(w["pv_1"], w["pv_2"], dunkel)
    return None if w.get("pv_1") is None else max(0.0, w["pv_1"])


def pv_summe(a, b, dunkel):
    """Nachts schlafen die Wechselrichter: das ist eine echte Null. Tagsüber ist ein fehlender Wert ein Ausfall."""
    if a is None and b is None:
        return 0.0 if dunkel else None
    if (a is None or b is None) and not dunkel:
        return None
    return max(0.0, (a or 0) + (b or 0))


class Sammler:
    """Zählt Leistung über die Zeit zu Viertelstunden zusammen."""
    def __init__(self):
        self.q = {}

    def dazu(self, von, bis, netz, pv, auto):
        while von < bis:
            t = int(von // Q * Q)
            e = min(bis, t + Q)
            h = (e - von) / 3600
            x = self.q.setdefault(t, [0.0] * 7)    # bezug einsp dauer pv dauer auto dauer
            if netz is not None:
                x[0] += max(0, -netz) * h; x[1] += max(0, netz) * h; x[2] += h
            if pv is not None:
                x[3] += pv * h; x[4] += h
            if auto is not None:
                x[5] += max(0, auto) * h; x[6] += h
            von = e

    def fertig(self, bis):
        """Abgeschlossene Viertelstunden herausgeben; zu lückenhafte fallen weg."""
        aus = []
        for t in sorted(self.q):
            if t + Q > bis:
                continue
            b, e, d, pv, dp, au, da = self.q.pop(t)
            if d >= 0.25 * PLAUSIBEL:
                f = 0.25 / d
                aus.append((t, b * f, e * f, pv * 0.25 / dp if dp >= 0.25 * PLAUSIBEL else None,
                            au * 0.25 / da if da >= 0.25 * PLAUSIBEL else None))
        return aus


LIVE = {"t": 0, "fehlt": [], "fehler": "", "netz": None, "pv": None, "auto": None, "nachbar": None, "steckt": None}


def datei_lesen(name, sonst):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return sonst


def datei_schreiben(name, wert):
    p = os.path.join(DATA, name)
    with open(p + ".neu", "w", encoding="utf-8") as f:
        json.dump(wert, f)
    os.replace(p + ".neu", p)


NACHRICHT = {**melder.STANDARD, **datei_lesen("nachricht.json", {})}
PREISE = datei_lesen("preise.json", None)
EEG_FRUEHER = [tuple(x) for x in datei_lesen("eeg_frueher.json", rechnen.EEG_FRUEHER)]
try:
    PREISE = rechnen.preise_pruefen(PREISE) if PREISE else None
except ValueError:
    PREISE = None
AUSNAHMEN = datei_lesen("schicht.json", {})
RHYTHMUS = {**rechnen.RHYTHMUS_VORGABE, **datei_lesen("rhythmus.json", {})}


def schichtplan(zurueck=2, tage=12):
    h = rechnen.lokal(time.time()).date()
    return rechnen.schichten(h - rechnen.dt.timedelta(days=zurueck), tage, RHYTHMUS, AUSNAHMEN)


MELDER = melder.Melder(datei_lesen("gemeldet.json", {}))
HANDYS = []


def senden(titel, text, art):
    """An alle gewählten Handys. Liefert die Zahl der erfolgreichen."""
    gut = 0
    for g in NACHRICHT["geraete"]:
        try:
            ha("/services/notify/" + urllib.parse.quote(g), {"title": titel, "message": f"{HAUS['name']}: {text}",
                                                             "data": {"tag": "energie_" + art, "channel": "Energie-Berater"}})
            gut += 1
        except Exception as e:
            print("Nachricht an", g, "nicht möglich:", e)
    return gut


def mitmessen():
    s, ns, vor = Sammler(), Sammler(), None
    while True:
        jetzt = time.time()
        try:
            w, fehlt = {}, []
            for k, ent in SENS.items():
                w[k], da = zustand(ent)
                if not da:
                    fehlt.append(ent)
            pv = pv_aus(w, nacht())
            LIVE.update(t=jetzt, fehlt=fehlt, fehler="", netz=w["zaehler"], pv=pv, auto=w["auto"])
            nw = {k: zustand(e)[0] for k, e in dict(NSENS).items()}
            LIVE["steckt"] = steckt()
            LIVE["nachbar"] = nw.get("zaehler")
            if vor and jetzt - vor <= 45:
                s.dazu(vor, jetzt, w["zaehler"], pv, w["auto"])
                if nw:
                    ns.dazu(vor, jetzt, nw.get("zaehler"), pv_aus(nw, False), None)
            if NACHRICHT["geraete"]:
                m = MELDER.pruefe(vor or 0, jetzt, w["zaehler"], w["auto"], NACHRICHT, None if HAUS["schicht"] else LIVE["steckt"])
                if m:
                    datei_schreiben("gemeldet.json", MELDER.stand)
                    threading.Thread(target=senden, args=(m[1], m[2], m[0]), daemon=True).start()
            vor = jetzt
            for x, tab in ((s, ""), (ns, "n_")):
                z = x.fertig(jetzt)
                if z:
                    speichern(z, tab)
        except Exception as e:
            LIVE.update(fehler=f"Home Assistant antwortet nicht ({type(e).__name__})", netz=None, pv=None, auto=None, nachbar=None)
        time.sleep(max(1, TAKT - (time.time() - jetzt)))


MG = {"stand": None, "km": None, "t": None}


def auto_lesen():
    """Akkustand und Reichweite. Das Auto meldet sich nur ab und zu, darum bleibt der letzte Wert samt Uhrzeit stehen."""
    for k, ent in (("stand", HAUS["akku"]), ("km", HAUS["reichweite"])):
        if not ent:
            continue
        try:
            s = ha("/states/" + urllib.parse.quote(ent), timeout=8)
            MG[k] = float(s["state"])
            if k == "stand":
                MG["t"] = datetime.fromisoformat((s.get("last_updated") or s["last_changed"]).replace("Z", "+00:00")).timestamp()
        except (urllib.error.URLError, KeyError, ValueError, OSError):
            pass


def auto_schleife():
    while True:
        auto_lesen()
        time.sleep(60)


def umsehen():
    """Handys und die Sensoren des anderen Hauses suchen."""
    try:
        d = next((x["services"] for x in ha("/services") if x["domain"] == "notify"), {})
        HANDYS[:] = sorted(k for k in d if k.startswith("mobile_app_"))
        da = [x["entity_id"] for x in ha("/states")]
        for k, opt, ende in (("zaehler", "sensor_nachbar", NACHBAR["zaehler_ende"]), ("pv_1", "sensor_nachbar_pv", NACHBAR["pv_ende"])):
            e = (OPT.get(opt) or "").strip() or next((i for i in sorted(da) if i.startswith("sensor.") and i.endswith(ende) and i not in SENS.values()), "")
            if e:
                NSENS[k] = e
            else:
                NSENS.pop(k, None)
        if "zaehler" not in NSENS:
            NSENS.clear()
    except Exception as e:
        print("Umsehen in Home Assistant:", e)


def nachladen(sens, vor="", tage=10):
    """Lücken aus dem Verlauf von Home Assistant füllen (der reicht normal 10 Tage zurück)."""
    jetzt = time.time()
    with DB_LOCK:
        da = {t for (t,) in DB.execute(f"SELECT t FROM {vor}messung WHERE t>?", (jetzt - tage * 86400 - 86400,))}
    iso = lambda t: urllib.parse.quote(datetime.fromtimestamp(t, timezone.utc).isoformat())
    neu = 0
    ids = list(sens.values()) + ["sun.sun"]
    for n in range(tage, 0, -1):
        von = int((jetzt - n * 86400) // Q * Q)
        bis = min(von + 86400, int(jetzt // Q * Q))
        if all(t in da for t in range(von, bis, Q)):
            continue
        try:
            r = ha(f"/history/period/{iso(von)}?end_time={iso(bis)}&filter_entity_id={','.join(ids)}&minimal_response&no_attributes", timeout=90)
        except Exception as e:
            print("Verlauf nicht ladbar:", e)
            continue
        verl = {}
        for liste in r:
            ent = next((x["entity_id"] for x in liste if "entity_id" in x), None)
            if ent:
                verl[ent] = [(max(von, datetime.fromisoformat(x["last_changed"].replace("Z", "+00:00")).timestamp()), x["state"]) for x in liste]
        punkte = sorted({von, bis} | {t for l in verl.values() for t, _ in l if von <= t < bis})
        idx, akt, s = {e: 0 for e in ids}, {e: None for e in ids}, Sammler()
        for a, b in zip(punkte, punkte[1:]):
            for e in ids:
                l = verl.get(e, [])
                while idx[e] < len(l) and l[idx[e]][0] <= a:
                    akt[e] = l[idx[e]][1]
                    idx[e] += 1
            v = {k: kw(akt[ent], ent) for k, ent in sens.items()}
            s.dazu(a, b, v["zaehler"], pv_aus(v, akt["sun.sun"] == "below_horizon"), v.get("auto"))
        z = [x for x in s.fertig(bis) if x[0] not in da]
        speichern(z, vor)
        neu += len(z)
    if neu:
        print(f"{neu} Viertelstunden aus dem Verlauf ergänzt" + (" (anderes Haus)" if vor else ""))


# ------------------------------------------------------------ Rechnen
ERG = {"analyse": {}, "speicher": {}, "teilen": {"status": "leer"}, "prognose": None, "prognose_fehler": "", "gerechnet": 0}
RECHNEN = threading.Event()
ANTEILE = {}


DACH_DATEI = os.path.join(DATA, "dach.json")


def dach():
    """(Flächen, selbst eingetragen?) – ohne Eingabe eine angenommene Fläche nach Süden."""
    try:
        with open(DACH_DATEI, encoding="utf-8") as f:
            d = rechnen.dach_pruefen(json.load(f))
        if d:
            return d, True
    except (OSError, ValueError):
        pass
    return [{"kwp": HAUS["pv_kw"], "richtung": 180.0, "neigung": 30.0}], False


def wetter(url, flaechen, **mehr):
    """Sonnenstrahlung auf die Dachflächen, nach Leistung gewichtet: {Stundenbeginn: W/m²}."""
    c = ha("/config")
    ges, aus, zahl = sum(x["kwp"] for x in flaechen), {}, {}
    for x in flaechen:
        # open-meteo zählt anders als der Kompass: 0 Süd, -90 Ost, 90 West
        q = urllib.parse.urlencode({"latitude": round(c["latitude"], 1), "longitude": round(c["longitude"], 1),
                                    "hourly": "global_tilted_irradiance", "tilt": x["neigung"], "azimuth": round(x["richtung"] - 180, 1),
                                    "timeformat": "unixtime", **mehr})
        with urllib.request.urlopen(f"{url}?{q}", timeout=40) as r:
            h = json.loads(r.read().decode())["hourly"]
        for t, w in zip(h["time"], h["global_tilted_irradiance"]):
            if w is not None:      # der Wert gilt für die Stunde DAVOR
                aus[t - 3600] = aus.get(t - 3600, 0) + w * x["kwp"] / ges
                zahl[t - 3600] = zahl.get(t - 3600, 0) + 1
    return {t: w for t, w in aus.items() if zahl[t] == len(flaechen)}


JAHR = {"schluessel": None, "werte": {}}


def wetterjahr(aktuell, flaechen):
    """Wetter der letzten 13 Monate, einmal am Tag oder nach neuer Dach-Eingabe geholt und auf der Platte gemerkt."""
    dachteil = json.dumps(flaechen)
    schluessel, datei = time.strftime("%Y-%m-%d") + dachteil, os.path.join(DATA, "wetterjahr.json")
    if not JAHR["werte"]:
        try:
            with open(datei) as f:
                x = json.load(f)
            JAHR.update(schluessel=x["schluessel"], werte={int(t): w for t, w in x["werte"].items()})
        except (OSError, ValueError, KeyError):
            pass
    if JAHR["schluessel"] != schluessel:
        if not (JAHR["schluessel"] or "").endswith(dachteil):
            JAHR.update(schluessel=None, werte={})      # altes Dach: diese Werte passen nicht mehr
        try:
            tag = lambda n: time.strftime("%Y-%m-%d", time.gmtime(time.time() - n * 86400))
            JAHR.update(werte=wetter(ARCHIV, flaechen, start_date=tag(400), end_date=tag(2)), schluessel=schluessel)
            with open(datei, "w") as f:
                json.dump(JAHR, f)
        except Exception as e:
            print("Wetter vom letzten Jahr:", e)
    return {**JAHR["werte"], **aktuell} if JAHR["werte"] else {}


def rechne():
    mess = messwerte()
    pr, werte = PREISE or rechnen.PREIS_VORGABE, alle_werte(mess)
    ant = rechnen.anteile(werte)
    ANTEILE.update(ant)
    ERG["gemeinschaft"] = rechnen.gemeinschaft(werte, pr, EEG_FRUEHER)
    ERG["eeg_heute"] = rechnen.gemeinschaft_heute(werte, ant, time.time())
    ERG["analyse"] = rechnen.analyse(mess, pr, ant)
    sonne, jahr = {}, {}
    flaechen, _ = dach()
    if OPT["wetter_prognose"]:
        try:
            sonne = wetter(WETTER, flaechen, past_days=14, forecast_days=2)
            ERG["prognose"] = rechnen.prognose(mess, sonne, time.time())
            ERG["prognose_fehler"] = "" if ERG["prognose"] else "Die Prognose lernt noch deine Anlage kennen. Sie braucht ein paar Tage mit Sonne."
        except Exception as e:
            print("Prognose:", e)
            ERG["prognose"], ERG["prognose_fehler"] = None, "Sonnenvorhersage gerade nicht erreichbar."
        jahr = wetterjahr(sonne, flaechen)
    kwp = sum(x["kwp"] for x in flaechen)
    sp = rechnen.speicher_sofort(werte, jahr, pr, HAUS["wr_kw"], kwp, HAUS["pv_kw"])
    sp["csv"] = csv_stand()
    te = rechnen.teilen(werte, alle_werte(messwerte("n_"), "n_"), jahr, pr, HAUS["wr_kw"], kwp, HAUS["pv_kw"], NACHBAR["pv_kw"])
    sp["eeg"] = {k: round(v[0] * 100) for k, v in ant.items() if 0 in v}
    te["csv"] = csv_stand("n_")
    ERG["teilen"] = te
    ERG["speicher"] = sp
    ERG["gerechnet"] = time.time()


def csv_stand(vor=""):
    aus = {}
    with DB_LOCK:
        for k in ("bezug", "einsp"):
            a, b, n = DB.execute(f"SELECT min(t),max(t),count(*) FROM {vor}netz WHERE {k} IS NOT NULL").fetchone()
            aus[k] = {"von": a, "bis": b, "tage": round(n / 96)} if n else None
    return aus


def melden():
    """Ergebnisse als Sensoren in Home Assistant, damit das Energie Cockpit sie zeigen kann."""
    a, sp, pr = ERG["analyse"], ERG["speicher"], ERG["prognose"]
    def s(name, wert, titel, icon, **attr):
        if wert is None:
            return
        ha(f"/states/sensor.energie_berater_{OPT['haus'][1:]}_{name}", {"state": str(wert)[:250], "attributes": {"friendly_name": titel, "icon": icon, **attr}})
    leist = {"unit_of_measurement": "kW", "device_class": "power"}
    tipps = a.get("tipps") or []
    s("tipp", tipps[0]["titel"] if tipps else "Sammelt noch Daten", "Energie-Tipp", "mdi:lightbulb-on-outline", text=tipps[0]["text"] if tipps else "")
    s("grundlast", a.get("grundlast"), "Dauerverbrauch", "mdi:sleep", unit_of_measurement="W", device_class="power")
    if a.get("spitze"):
        s("monatsspitze", a["spitze"]["kw"], "Monatsspitze", "mdi:chart-bell-curve", **leist)
    if pr:
        p = pr[0]
        s("beste_zeit", f"{p['name']} {p['von']}–{p['bis']} Uhr" if p["von"] is not None else f"{p['name']} kein Überschuss", "Beste Zeit für Geräte", "mdi:clock-check-outline")
    if sp.get("status") in ("jahr", "schaetz"):
        t = f"{rechnen.komma(sp['best'])} kWh" if sp["lohnt"] else "Derzeit keiner"
        if sp["status"] == "schaetz":
            t += " (vorläufig)"
    else:
        t = f"Rechnet noch ({len(sp.get('monate', []))} von 12 Monaten)"
    s("speicher", t, "Speicher-Empfehlung", "mdi:home-battery-outline")


def rechenwerk():
    n = 0
    while True:
        try:
            umsehen()
            if n % 96 == 0:           # beim Start und einmal am Tag
                try:
                    for ent in [*SENS.values(), *NSENS.values()]:
                        zustand(ent)  # Einheiten lernen
                except Exception:
                    pass
                nachladen(SENS)
                if NSENS:
                    nachladen(dict(NSENS), "n_")
            rechne()
        except Exception:
            traceback.print_exc()
        for _ in range(3):            # alle 5 Minuten melden, alle 15 Minuten rechnen
            try:
                melden()
            except Exception as e:
                print("Sensoren melden:", e)
            if RECHNEN.wait(300):
                RECHNEN.clear()
                break
        else:
            n += 1


# ------------------------------------------------------------ Netz NÖ, automatisch
def abruf_neu(pfx):
    return {"an": bool(OPT.get(pfx + "_benutzer") and OPT.get(pfx + "_passwort")), "laeuft": False, "t": None, "ok": None, "fehler": "", "rest": 0}


ABRUF, NABRUF = abruf_neu("netznoe"), abruf_neu("nachbar")
HOLEN = threading.Event()


def ablegen(art, werte, vor=""):
    """Anteil der Gemeinschaft nur überschreiben, wenn das Portal schon einen hat."""
    with DB_LOCK, DB:
        DB.executemany(f"INSERT INTO {vor}netz(t,{art},eeg_{art}) VALUES(?,?,?) ON CONFLICT(t) DO UPDATE SET {art}=excluded.{art}, eeg_{art}=COALESCE(excluded.eeg_{art},eeg_{art})",
                       [(t, v, g) for t, (v, g) in werte.items()])


def fehler_merken(tab, art, werte, raus):
    """Messfehler nur zum Anzeigen. Meldet Netz NÖ später einen richtigen Wert, verschwindet der Eintrag."""
    with DB_LOCK, DB:
        DB.executemany("DELETE FROM messfehler WHERE tab=? AND art=? AND t=?", [(tab, art, t) for t in werte])
        DB.executemany("INSERT OR REPLACE INTO messfehler VALUES(?,?,?,?)", [(tab, art, t, v) for t, v in raus])


def summen_merken(tab, art, werte, summen):
    """Welche Tage nur als Tagessumme da sind. Kommen später Viertelstunden, verschwindet der Eintrag."""
    with DB_LOCK, DB:
        DB.executemany("DELETE FROM tagessumme WHERE tab=? AND art=? AND tag=?", [(tab, art, str(d)) for d in {rechnen.lokal(t).date() for t in werte}])
        DB.executemany("INSERT OR REPLACE INTO tagessumme VALUES(?,?,?)", [(tab, art, str(d)) for d in summen])


def summen_liste():
    with DB_LOCK:
        r = DB.execute("SELECT tab,art,min(tag),max(tag),count(*) FROM tagessumme GROUP BY tab,art").fetchall()
    return [{"nachbar": tab == "n_netz", "art": art, "von": a, "bis": b, "tage": n} for tab, art, a, b, n in r]


def fehler_liste():
    with DB_LOCK:
        r = DB.execute("SELECT tab,art,t,kwh FROM messfehler ORDER BY t DESC").fetchall()
    aus = {}
    for tab, art, t, v in r:
        x = aus.setdefault("nachbar" if tab == "n_netz" else "hier", {"anzahl": 0, "liste": []})
        x["anzahl"] += 1
        if len(x["liste"]) < 20:
            x["liste"].append({"art": art, "t": t, "kw": round(v * 4)})
    return aus


def tage_da(art, vor=""):
    n = {}
    with DB_LOCK:
        for (t,) in DB.execute(f"SELECT t FROM {vor}netz WHERE {art} IS NOT NULL"):
            d = rechnen.lokal(t).date()
            n[d] = n.get(d, 0) + 1
    return {d for d, k in n.items() if k >= 92}


def netznoe_holen(vor=""):
    """vor "" für dieses Haus, "n_" für das andere Haus mit dessen eigenem Zugang."""
    pfx, stand, merk = ("nachbar", NABRUF, "n_zaehlpunkte.json") if vor else ("netznoe", ABRUF, "zaehlpunkte.json")
    p = netznoe.Portal(str(OPT[pfx + "_benutzer"]).strip(), str(OPT[pfx + "_passwort"]))
    p.anmelden()
    try:
        heute = rechnen.lokal(time.time()).date()
        zp = {k: str(OPT.get(o) or "").replace(" ", "") for k, o in (("bezug", pfx + "_zaehlpunkt_bezug"), ("einsp", pfx + "_zaehlpunkt_einspeisung"))}
        if not all(zp.values()):
            zp = datei_lesen(merk, {})
            if not all(zp.get(k) for k in ("bezug", "einsp")):
                zp = netznoe.zuordnen(p, p.zaehlpunkte(), heute)
                if len(zp) < 2:
                    raise netznoe.Fehler("Bezug und Einspeisung sind noch nicht beide erkennbar. Die App probiert es später wieder.")
                datei_schreiben(merk, zp)
        offen = {k: netznoe.tage_offen(tage_da(k, vor), heute) for k in zp}
        stand["rest"] = sum(map(len, offen.values()))
        erster = True
        # erst die letzten Tage für beide, dann die Lücken davor
        for i in range(max(map(len, offen.values()), default=0)):
            for art, tage in offen.items():
                if i < len(tage):
                    w = p.tag(zp[art], tage[i], art)
                    if w:
                        ablegen(art, w, vor)
                    if w or p.raus:
                        fehler_merken(vor + "netz", art, w, p.raus)
                        summen_merken(vor + "netz", art, w, [tage[i]] if p.summe else [])
                    stand["rest"] -= 1
            if erster and i >= netznoe.NACHLAUF - 1:
                erster = False
                RECHNEN.set()
        leer = [n for k, n in (("bezug", "Verbrauch"), ("einsp", "Einspeisung")) if not csv_stand(vor)[k]]
        if leer:
            raise netznoe.Fehler(f"Anmeldung klappt, aber Netz NÖ schickt keine Werte für {' und '.join(leer)}. Bitte in der Konfiguration die Felder Zählpunkt leer machen und die App neu starten.")
    finally:
        p.abmelden()


def netznoe_schleife():
    time.sleep(20)
    plan = {"": 0.0, "n_": 0.0}              # wann das nächste Mal, None = nicht mehr
    while True:
        sofort = HOLEN.is_set()
        HOLEN.clear()
        for vor, stand in (("", ABRUF), ("n_", NABRUF)):
            if not stand["an"] or plan[vor] is None or time.time() < plan[vor] and not sofort:
                continue
            stand.update(laeuft=True, t=time.time())
            warte = 6 * 3600
            try:
                netznoe_holen(vor)
                stand.update(ok=time.time(), fehler="")
            except netznoe.Anmeldung as e:
                stand["fehler"] = f"{e} Bitte in der Konfiguration ausbessern und die App neu starten."
                warte = None              # nicht wiederholen, sonst droht eine Kontosperre
            except netznoe.Fehler as e:
                stand["fehler"], warte = str(e), 3600
            except Exception as e:
                print("Netz NÖ:", type(e).__name__)
                stand["fehler"], warte = "Der Abruf hat nicht geklappt.", 3600
            stand.update(laeuft=False, rest=0)
            plan[vor] = None if warte is None else time.time() + warte
            RECHNEN.set()
        offen = [x for v, x in plan.items() if x is not None and (NABRUF if v else ABRUF)["an"]]
        if not offen:
            return
        HOLEN.wait(max(5, min(offen) - time.time()))


# ------------------------------------------------------------ Webseite
def vergleich(werte, spalte, vor):
    """Passt die Datei zu diesem Haus? Tagessummen mit der eigenen Messung vergleichen."""
    m = {x["t"]: x[spalte] for x in messwerte(vor)}
    g = [(werte[t], m[t]) for t in werte if t in m]
    if len(g) < 96 * 3:
        return ""
    a, b = sum(x for x, _ in g), sum(x for _, x in g)
    if abs(a - b) > 0.35 * max(a, b) and abs(a - b) > 5:
        return f"Achtung: In denselben {round(len(g) / 96)} Tagen stehen in der Datei {round(a)} kWh, gemessen wurden {round(b)} kWh. Ist das die Datei vom richtigen Haus?"
    return ""


class Seite(BaseHTTPRequestHandler):
    server_version = "EnergieBerater"
    sys_version = ""

    def log_message(self, *a):
        pass

    def antwort(self, code, body, typ="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def darf(self):
        if self.client_address[0] in ERLAUBT:
            return True
        self.antwort(403, {"fehler": "Nur über Home Assistant erreichbar"})
        return False

    def do_GET(self):
        pfad = urllib.parse.urlparse(self.path).path.rstrip("/")
        # Den Schichtkalender holt Home Assistant selbst ab, aus dem internen Netz der Apps
        if pfad == "/schicht.ics" and (self.client_address[0].startswith(("172.30.32.", "172.30.33.")) or self.client_address[0] in ERLAUBT):
            ics = rechnen.schicht_ics(rechnen.lokal(time.time()).date(), RHYTHMUS, AUSNAHMEN)
            return self.antwort(200, ics.encode(), "text/calendar; charset=utf-8")
        if not self.darf():
            return
        if pfad in ("", "/index.html"):
            with open(WWW, "rb") as f:
                return self.antwort(200, f.read(), "text/html; charset=utf-8")
        if pfad == "/api/daten":
            return self.antwort(200, {"haus": HAUS["name"], "kennung": OPT["haus"], "abruf": ABRUF, "abruf_nachbar": NABRUF, "messfehler": fehler_liste(), "tagessummen": summen_liste(), "tarif": rechnen.tarif(PREISE or rechnen.PREIS_VORGABE, time.time()), "live": LIVE, "jetzt": time.time(), **ERG,
                                      "opt": {k: OPT[k] for k in STANDARD}, "preise": PREISE or rechnen.PREIS_VORGABE, "preise_eigen": bool(PREISE), "richtwerte": rechnen.PREIS_VORGABE["monate"], "nachbar": NACHBAR["name"], "nachbar_live": bool(NSENS),
                                      "nachricht": {**NACHRICHT, "handys": HANDYS}, "mg": {**MG, "plan": rechnen.auto_plan(MG["stand"], PREISE or rechnen.PREIS_VORGABE, ERG["prognose"], schichtplan(), ANTEILE, time.time())},
                                      "schichten": schichtplan(35, 440), "rhythmus": RHYTHMUS, "hat_schicht": HAUS["schicht"], "hat_akku": bool(HAUS["akku"]),
                                      "anstecken": None if HAUS["akku"] else rechnen.anstecken(LIVE["steckt"], LIVE["netz"], LIVE["auto"], PREISE or rechnen.PREIS_VORGABE, ERG["prognose"], ANTEILE, time.time()), "host": os.environ.get("HOSTNAME", ""),
                                      "dach": dach()[0], "dach_eigen": dach()[1]})
        self.antwort(404, {"fehler": "Nicht gefunden"})

    def do_POST(self):
        if not self.darf():
            return
        u = urllib.parse.urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20_000_000:
            self.close_connection = True
            return self.antwort(413, {"fehler": "Die Datei ist zu groß."})
        roh = self.rfile.read(n)
        if u.path == "/api/csv":
            q = urllib.parse.parse_qs(u.query)
            art, vor = q.get("art", [""])[0], "n_" if q.get("haus") == ["nachbar"] else ""
            if art not in ("bezug", "einsp"):
                return self.antwort(400, {"fehler": "Art fehlt"})
            try:
                raus, summen = [], []
                w = rechnen.csv_lesen(roh, art, raus, summen)
                g = rechnen.csv_eeg(roh, art)
            except ValueError as e:
                return self.antwort(400, {"fehler": str(e)})
            with DB_LOCK, DB:
                DB.executemany(f"INSERT INTO {vor}netz(t,{art},eeg_{art}) VALUES(?,?,?) ON CONFLICT(t) DO UPDATE SET {art}=excluded.{art}, eeg_{art}=excluded.eeg_{art}",
                               [(t, v, g.get(t)) for t, v in w.items()])
                DB.executemany(f"UPDATE {vor}netz SET {art}=NULL, eeg_{art}=NULL WHERE t=?", [(t,) for t, _ in raus])
            fehler_merken(vor + "netz", art, w, raus)
            summen_merken(vor + "netz", art, w, summen)
            RECHNEN.set()
            return self.antwort(200, {"tage": round(len(w) / 96), "kwh": round(sum(w.values())), "eeg": round(sum(g.values())), "messfehler": len(raus), "warnung": vergleich(w, art, vor)})
        if u.path == "/api/abruf":
            if not ABRUF["an"] or ABRUF["laeuft"] or "Passwort" in ABRUF["fehler"] or time.time() - (ABRUF["t"] or 0) < 300:
                return self.antwort(400, {"fehler": "Gerade erst abgerufen. Bitte in ein paar Minuten noch einmal." if ABRUF["an"] and not ABRUF["fehler"] else ABRUF["fehler"] or "Der Abruf ist nicht eingerichtet."})
            HOLEN.set()
            return self.antwort(200, {"ok": True})
        if u.path == "/api/dach":
            try:
                d = rechnen.dach_pruefen(json.loads(roh.decode()))
            except ValueError as e:
                return self.antwort(400, {"fehler": str(e) if "Fläche" in str(e) else "Eingabe unlesbar"})
            datei_schreiben("dach.json", d)
            RECHNEN.set()
            return self.antwort(200, {"ok": True})
        if u.path == "/api/rhythmus":
            try:
                RHYTHMUS.update(rechnen.rhythmus_pruefen(json.loads(roh.decode())))
            except ValueError:
                return self.antwort(400, {"fehler": "Eingabe unlesbar"})
            datei_schreiben("rhythmus.json", RHYTHMUS)
            return self.antwort(200, {"ok": True})
        if u.path == "/api/schicht":
            try:
                x = json.loads(roh.decode())
                tag, art = datetime.strptime(x["tag"], "%Y-%m-%d").strftime("%Y-%m-%d"), x["art"]
                if art not in ("f", "e", "s", "n", ""):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self.antwort(400, {"fehler": "Eingabe unlesbar"})
            t = rechnen.dt.date.fromisoformat(tag)
            if art == (rechnen.schicht_am(t, RHYTHMUS, {}) or "f"):
                art = ""                     # entspricht dem Rhythmus: keine Ausnahme nötig
            alt = str(rechnen.lokal(time.time()).date() - rechnen.dt.timedelta(days=40))
            neu = {k: v for k, v in {**AUSNAHMEN, tag: art}.items() if v and k >= alt}
            AUSNAHMEN.clear()
            AUSNAHMEN.update(neu)
            datei_schreiben("schicht.json", AUSNAHMEN)
            return self.antwort(200, {"ok": True})
        if u.path == "/api/preise":
            global PREISE, EEG_FRUEHER
            alt = (PREISE or rechnen.PREIS_VORGABE)["eeg_ein"]
            try:
                PREISE = rechnen.preise_pruefen(json.loads(roh.decode()))
            except ValueError as e:
                return self.antwort(400, {"fehler": "Eingabe unlesbar" if isinstance(e, (json.JSONDecodeError, UnicodeDecodeError)) else str(e)})
            datei_schreiben("preise.json", PREISE)
            EEG_FRUEHER = rechnen.eeg_wechsel(EEG_FRUEHER, alt, PREISE["eeg_ein"], rechnen.lokal(time.time()).date())
            datei_schreiben("eeg_frueher.json", EEG_FRUEHER)
            RECHNEN.set()
            return self.antwort(200, {"ok": True})
        if u.path == "/api/nachricht":
            try:
                NACHRICHT.update(melder.pruefen(json.loads(roh.decode())))
            except ValueError as e:
                return self.antwort(400, {"fehler": "Eingabe unlesbar" if isinstance(e, (json.JSONDecodeError, UnicodeDecodeError)) else str(e)})
            datei_schreiben("nachricht.json", NACHRICHT)
            return self.antwort(200, {"ok": True})
        if u.path == "/api/nachricht/test":
            n = senden("Energie-Berater", "Die Nachrichten funktionieren.", "test")
            if n < len(NACHRICHT["geraete"]) or not n:
                return self.antwort(400, {"fehler": "Nicht angekommen. Ist ein Handy gewählt und gespeichert?" if not n else "Nicht alle Handys sind erreichbar."})
            return self.antwort(200, {"ok": True})
        if u.path == "/api/csv/loeschen":
            with DB_LOCK, DB:
                DB.execute("DELETE FROM n_netz" if u.query == "haus=nachbar" else "DELETE FROM netz")
                for x in ("messfehler", "tagessumme"):
                    DB.execute(f"DELETE FROM {x} WHERE tab=?", ("n_netz" if u.query == "haus=nachbar" else "netz",))
            RECHNEN.set()
            return self.antwort(200, {"ok": True})
        self.antwort(404, {"fehler": "Nicht gefunden"})


if __name__ == "__main__":
    print(f"Energie-Berater für {HAUS['name']}:", ", ".join(SENS.values()))
    threading.Thread(target=mitmessen, daemon=True).start()
    if HAUS["akku"]:
        threading.Thread(target=auto_schleife, daemon=True).start()
    threading.Thread(target=rechenwerk, daemon=True).start()
    if ABRUF["an"] or NABRUF["an"]:
        threading.Thread(target=netznoe_schleife, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("EB_PORT", 8099))), Seite).serve_forever()
