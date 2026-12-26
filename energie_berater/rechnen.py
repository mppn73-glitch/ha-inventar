"""Rechenkern des Energie-Beraters. Ohne Home Assistant und ohne Netzwerk, damit er sich testen lässt.

Eine Viertelstunde ist ein dict: t (Unix-Sekunden, Beginn), bezug, einsp, pv, auto – alles kWh.
pv und auto dürfen None sein (nicht gemessen).
"""
import calendar
import csv
import datetime as dt
import io
from collections import defaultdict
from statistics import median
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Vienna")
Q = 900

# nutzbare kWh -> Gerätepreis inkl. USt. (Huawei LUNA2000-S1, lumix-pvshop.at, abgerufen 26.12.2026)
PREISE = {5.0: 2775, 6.9: 3549, 10.0: 4620, 11.9: 5394, 13.8: 6168, 15.0: 6464, 20.7: 8787}
WIRKUNGSGRAD = 0.90   # laden und wieder entladen
JAHRE = 15
ALTERUNG = 0.90       # mittlere Kapazität über die 15 Jahre
# Leistungspreis Netz NÖ ab 1.1.2028, brutto je kW und Monat, laut Entwurf
LP_BIS10, LP_UEBER10, LP_MIN = 3.13, 4.70, 2.0


def komma(x):
    return f"{x:.1f}".replace(".", ",")


def lokal(t):
    return dt.datetime.fromtimestamp(t, TZ)


# ------------------------------------------------------------ Netzbetreiber-CSV
def _zahl(s):
    s = s.strip().replace("\u00a0", "")
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    return float(s)


def csv_lesen(roh, art):
    """Viertelstunden-CSV von Netz NÖ -> {t: kWh}. Der Zeitstempel ist dort das ENDE der Viertelstunde."""
    try:
        text = roh.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = roh.decode("cp1252", "replace")
    zeilen = [z for z in csv.reader(io.StringIO(text), delimiter=";") if z]
    if len(zeilen) < 2:
        raise ValueError("Die Datei ist leer oder keine CSV-Datei mit Strichpunkten.")
    kopf = " ".join(zeilen[0]).lower()
    ist_einsp = any(w in kopf for w in ("einspeis", "erzeug", "lieferung"))
    ist_bezug = any(w in kopf for w in ("verbrauch", "bezug"))
    if art == "einsp" and ist_bezug and not ist_einsp:
        raise ValueError("Das ist eine Verbrauchs-Datei. Bitte den Knopf „Verbrauch“ nehmen.")
    if art == "bezug" and ist_einsp and not ist_bezug:
        raise ValueError("Das ist eine Einspeise-Datei. Bitte den Knopf „Einspeisung“ nehmen.")
    spalte, leistung = 1, False
    for i, k in enumerate(zeilen[0]):
        kl = k.lower()
        if i and ("kwh" in kl or "kw" in kl):
            spalte, leistung = i, "kwh" not in kl
            break
    werte, vorher = {}, None
    for z in zeilen:
        try:
            ende = dt.datetime.strptime(z[0].strip()[:16], "%d.%m.%Y %H:%M")
        except ValueError:
            continue
        try:
            v = _zahl(z[spalte])
        except (ValueError, IndexError):
            continue
        if v is None or v < 0:
            continue
        # Uhrumstellung im Herbst: dieselbe Uhrzeit kommt zweimal, die zweite ist Winterzeit
        t = int(ende.replace(tzinfo=TZ).timestamp()) - Q
        if t in werte or (vorher is not None and t <= vorher):
            t2 = int(ende.replace(tzinfo=TZ, fold=1).timestamp()) - Q
            if t2 not in werte:
                t = t2
        vorher = t
        werte[t] = v / 4 if leistung else v
    if len(werte) < 96:
        raise ValueError("Keine Viertelstundenwerte gefunden. Im Portal bitte „Viertelstundenwerte“ als CSV herunterladen.")
    ts = sorted(werte)
    abst = median(b - a for a, b in zip(ts, ts[1:]))
    if abst != Q:
        raise ValueError("Die Werte sind nicht im Viertelstunden-Abstand. Bitte im Portal Viertelstundenwerte wählen.")
    if max(werte.values()) > 25:
        raise ValueError("Die Werte sind unplausibel hoch (über 100 kW).")
    return werte


# ------------------------------------------------------------ Speicher
def schritte(reihe, kap, leistung):
    """Speicher Viertelstunde für Viertelstunde: Überschuss laden, Netzbezug decken.
    reihe: (t, monat, bezug, einsp, ...). Liefert je Viertelstunde (aus dem Speicher gedeckt, in den Speicher geladen)."""
    eta = WIRKUNGSGRAD ** 0.5
    max_q, soc, vor = leistung / 4, 0.0, None
    for x in reihe:
        t, bez, ein = x[0], x[2], x[3]
        if vor is not None and t - vor > 86400:
            soc = 0.0             # nach langen Lücken leer weiterrechnen
        vor = t
        lade = min(ein, max_q, (kap - soc) / eta)
        soc += lade * eta
        ab = min(bez, max_q, soc * eta)
        soc -= ab / eta
        yield ab, lade


def simuliere(reihe, kap, leistung):
    """Je Kalendermonat [gesparter Bezug, entgangene Einspeisung, Spitze vorher, Spitze nachher]."""
    monate = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
    for (_, m, bez, _), (ab, lade) in zip(reihe, schritte(reihe, kap, leistung)):
        x = monate[m]
        x[0] += ab
        x[1] += lade
        if bez > x[2]:
            x[2] = bez
        if bez - ab > x[3]:
            x[3] = bez - ab
    return monate


def beste_groesse(zeilen):
    best = max(zeilen, key=lambda z: z["gewinn15"])
    if best["gewinn15"] > 0:       # fast gleich gut: die kleinere Größe, da steckt weniger Geld drin
        grenze = best["gewinn15"] - max(150, 0.1 * best["gewinn15"])
        best = next(z for z in zeilen if z["gewinn15"] > 0 and z["gewinn15"] >= grenze)
    return best


def leistungskosten(kw):
    kw = max(kw, LP_MIN)
    return min(kw, 10) * LP_BIS10 + max(kw - 10, 0) * LP_UEBER10


def preis(kap, je_kwh=0):
    return kap * je_kwh if je_kwh else PREISE[kap]


def speicher(daten, opt, wr_kw):
    """Vergleicht alle Speichergrößen. Hochgerechnet wird nur, wenn alle zwölf Monate belegt sind."""
    if not daten:
        return {"status": "leer", "monate": [], "tage": 0}
    ende = daten[-1]["t"]
    reihe, je_tag = [], defaultdict(int)
    for d in daten:
        if d["t"] <= ende - 365 * 86400:
            continue
        l = lokal(d["t"])
        reihe.append((d["t"], l.month, d["bezug"], d["einsp"]))
        je_tag[(l.month, l.date())] += 1
    tage = defaultdict(float)
    for (m, _), n in je_tag.items():
        tage[m] += n / 96
    belegt = sorted(m for m, n in tage.items() if n >= 20)
    jahr = len(belegt) == 12
    sp, es = opt["strompreis_cent"] / 100, opt["einspeisung_cent"] / 100
    faktor = {m: calendar.monthrange(2027, m)[1] / tage[m] for m in tage} if jahr else {m: 1.0 for m in tage}
    bez0 = sum(b * faktor[m] for _, m, b, _ in reihe)
    ein0 = sum(e * faktor[m] for _, m, _, e in reihe)
    zeilen = []
    for kap in PREISE:
        p = min(kap * 0.5, 10.0, wr_kw)
        mon = simuliere(reihe, kap, p)
        spar = sum(x[0] * faktor[m] for m, x in mon.items())
        entg = sum(x[1] * faktor[m] for m, x in mon.items())
        euro = spar * sp - entg * es
        spitze = sum(leistungskosten(x[2] * 4) - leistungskosten(x[3] * 4) for x in mon.values())
        kosten = max(0, preis(kap, opt["speicher_preis_pro_kwh"]) + opt["montage_euro"] - opt["foerderung_euro"])
        z = {"kwh": kap, "kw": round(p, 1), "kosten": round(kosten), "gespart_kwh": round(spar), "euro": round(euro, 2),
             "spitze_euro": round(spitze), "zyklen": round(spar / WIRKUNGSGRAD ** 0.5 / kap),
             "rest_bezug": round(bez0 - spar)}
        if jahr:
            netto = euro * JAHRE * ALTERUNG - kosten
            z["gewinn15"] = round(netto)
            z["jahre"] = round(kosten / euro, 1) if euro > 0 else None
        zeilen.append(z)
    aus = {"status": "jahr" if jahr else "teil", "monate": belegt, "tage": round(sum(tage.values())),
           "bezug": round(bez0), "einsp": round(ein0), "groessen": zeilen}
    if jahr:
        best = beste_groesse(zeilen)
        aus["best"] = best["kwh"]
        aus["lohnt"] = best["gewinn15"] > 0
        # Fertig montiert darf die beste Größe höchstens so viel kosten, damit sie nach 15 Jahren auf null ist
        aus["grenzpreis"] = round(best["euro"] * JAHRE * ALTERUNG)
    return aus


def dach_pruefen(liste):
    """Eingaben zu den Dachflächen prüfen. richtung wie am Kompass: 0 Nord, 90 Ost, 180 Süd, 270 West."""
    if not isinstance(liste, list) or len(liste) > 6:
        raise ValueError("Höchstens 6 Dachflächen.")
    aus = []
    for i, x in enumerate(liste, 1):
        try:
            k, r, n = (float(str(x[f]).replace(",", ".")) for f in ("kwp", "richtung", "neigung"))
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"Fläche {i}: Bitte alle drei Felder mit Zahlen ausfüllen.")
        if not 0.1 <= k <= 100:
            raise ValueError(f"Fläche {i}: Die Leistung muss zwischen 0,1 und 100 kWp liegen.")
        if not 0 <= r <= 360:
            raise ValueError(f"Fläche {i}: Die Himmelsrichtung geht von 0 bis 360 Grad.")
        if not 0 <= n <= 90:
            raise ValueError(f"Fläche {i}: Die Neigung geht von 0 (flach) bis 90 Grad (Wand).")
        aus.append({"kwp": round(k, 2), "richtung": round(r % 360, 1), "neigung": round(n, 1)})
    return aus


def pv_faktor(daten, strahlung, pv_kw):
    """kWh je Wh/m². Startwert aus der Anlagengröße; je mehr Sonne gemessen ist, desto mehr zählt die eigene Anlage."""
    k0, gewicht = pv_kw * 0.8 / 1000, 50000
    std = defaultdict(list)
    for d in daten:
        if d["pv"] is not None:
            std[d["t"] // 3600 * 3600].append(d["pv"])
    p = r = 0.0
    for t, x in std.items():
        if len(x) == 4 and strahlung.get(t, 0) > 20:
            p += sum(x)
            r += strahlung[t]
    return min(1.3 * k0, max(0.6 * k0, (p + k0 * gewicht) / (r + gewicht)))


def schaetzjahr(daten, strahlung, pv_kw, max_kw, f_last=1.0, f_pv=1.0):
    """Ein volles Jahr: echte Tage bleiben echt, fehlende werden aus dem Wetter dieses Tages und dem Verbrauch
    der gemessenen Tage zusammengesetzt. Liefert (Reihe, Zahl der echten Tage) oder None."""
    tage = defaultdict(list)
    for d in daten:
        tage[lokal(d["t"]).date()].append(d)
    muster = {}
    for tag, x in tage.items():
        v = [None] * 96
        for d in x:
            l = lokal(d["t"])
            v[l.hour * 4 + l.minute // 15] = verbrauch(d)
        da = [y for y in v if y is not None]
        if len(da) >= 90:
            m = sum(da) / len(da)
            muster[tag] = [m if y is None else y for y in v]
    if len(muster) < 3:
        return None
    alle = sorted(muster)[-60:]
    werktag = [t for t in alle if t.weekday() < 5] or alle
    frei = [t for t in alle if t.weekday() >= 5] or alle
    k = pv_faktor(daten, strahlung, pv_kw) * f_pv
    letzter = max(tage)
    reihe, echt = [], 0
    for n in range(364, -1, -1):
        tag = letzter - dt.timedelta(days=n)
        if len(tage.get(tag, ())) >= 90:
            reihe += tage[tag]
            echt += 1
            continue
        a = int(dt.datetime(tag.year, tag.month, tag.day, tzinfo=TZ).timestamp())
        m = tag + dt.timedelta(days=1)
        b = int(dt.datetime(m.year, m.month, m.day, tzinfo=TZ).timestamp())
        if sum(t in strahlung for t in range(a, b, 3600)) < 23:
            continue
        wahl = frei if tag.weekday() >= 5 else werktag
        last = muster[wahl[tag.toordinal() % len(wahl)]]
        for t in range(a, b, Q):
            l = lokal(t)
            pv = min(strahlung.get(t // 3600 * 3600, 0) * k, max_kw) / 4
            v = last[l.hour * 4 + l.minute // 15] * f_last
            reihe.append({"t": t, "bezug": max(0.0, v - pv), "einsp": max(0.0, pv - v), "pv": pv, "auto": None})
    return reihe, echt


def speicher_sofort(daten, strahlung, opt, wr_kw, pv_kw, max_kw):
    """Vorläufige Empfehlung, solange kein ganzes Jahr gemessen ist – mit Bandbreite, wenn Verbrauch oder Sonne 20 % abweichen."""
    erg = speicher(daten, opt, wr_kw)
    if erg["status"] == "jahr" or not strahlung:
        return erg
    mitte = schaetzjahr(daten, strahlung, pv_kw, max_kw)
    if not mitte:
        return erg
    s = speicher(mitte[0], opt, wr_kw)
    if s["status"] != "jahr":
        return erg
    s.update(status="schaetz", monate=erg["monate"], echt=mitte[1], tage=erg["tage"])
    proben = [s]
    for fl, fp in ((0.8, 1), (1.2, 1), (1, 0.8), (1, 1.2)):
        proben.append(speicher(schaetzjahr(daten, strahlung, pv_kw, max_kw, fl, fp)[0], opt, wr_kw))
    beste = [p["best"] for p in proben if p["lohnt"]]
    eu = [next(z["euro"] for z in p["groessen"] if z["kwh"] == s["best"]) for p in proben]
    s["band"] = {"lohnt": len(beste), "von": min(beste, default=None), "bis": max(beste, default=None),
                 "euro_von": round(min(eu)), "euro_bis": round(max(eu))}
    return s


# ------------------------------------------------------------ Strom mit dem anderen Haus teilen
NETZ_CENT = 9.04                      # Netz-Arbeitspreis NÖ 2027 brutto, laut Entwurf
RABATT = {"lokal": 0.49, "regional": 0.22}   # Abschlag für geteilten Strom 2027, laut Entwurf


def teil_gewinn(opt, bereich):
    """Euro je geteilter kWh für beide Häuser zusammen: gesparte Energie und Netzkosten minus entgangene Einspeisevergütung."""
    return (opt["energie_cent"] + RABATT[bereich] * NETZ_CENT - opt["einspeisung_cent"]) / 100


def _tage_je_monat(reihe):
    n = defaultdict(int)
    for x in reihe:
        n[x[1]] += 1
    return {m: k / 96 for m, k in n.items()}


def ganzes_jahr(daten, strahlung, opt, wr_kw, pv_kw, max_kw):
    """(Reihe übers Jahr, geschätzt?) oder None"""
    if speicher(daten, opt, wr_kw)["status"] == "jahr":
        return daten, False
    x = schaetzjahr(daten, strahlung, pv_kw, max_kw) if strahlung and daten else None
    return (x[0], True) if x else None


def teilen(hier, dort, strahlung, opt, wr_kw, pv_kw, max_kw, pv_dort):
    """Wie viel Überschuss könnte das andere Haus in derselben Viertelstunde brauchen – und umgekehrt?"""
    if not hier or not dort:
        return {"status": "leer"}
    a = ganzes_jahr(hier, strahlung, opt, wr_kw, pv_kw, max_kw)
    b = ganzes_jahr(dort, strahlung, opt, wr_kw, pv_dort, pv_dort)
    aus = None
    for x, y, art in ((a, b, "jahr"), ((hier, False), (dort, False), "teil")):
        if not x or not y:
            continue
        m = {d["t"]: d for d in y[0]}
        ende = min(x[0][-1]["t"], y[0][-1]["t"])
        r = []
        for d in x[0]:
            if ende - 365 * 86400 < d["t"] <= ende and d["t"] in m:
                n = m[d["t"]]
                r.append((d["t"], lokal(d["t"]).month, d["bezug"], d["einsp"], n["bezug"], n["einsp"]))
        tage = _tage_je_monat(r)
        if art == "jahr" and sum(n >= 20 for n in tage.values()) < 12:
            continue
        if sum(tage.values()) < 3:
            return {"status": "leer"}
        fak = {k: calendar.monthrange(2027, k)[1] / n if art == "jahr" else 1.0 for k, n in tage.items()}
        hin = sum(min(q[3], q[4]) * fak[q[1]] for q in r)
        her = sum(min(q[5], q[2]) * fak[q[1]] for q in r)
        aus = {"status": ("schaetz" if x[1] or y[1] else "jahr") if art == "jahr" else "teil", "tage": round(sum(tage.values())),
               "hin": round(hin), "her": round(her),
               "euro": {k: round((hin + her) * teil_gewinn(opt, k)) for k in RABATT}}
        break
    if not aus or aus["status"] == "teil":
        return aus or {"status": "leer"}
    # Speicher hier: was er einlagert oder deckt, kann nicht mehr geteilt werden
    sp, es, g = opt["strompreis_cent"] / 100, opt["einspeisung_cent"] / 100, teil_gewinn(opt, "regional")
    zeilen = []
    for kap in PREISE:
        euro = -(hin + her) * g
        for q, (ab, lade) in zip(r, schritte(r, kap, min(kap * 0.5, 10.0, wr_kw))):
            geteilt = min(q[3] - lade, q[4]) + min(q[5], q[2] - ab)
            euro += (ab * sp - lade * es + geteilt * g) * fak[q[1]]
        kosten = max(0, preis(kap, opt["speicher_preis_pro_kwh"]) + opt["montage_euro"] - opt["foerderung_euro"])
        zeilen.append({"kwh": kap, "euro": round(euro), "gewinn15": euro * JAHRE * ALTERUNG - kosten})
    best = beste_groesse(zeilen)
    aus["speicher"] = {"kwh": best["kwh"], "lohnt": best["gewinn15"] > 0, "euro": best["euro"]}
    return aus


# ------------------------------------------------------------ Verbrauch
def verbrauch(d):
    if d["pv"] is None:
        return None
    return max(0.0, d["pv"] + d["bezug"] - d["einsp"])


def tagesprofil(daten, tage=30):
    """Mittlerer Bezug und Überschuss je Stunde in kW, letzte Tage."""
    if not daten:
        return []
    ab = daten[-1]["t"] - tage * 86400
    s = [[0.0, 0.0, 0] for _ in range(24)]
    for d in daten:
        if d["t"] > ab:
            x = s[lokal(d["t"]).hour]
            x[0] += d["bezug"]; x[1] += d["einsp"]; x[2] += 1
    if any(x[2] < 4 for x in s):
        return []
    return [{"h": h, "bezug": round(x[0] / x[2] * 4, 2), "einsp": round(x[1] / x[2] * 4, 2)} for h, x in enumerate(s)]


def grundlast(daten, von, bis):
    """Was das Haus nachts (1–5 Uhr) immer zieht, ohne Auto. Median über die Nächte, Watt."""
    n = defaultdict(list)
    for d in daten:
        if not von < d["t"] <= bis:
            continue
        l = lokal(d["t"])
        if 1 <= l.hour < 5:
            v = verbrauch(d)
            if v is None:          # nachts ohne PV-Wert: Bezug ist der Verbrauch
                v = d["bezug"]
            n[l.date()].append(max(0.0, v - (d["auto"] or 0)) * 4000)
    werte = [sorted(x)[len(x) // 5] for x in n.values() if len(x) >= 8]
    return round(median(werte)) if len(werte) >= 3 else None


def spitze_monat(daten):
    if not daten:
        return None
    j = lokal(daten[-1]["t"])
    m = [d for d in daten if d["t"] > daten[-1]["t"] - 32 * 86400 and lokal(d["t"]).month == j.month]
    d = max(m, key=lambda x: x["bezug"])
    return {"kw": round(d["bezug"] * 4, 1), "t": d["t"], "auto_kw": round((d["auto"] or 0) * 4, 1)}


def analyse(daten, opt):
    """Kennzahlen und Tipps aus den letzten 30 Tagen."""
    if not daten:
        return {"tipps": [], "profil": [], "tage": 0}
    ende = daten[-1]["t"]
    d30 = [d for d in daten if d["t"] > ende - 30 * 86400]
    tage = len(d30) / 96
    aus = {"tage": round(tage, 1), "profil": tagesprofil(daten), "tipps": []}
    if tage < 3:
        return aus
    sp, es = opt["strompreis_cent"] / 100, opt["einspeisung_cent"] / 100
    tipps = aus["tipps"]

    gl = grundlast(daten, ende - 30 * 86400, ende)
    vor = grundlast(daten, ende - 60 * 86400, ende - 30 * 86400)
    aus["grundlast"] = gl
    if gl:
        if vor and gl > vor * 1.3 and gl - vor > 60:
            tipps.append({"art": "warn", "titel": f"Dauerverbrauch ist um {gl - vor} W gestiegen",
                          "text": f"Nachts laufen jetzt {gl} W, davor waren es {vor} W. Irgendetwas läuft neu durch. Such ein Gerät, das seit ein paar Wochen dauernd an ist.",
                          "monat": round((gl - vor) * 0.72 * sp)})
        elif gl >= 200:
            tipps.append({"art": "info", "titel": f"{gl} W laufen Tag und Nacht",
                          "text": f"Je 50 W weniger sparen rund {round(50 * 8.76 * sp)} € im Jahr. Gute Kandidaten: alte Kühl- und Gefriergeräte, Umwälzpumpe, Netzteile, Standby.",
                          "monat": None})

    # Verschiebbar: was am selben Tag erst eingespeist und außerhalb der Grundlast wieder gekauft wurde
    je = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
    basis = (gl or 0) / 4000
    for d in d30:
        x = je[lokal(d["t"]).date()]
        auto_netz = min(d["auto"] or 0, d["bezug"])
        x[0] += d["einsp"]
        x[1] += max(0.0, d["bezug"] - auto_netz - basis)
        x[2] += auto_netz
        x[3] += d["auto"] or 0
    auto_ges, auto_netz = sum(x[3] for x in je.values()), sum(x[2] for x in je.values())
    schieb_auto = sum(min(x[0], x[2]) for x in je.values())
    schieb = sum(min(max(0.0, x[0] - x[2]), x[1]) for x in je.values())
    mon = 30 / tage
    eu = schieb * mon * (sp - es)
    if eu >= 2:
        tipps.append({"art": "gut", "titel": "Geräte in die Sonnenzeit legen",
                      "text": f"{round(schieb * mon)} kWh im Monat hast du mittags eingespeist und am selben Tag wieder gekauft. So viel wäre höchstens zu holen, wenn Waschmaschine, Trockner und Geschirrspüler bei Überschuss laufen.",
                      "monat": round(eu)})
    if auto_ges > 5:
        aus["auto"] = {"kwh": round(auto_ges * mon), "netz_prozent": round(auto_netz / auto_ges * 100)}
        eu = schieb_auto * mon * (sp - es)
        if eu >= 2:
            tipps.append({"art": "gut", "titel": "Auto öfter bei Sonne laden",
                          "text": f"{aus['auto']['netz_prozent']} % vom Autostrom kamen aus dem Netz, obwohl an denselben Tagen Überschuss da war. Untertags anstecken und den Modus „Sonne“ lassen.",
                          "monat": round(eu)})
    s = spitze_monat(daten)
    aus["spitze"] = s
    if s and s["kw"] >= 6:
        l = lokal(s["t"])
        if s["auto_kw"] >= 1:
            grund = f"Das Auto hat da mit {komma(s['auto_kw'])} kW geladen."
        else:
            grund = "Da sind mehrere große Geräte gleichzeitig gelaufen."
        ziel = max(4.0, s["kw"] - 3)
        tipps.append({"art": "warn" if s["kw"] > 10 else "info",
                      "titel": f"Höchste Spitze in diesem Monat: {komma(s['kw'])} kW",
                      "text": f"Am {l:%d.%m.} um {l:%H:%M} Uhr. {grund} Ab 2028 kostet die stärkste Viertelstunde extra (laut Entwurf). Mit {komma(ziel)} kW wären das dann rund {round(leistungskosten(s['kw']) - leistungskosten(ziel))} € im Monat weniger.",
                      "monat": None})
    if sum(d["einsp"] for d in d30) / tage < 1:
        tipps.append({"art": "info", "titel": "Gerade kaum Überschuss",
                      "text": "In den letzten Wochen blieb fast kein Sonnenstrom übrig. Verschieben bringt jetzt wenig, es zählt nur weniger Verbrauch.",
                      "monat": None})
    tipps.sort(key=lambda x: -(x["monat"] or 0))
    return aus


# ------------------------------------------------------------ Prognose
def prognose(daten, strahlung, jetzt):
    """strahlung: {t der vollen Stunde (Beginn): W/m²}, Vergangenheit und Zukunft.
    Lernt aus der eigenen Anlage, wie viel kW je W/m² herauskommen, und sucht das beste 2-Stunden-Fenster."""
    pv, last = defaultdict(list), defaultdict(list)
    for d in daten:
        if d["t"] < jetzt - 14 * 86400:
            continue
        if d["pv"] is not None:
            pv[d["t"] // 3600 * 3600].append(d["pv"])
            last[lokal(d["t"]).hour].append((verbrauch(d) - (d["auto"] or 0)) * 4)
    paare = [(lokal(t).hour, sum(x), strahlung[t]) for t, x in pv.items() if len(x) == 4 and strahlung.get(t, 0) > 20]
    if len(paare) < 12:
        return None
    k = sum(p for _, p, _ in paare) / sum(r for _, _, r in paare)
    if k <= 0:
        return None
    form = {}
    for h in range(24):
        x = [(p, r) for hh, p, r in paare if hh == h]
        if len(x) >= 5:
            form[h] = min(2.0, max(0.3, sum(p for p, _ in x) / sum(r for _, r in x) / k))
    heute = lokal(jetzt).date()
    tage = []
    for n, name in ((0, "Heute"), (1, "Morgen")):
        std = []
        for t in sorted(strahlung):
            l = lokal(t)
            if l.date() != heute + dt.timedelta(days=n) or t + 3600 <= jetzt:
                continue
            e = strahlung[t] * k * form.get(l.hour, 1.0)
            v = last.get(l.hour)
            std.append((l.hour, e, e - (median(v) if v else 0.4)))
        if not std:
            continue
        erg = {"name": name, "pv_kwh": round(sum(e for _, e, _ in std), 1), "von": None}
        fenster = [((a[2] + b[2]) / 2, a[0]) for a, b in zip(std, std[1:]) if b[0] == a[0] + 1]
        if fenster:
            u, h = max(fenster)
            erg["kw"] = round(u, 1)
            if u >= 0.5:
                erg["von"], erg["bis"] = h, h + 2
        tage.append(erg)
    return tage or None
