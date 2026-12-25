"""Lagedaten für den Feuerwehr-Infoscreen.

Wetter (Open-Meteo), amtliche Unwetterwarnungen (GeoSphere Austria),
Waldbrand-Schätzung aus Wetterdaten, Termine aus einem iCal-Kalender,
laufende Alarme aus blaulichtSMS (Dashboard-Schnittstelle) und
Adresssuche (OpenStreetMap Nominatim). Nur Python-Standardbibliothek.
"""
import datetime as dt
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import wastl

UA = "FF-Pruefkartei/1.1 (Home Assistant App einer Freiwilligen Feuerwehr)"
OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
WARN_URL = "https://warnungen.zamg.at/wsapp/api/getWarningsForCoords"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
BLAULICHT = "https://api.blaulichtsms.net/blaulicht"

_CACHE = {}
_CLOCK = threading.Lock()
_KEYLOCKS = {}


def http(url, data=None, headers=None, timeout=15, raw=False):
    h = {"User-Agent": UA, "Accept": "application/json, text/calendar, */*"}
    h.update(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read()
    if raw:
        return b.decode("utf-8", "replace")
    return json.loads(b.decode("utf-8"))


def cached(key, ttl, fn, fail_ttl=60):
    """Ergebnis zwischenspeichern; bei Fehler das letzte gute Ergebnis weitergeben."""
    with _CLOCK:
        lk = _KEYLOCKS.setdefault(key, threading.Lock())
        ent = _CACHE.get(key)
        if ent and time.time() - ent["t"] < (ttl if ent.get("ok") else fail_ttl):
            return ent
    with lk:
        with _CLOCK:
            ent = _CACHE.get(key)
            if ent and time.time() - ent["t"] < (ttl if ent.get("ok") else fail_ttl):
                return ent
        try:
            new = {"t": time.time(), "ok": True, "data": fn(), "err": ""}
        except Exception as e:  # letzte gute Daten behalten
            old = _CACHE.get(key) or {}
            new = {"t": time.time(), "ok": False, "data": old.get("data"), "err": str(e)[:200],
                   "stale": bool(old.get("data"))}
        with _CLOCK:
            _CACHE[key] = new
        return new


# ------------------------------------------------------------------ Zeit (Österreich)
def _last_sunday(year, month):
    d = dt.date(year, month, 31 if month in (3, 10) else 30)
    while d.weekday() != 6:
        d -= dt.timedelta(days=1)
    return d


def vienna_offset(utc):
    """MEZ/MESZ ohne tzdata (alpine): Sommerzeit letzter So. März 01:00 UTC bis letzter So. Okt. 01:00 UTC."""
    y = utc.year
    s = dt.datetime.combine(_last_sunday(y, 3), dt.time(1))
    e = dt.datetime.combine(_last_sunday(y, 10), dt.time(1))
    return dt.timedelta(hours=2 if s <= utc.replace(tzinfo=None) < e else 1)


def now_local():
    u = dt.datetime.utcnow()
    return u + vienna_offset(u)


# ------------------------------------------------------------------ Wetter
def wetter(lat, lon):
    q = {
        "latitude": "%.4f" % lat, "longitude": "%.4f" % lon, "timezone": "Europe/Vienna",
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,"
                   "wind_speed_10m,wind_gusts_10m,wind_direction_10m,is_day",
        "hourly": "temperature_2m,precipitation_probability,precipitation,weather_code,wind_gusts_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,"
                 "wind_gusts_10m_max,relative_humidity_2m_min,snowfall_sum,sunrise,sunset",
        "past_days": "14", "forecast_days": "7", "wind_speed_unit": "kmh",
    }
    d = http(OPEN_METEO + "?" + urllib.parse.urlencode(q))
    daily = d.get("daily") or {}
    days = daily.get("time") or []
    today = now_local().date().isoformat()
    ti = days.index(today) if today in days else max(0, len(days) - 7)

    def col(name, i):
        a = daily.get(name) or []
        return a[i] if i < len(a) else None

    vorschau = []
    for i in range(ti, min(ti + 7, len(days))):
        vorschau.append({"tag": days[i], "code": col("weather_code", i), "max": col("temperature_2m_max", i),
                         "min": col("temperature_2m_min", i), "regen": col("precipitation_sum", i),
                         "regenP": col("precipitation_probability_max", i), "boeen": col("wind_gusts_10m_max", i),
                         "feuchteMin": col("relative_humidity_2m_min", i), "schnee": col("snowfall_sum", i),
                         "auf": (col("sunrise", i) or "")[11:16], "unter": (col("sunset", i) or "")[11:16]})
    vergangen = [{"tag": days[i], "regen": col("precipitation_sum", i), "max": col("temperature_2m_max", i)}
                 for i in range(0, ti)]
    hourly = d.get("hourly") or {}
    ht = hourly.get("time") or []
    nowkey = now_local().strftime("%Y-%m-%dT%H:00")
    hi = ht.index(nowkey) if nowkey in ht else 0
    stunden = []
    for i in range(hi, min(hi + 12, len(ht))):
        stunden.append({"t": ht[i][11:16], "temp": (hourly.get("temperature_2m") or [None])[i],
                        "regenP": (hourly.get("precipitation_probability") or [None] * len(ht))[i],
                        "regen": (hourly.get("precipitation") or [None] * len(ht))[i],
                        "code": (hourly.get("weather_code") or [None] * len(ht))[i]})
    return {"jetzt": d.get("current") or {}, "tage": vorschau, "vergangen": vergangen, "stunden": stunden}


def waldbrand(w, verordnung=False):
    """Eigene, grobe Abschätzung aus Wetterdaten – KEIN amtlicher Wert."""
    if not w or not w.get("tage"):
        return None
    heute = w["tage"][0]
    hist = (w.get("vergangen") or []) + [heute]
    trocken = 0
    for d in reversed(hist[:-1]):
        if (d.get("regen") or 0) >= 2:
            break
        trocken += 1
    regen7 = sum((d.get("regen") or 0) for d in hist[-8:-1])
    tmax = heute.get("max") if heute.get("max") is not None else 10
    rh = heute.get("feuchteMin") if heute.get("feuchteMin") is not None else 60
    boe = heute.get("boeen") or 0
    p = 0
    p += 0 if trocken < 3 else 1 if trocken < 7 else 2 if trocken < 14 else 3
    p += 1 if tmax >= 25 else 0
    p += 1 if tmax >= 30 else 0
    p += 1 if rh < 35 else 0
    p += 1 if rh < 25 else 0
    p += 1 if boe >= 45 else 0
    if regen7 >= 15:
        p -= 1
    if rh >= 65:
        p -= 1
    if now_local().month in (11, 12, 1, 2):  # Vegetationsruhe, meist feucht
        p -= 1
    if (heute.get("regen") or 0) >= 2:
        p -= 1
    if tmax < 8 or (heute.get("schnee") or 0) > 0 or (heute.get("regen") or 0) >= 5:
        p -= 2
    stufe = max(1, min(5, 1 + p))
    namen = {1: "sehr gering", 2: "gering", 3: "mittel", 4: "hoch", 5: "sehr hoch"}
    return {"stufe": stufe, "text": namen[stufe], "trockenTage": trocken, "regen7": round(regen7, 1),
            "tmax": tmax, "feuchteMin": rh, "boeen": boe, "verordnung": bool(verordnung)}


# ------------------------------------------------------------------ Warnungen
WARNTYP = {1: "Sturm", 2: "Regen", 3: "Schnee", 4: "Glatteis", 5: "Gewitter", 6: "Hitze", 7: "Kälte"}
WARNSTUFE = {1: "gelb", 2: "orange", 3: "rot"}


def warnungen(lat, lon):
    d = http(WARN_URL + "?" + urllib.parse.urlencode({"lon": "%.4f" % lon, "lat": "%.4f" % lat, "lang": "de"}))
    props = d.get("properties") or {}
    ort = ((props.get("location") or {}).get("properties") or {}).get("name") or ""
    out = []
    for w in props.get("warnings") or []:
        p = w.get("properties") or w
        raw = p.get("rawinfo") or {}
        typ = int(raw.get("wtype") or p.get("warntypid") or 0)
        lvl = int(raw.get("wlevel") or p.get("warnstufeid") or 0)
        try:
            beg = int(raw.get("start"))
            end = int(raw.get("end"))
        except (TypeError, ValueError):
            beg = end = None
        out.append({"typ": WARNTYP.get(typ, "Warnung"), "typId": typ, "stufe": WARNSTUFE.get(lvl, ""), "stufeId": lvl,
                    "von": beg, "bis": end, "vonText": p.get("begin") or "", "bisText": p.get("end") or "",
                    "text": (p.get("text") or "").strip(), "auswirkung": (p.get("auswirkungen") or "").strip(),
                    "empfehlung": (p.get("empfehlungen") or "").strip(), "meteo": (p.get("meteotext") or "").strip()})
    out.sort(key=lambda x: (-x["stufeId"], x["von"] or 0))
    return {"ort": ort, "liste": out}


# ------------------------------------------------------------------ Kalender (iCal)
def _ics_lines(text):
    out = []
    for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if ln[:1] in (" ", "\t") and out:
            out[-1] += ln[1:]
        else:
            out.append(ln)
    return out


def _ics_unescape(s):
    return s.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def _ics_dt(val, params):
    """-> (datetime lokal, ganztägig)"""
    v = val.strip()
    if "VALUE=DATE" in params or re.fullmatch(r"\d{8}", v):
        return dt.datetime.strptime(v[:8], "%Y%m%d"), True
    utc = v.endswith("Z")
    t = dt.datetime.strptime(v.rstrip("Z")[:15], "%Y%m%dT%H%M%S")
    if utc:
        t = t + vienna_offset(t)
    return t, False


def _add_months(d, n):
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    try:
        return d.replace(year=y, month=m)
    except ValueError:
        return None


def parse_ics(text, von, bis):
    events, cur = [], None
    for ln in _ics_lines(text):
        if ln == "BEGIN:VEVENT":
            cur = {"ex": set()}
            continue
        if ln == "END:VEVENT":
            if cur and cur.get("start"):
                events.append(cur)
            cur = None
            continue
        if cur is None or ":" not in ln:
            continue
        head, val = ln.split(":", 1)
        name = head.split(";")[0].upper()
        params = head[len(name):].upper()
        try:
            if name == "DTSTART":
                cur["start"], cur["ganz"] = _ics_dt(val, params)
            elif name == "DTEND":
                cur["ende"], _ = _ics_dt(val, params)
            elif name == "SUMMARY":
                cur["titel"] = _ics_unescape(val)
            elif name == "LOCATION":
                cur["ort"] = _ics_unescape(val)
            elif name == "RRULE":
                cur["rrule"] = dict(x.split("=", 1) for x in val.split(";") if "=" in x)
            elif name == "EXDATE":
                for x in val.split(","):
                    cur["ex"].add(_ics_dt(x, params)[0].date())
            elif name == "STATUS" and val.strip().upper() == "CANCELLED":
                cur["abgesagt"] = True
        except Exception:
            continue
    out = []
    wd = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
    for e in events:
        if e.get("abgesagt"):
            continue
        dauer = (e["ende"] - e["start"]) if e.get("ende") else dt.timedelta(0)
        starts = [e["start"]]
        r = e.get("rrule")
        if r:
            starts = []
            freq = r.get("FREQ", "")
            iv = max(1, int(r.get("INTERVAL", "1") or 1))
            cnt = int(r["COUNT"]) if r.get("COUNT", "").isdigit() else None
            until = None
            if r.get("UNTIL"):
                try:
                    until = _ics_dt(r["UNTIL"], "")[0]
                except Exception:
                    until = None
            days = [wd[x[-2:]] for x in r.get("BYDAY", "").split(",") if x[-2:] in wd]
            n, i, t0 = 0, 0, e["start"]
            while i < 800:
                if freq == "DAILY":
                    cands = [t0 + dt.timedelta(days=i * iv)]
                elif freq == "WEEKLY":
                    wk = t0 + dt.timedelta(weeks=i * iv)
                    monday = wk - dt.timedelta(days=wk.weekday())
                    cands = sorted(monday + dt.timedelta(days=x) for x in (days or [t0.weekday()]))
                    cands = [c.replace(hour=t0.hour, minute=t0.minute) for c in cands if c >= t0]
                elif freq == "MONTHLY":
                    c = _add_months(t0, i * iv)
                    cands = [c] if c else []
                elif freq == "YEARLY":
                    c = _add_months(t0, 12 * i * iv)
                    cands = [c] if c else []
                else:
                    cands = [t0] if i == 0 else []
                    if i > 0:
                        break
                stop = False
                for c in cands:
                    if until and c > until or cnt is not None and n >= cnt or c > bis:
                        stop = True
                        break
                    n += 1
                    starts.append(c)
                if stop:
                    break
                i += 1
        for s in starts:
            if s.date() in e["ex"]:
                continue
            en = s + dauer
            if en < von and s < von or s > bis:
                continue
            ganz = e.get("ganz", False)
            out.append({"titel": e.get("titel", "Termin"), "ort": e.get("ort", ""), "ganz": ganz,
                        "datum": s.date().isoformat(), "zeit": "" if ganz else s.strftime("%H:%M"),
                        "bis": "" if ganz else en.strftime("%H:%M"),
                        "bisDatum": ((en - dt.timedelta(days=1)) if ganz and dauer else en).date().isoformat()})
    out.sort(key=lambda x: (x["datum"], x["zeit"]))
    return out[:300]


def kalender(url):
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    text = http(url, raw=True, timeout=20)
    if "BEGIN:VCALENDAR" not in text:
        raise RuntimeError("Adresse liefert keinen iCal-Kalender")
    heute = now_local().replace(hour=0, minute=0, second=0, microsecond=0)
    return parse_ics(text, heute - dt.timedelta(days=40), heute + dt.timedelta(days=200))


# ------------------------------------------------------------------ blaulichtSMS
_BL = {"session": "", "lock": threading.Lock()}


def _kurzname(name, art):
    name = " ".join(str(name or "").split())
    if art == "voll" or not name:
        return name
    if art == "keine":
        return ""
    teile = name.split(" ")
    if len(teile) == 1:
        return teile[0]
    # blaulichtSMS führt meist "Nachname Vorname" oder "Vorname Nachname" – kurz: erstes Wort + Initiale
    return teile[0] + " " + teile[-1][0] + "."


def blaulicht(opts):
    kunde, user, pw = opts.get("bl_kunde"), opts.get("bl_user"), opts.get("bl_pass")
    if not (kunde and user and pw):
        return None

    def login():
        r = http(BLAULICHT + "/api/alarm/v1/dashboard/login",
                 {"username": user, "password": pw, "customerId": kunde}, timeout=15)
        if not r.get("success"):
            raise RuntimeError("blaulichtSMS-Anmeldung abgelehnt: " + str(r.get("error") or ""))
        _BL["session"] = r["sessionId"]

    with _BL["lock"]:
        if not _BL["session"]:
            login()
        try:
            d = http(BLAULICHT + "/api/alarm/v1/dashboard/" + urllib.parse.quote(_BL["session"]), timeout=15)
        except urllib.error.HTTPError as e:
            if e.code != 401:
                raise
            login()
            d = http(BLAULICHT + "/api/alarm/v1/dashboard/" + urllib.parse.quote(_BL["session"]), timeout=15)
    stunden = float(opts.get("einsatz_stunden") or 3)
    art = opts.get("einsatz_namen") or "kurz"
    jetzt = dt.datetime.utcnow()
    out = []
    for a in d.get("alarms") or []:
        try:
            t = dt.datetime.strptime(str(a.get("alarmDate", ""))[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            continue
        ende = None
        try:
            ende = dt.datetime.strptime(str(a.get("endDate") or "")[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            pass
        aktiv = (jetzt - t).total_seconds() < stunden * 3600 or (ende and ende > jetzt)
        geo = a.get("geolocation") or {}
        co = geo.get("coordinates") or {}
        rk = {"yes": [], "no": [], "offen": 0}
        for rcp in a.get("recipients") or []:
            part = str(rcp.get("participation") or "").lower()
            fn = [f.get("shortForm") or f.get("name") for f in (rcp.get("functions") or []) if f]
            eintrag = {"name": _kurzname(rcp.get("name"), art), "fn": [x for x in fn if x][:4],
                       "info": str(rcp.get("participationMessage") or "")[:40]}
            if part == "yes":
                rk["yes"].append(eintrag)
            elif part == "no":
                rk["no"].append(eintrag)
            else:
                rk["offen"] += 1
        out.append({"quelle": "blaulichtSMS", "id": a.get("alarmId"), "aktiv": bool(aktiv),
                    "start": (t + vienna_offset(t)).strftime("%Y-%m-%dT%H:%M:%S"),
                    "text": str(a.get("alarmText") or "").strip(), "autor": a.get("authorName") or "",
                    "adresse": geo.get("address") or "", "lat": co.get("lat"), "lon": co.get("lon"),
                    "gruppen": [g.get("groupName") for g in (a.get("alarmGroups") or []) if g.get("groupName")],
                    "alarmiert": a.get("usersAlertedCount"), "rueckmeldung": bool(a.get("needsAcknowledgement")),
                    "komme": rk["yes"], "kommeNicht": rk["no"], "offen": rk["offen"]})
    out.sort(key=lambda x: x["start"], reverse=True)
    return out


# ------------------------------------------------------------------ Adresse suchen
def geocode(q, lat=None, lon=None):
    p = {"q": q, "format": "jsonv2", "limit": "5", "countrycodes": "at", "addressdetails": "0"}
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        lat, lon = 48.681, 15.556  # Neukirchen an der Wild
    if lat is not None and lon is not None:
        p["viewbox"] = "%.3f,%.3f,%.3f,%.3f" % (lon - 0.6, lat + 0.4, lon + 0.6, lat - 0.4)
    r = http(NOMINATIM + "?" + urllib.parse.urlencode(p), headers={"Accept-Language": "de"}, timeout=15)
    return [{"name": x.get("display_name", ""), "lat": float(x["lat"]), "lon": float(x["lon"])} for x in r[:5]]


# ------------------------------------------------------------------ Gesamt
def lage(state, opts):
    s = (state or {}).get("settings") or {}
    try:
        lat = float(s.get("lat") or opts.get("lat") or 48.681)
        lon = float(s.get("lon") or opts.get("lon") or 15.556)
    except (TypeError, ValueError):
        lat, lon = 48.681, 15.556
    res = {"ok": True, "lat": lat, "lon": lon, "stand": now_local().strftime("%Y-%m-%dT%H:%M:%S"), "fehler": {}}
    key = "%.3f,%.3f" % (lat, lon)
    w = cached("wetter" + key, 1200, lambda: wetter(lat, lon))
    res["wetter"] = w["data"]
    if not w["ok"]:
        res["fehler"]["wetter"] = w["err"]
    res["waldbrand"] = waldbrand(w["data"], s.get("waldbrandVO"))
    wa = cached("warn" + key, 300, lambda: warnungen(lat, lon))
    res["warnungen"] = wa["data"]
    if not wa["ok"]:
        res["fehler"]["warnungen"] = wa["err"]
    url = str(opts.get("kalender_url") or "").strip()
    if url:
        k = cached("ics" + url, 900, lambda: kalender(url))
        res["kalender"] = k["data"] or []
        if not k["ok"]:
            res["fehler"]["kalender"] = k["err"]
    if opts.get("bl_kunde"):
        b = cached("blaulicht", 20, lambda: blaulicht(opts), fail_ttl=30)
        res["alarme"] = b["data"] or []
        res["blaulicht"] = True
        if not b["ok"]:
            res["fehler"]["blaulicht"] = b["err"]
    # Infoscreen nur mit Zugangscode, sonst könnte jeder im Netzwerk die Einsätze sehen
    if opts.get("zugangscode"):
        wastl.abfragen(now_local(), lambda q: geocode(q, lat, lon))
        res["wastl"] = wastl.info()
    if opts.get("zugangscode") or not wastl.S["aktiv"]:
        extra = wastl.alarme(now_local())
        if extra:
            res["alarme"] = sorted(extra + (res.get("alarme") or []), key=lambda x: x["start"], reverse=True)
    return res
