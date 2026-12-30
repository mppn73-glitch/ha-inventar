"""Rechenkern des Energie-Beraters. Ohne Home Assistant und ohne Netzwerk, damit er sich testen lässt.

Eine Viertelstunde ist ein dict: t (Unix-Sekunden, Beginn), bezug, einsp, pv, auto – alles kWh.
pv und auto dürfen None sein (nicht gemessen).
"""
import calendar
import csv
import datetime as dt
import io
import math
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


MAX_KWH = 25.0     # je Viertelstunde, das wären 100 kW: mehr kann nur ein Messfehler sein


def tag_viertel(tag):
    a = int(dt.datetime.combine(tag, dt.time(), TZ).timestamp())
    return range(a, int(dt.datetime.combine(tag + dt.timedelta(1), dt.time(), TZ).timestamp()), Q)


def tag_verteilen(tag, kwh, art):
    """Manche Zähler melden (noch) nur die Tagessumme. Einspeisung nach dem Sonnenstand auf den Tag verteilen, Verbrauch gleichmäßig. Die Summe bleibt exakt."""
    ts = tag_viertel(tag)
    if art == "bezug":
        g = [1.0] * len(ts)
    else:
        dekl = math.radians(-23.44) * math.cos(math.radians(360 / 365 * (tag.timetuple().tm_yday + 10)))
        br = math.radians(48.7)
        g = []
        for t in ts:
            u = dt.datetime.fromtimestamp(t + Q / 2, dt.timezone.utc)
            w = math.radians(15 * (u.hour + u.minute / 60 + 15.5 / 15 - 12))
            g.append(max(0.0, math.sin(br) * math.sin(dekl) + math.cos(br) * math.cos(dekl) * math.cos(w)))
    s = sum(g)
    return {t: kwh * x / s for t, x in zip(ts, g)}


def csv_lesen(roh, art, raus=None, summen=None):
    """Viertelstunden-CSV von Netz NÖ -> {t: kWh}. Der Zeitstempel ist dort das ENDE der Viertelstunde.
    Messfehler zählen nicht mit und kommen als (t, kWh) in die Liste raus, Tage mit bloßer Tagessumme in die Liste summen."""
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
    # Tage mit einem einzigen Wert um Mitternacht sind Tagessummen
    tage = defaultdict(list)
    for t in ts:
        tage[lokal(t).date()].append(t)
    folge = sorted(tage)
    for i, tag in enumerate(folge):
        if len(tage[tag]) != 1 or tage[tag][0] != tag_viertel(tag)[-1]:
            continue
        v = werte.pop(tage[tag][0])
        if i == 0 and len(folge) > 1 and len(tage[folge[1]]) > 1:
            continue                         # nur der Rest vom Vortag am Dateianfang
        werte.update(tag_verteilen(tag, v, art))
        if summen is not None:
            summen.append(tag)
    ts = sorted(werte)
    fehler = [(t, werte[t]) for t in ts if werte[t] > MAX_KWH]
    if len(fehler) > len(werte) * 0.02:
        raise ValueError(f"{len(fehler)} von {len(werte)} Werten sind über 100 kW, der höchste {komma(round(max(werte.values()) * 4))} kW. Das ist kein einzelner Messfehler, darum wurde nichts geladen.")
    if raus is not None:
        raus.extend(fehler)
    return {t: v for t, v in werte.items() if v <= MAX_KWH}


def csv_eeg(roh, art):
    """Anteil der Energiegemeinschaft aus derselben Datei: {t: kWh}. Leer, wenn die Datei keine solche Spalte hat."""
    text = roh.decode("utf-8-sig", "replace")
    kopf = text.split("\n", 1)[0].split(";")
    for i, k in enumerate(kopf):
        if i > 1 and k.strip().lower().startswith("eigendeckung") and "erneuerb" not in k.lower():
            zeilen = [z.split(";") for z in text.splitlines()[1:]]
            ohne = "\n".join([f"Messzeitpunkt;{'Verbrauch' if art == 'bezug' else 'Einspeisung'} (kWh)"] +
                             [f"{z[0]};{z[i]}" for z in zeilen if len(z) > i])
            try:
                return csv_lesen(ohne.encode(), art)
            except ValueError:
                return {}
    return {}


# ------------------------------------------------------------ Preise
# Vorgaben: EVN-Listenpreise (Garant Sonne, SonnenStrom Monat Mega 2026), Netz NÖ laut SNE-T-V 2027 (Arbeit 7,52, Sommer 10–16 Uhr 6,02, Verlust 0,269,
# Pauschale 82,80 Euro mit Messung), Elektrizitätsabgabe 1,5, Förderbeiträge 2027 ausgesetzt. Alles mit 20 % USt. Cent je kWh, Grundpreise Euro im Jahr.
# Netz und Abgaben sind fix vorgegeben (Hauptzeit, Sonnenzeit), einzugeben ist nur der Energiepreis vom Lieferanten.
PREIS_VORGABE = {"haupt": 23.7, "neben": 17.6, "energie": 12.6, "energie_neben": 8.25, "netz_haupt": 11.1, "netz_neben": 9.35, "grund": 86.4, "grund_netz": 99.36,
                 "monate": [5.93, 6.31, 4.81, 4.76, 4.06, 4.63, 5.11, 5.99, 7.35, 9.20, 10.93, 12.33],
                 "eeg_ein": 10.0, "eeg_bezug": 21.8, "montage": 1500.0, "foerderung": 0.0, "speicher_kwh": 0.0,
                 "akku_kwh": 68.3, "akku_ziel": 80.0, "arbeit": 21.0}
PREIS_NAMEN = {"energie": "Energiepreis Hauptzeit", "energie_neben": "Energiepreis Nebenzeit", "netz_haupt": "Netz und Abgaben Hauptzeit", "netz_neben": "Netz und Abgaben Nebenzeit", "grund": "Grundpreis EVN", "grund_netz": "Grundpreis Netz NÖ",
               "eeg_ein": "Verkauf an die EEG", "eeg_bezug": "Kauf von der EEG", "montage": "Montage",
               "foerderung": "Förderung", "speicher_kwh": "Speicherpreis je kWh", "akku_kwh": "Akkugröße vom Auto", "akku_ziel": "Laden bis", "arbeit": "Laden in der Arbeit"}


MONATE = "Jänner Februar März April Mai Juni Juli August September Oktober November Dezember".split()


def preise_pruefen(d):
    def z(x, name, hoch):
        try:
            v = float(str(x).replace(",", "."))
        except ValueError:
            raise ValueError(f"{name}: Bitte eine Zahl eingeben.")
        if not 0 <= v <= hoch:
            raise ValueError(f"{name}: Bitte 0 bis {hoch} eingeben.")
        return round(v, 2)
    if not isinstance(d, dict) or not isinstance(d.get("monate"), list) or len(d["monate"]) != 12:
        raise ValueError("Preise: Eingabe unlesbar")
    if "energie_neben" not in d:            # bis 1.4.3 stand hier der ganze Preis – oder irrtümlich nur der Energiepreis
        h, n = z(d.get("haupt", ""), "Hauptzeit", 100), z(d.get("neben", ""), "Nebenzeit", 100)
        d = {**d, "netz_haupt": PREIS_VORGABE["netz_haupt"], "netz_neben": PREIS_VORGABE["netz_neben"],
             "energie": h if h < 16 else round(h - PREIS_VORGABE["netz_haupt"], 2), "energie_neben": n if n < 12.5 else round(n - PREIS_VORGABE["netz_neben"], 2)}
    d = {**{k: PREIS_VORGABE[k] for k in ("grund", "grund_netz", "akku_kwh", "akku_ziel", "arbeit")}, **d}
    aus = {k: z(d.get(k, ""), n, 100 if k not in ("grund", "grund_netz", "montage", "foerderung", "speicher_kwh") else 20000) for k, n in PREIS_NAMEN.items()}
    if aus["energie"] > 20 or aus["energie_neben"] > 20:
        raise ValueError("Energiepreis: Bitte nur den Preis vom Lieferanten eingeben. Netz und Abgaben rechnet die App selbst dazu.")
    aus["haupt"], aus["neben"] = round(aus["energie"] + aus["netz_haupt"], 2), round(aus["energie_neben"] + aus["netz_neben"], 2)
    aus["monate"] = [PREIS_VORGABE["monate"][i] if x is None or str(x).strip() == "" else z(x, f"Einspeisung {MONATE[i]}", 100)
                     for i, x in enumerate(d["monate"])]    # leer = Richtwert
    return aus


def nebenzeit(l):
    """Sonnenzeit im Tarif Optima Garant Sonne: April bis September, 10 bis 16 Uhr."""
    return 4 <= l.month <= 9 and 10 <= l.hour < 16


def tarif(preise, jetzt):
    """Was kostet Strom aus dem Netz gerade, und wann ändert sich das?"""
    l = lokal(jetzt)
    h, n = preise["haupt"], preise["neben"]
    billig = nebenzeit(l)
    aus = {"cent": n if billig else h, "name": "Nebenzeit" if billig else "Hauptzeit", "sommer": 4 <= l.month <= 9,
           "stunde": round(l.hour + l.minute / 60, 2), "haupt": h, "neben": n}
    morgen = l.date() + dt.timedelta(days=1)
    if billig:
        aus["text"] = f"Nebenzeit bis 16 Uhr. Danach gilt die Hauptzeit mit {komma(h)} Cent."
    elif aus["sommer"] and l.hour < 10:
        aus["text"] = f"Hauptzeit bis 10 Uhr. Von 10 bis 16 Uhr kostet es {komma(n)} Cent."
    elif 4 <= morgen.month <= 9:
        aus["text"] = f"Hauptzeit bis morgen 10 Uhr. Von 10 bis 16 Uhr kostet es dann {komma(n)} Cent."
    else:
        aus["text"] = f"Hauptzeit rund um die Uhr, auch in der Nacht. Die Nebenzeit mit {komma(n)} Cent gibt es wieder ab 1. April, täglich von 10 bis 16 Uhr."
    return aus


def anteile(daten):
    """Wie viel vom Strom über die Energiegemeinschaft läuft: je Monat und im Schnitt, für Kauf und Verkauf."""
    s = {k: defaultdict(lambda: [0.0, 0.0]) for k in ("bezug", "einsp")}
    for d in daten:
        for k, e in (("bezug", "eeg_b"), ("einsp", "eeg_e")):
            if d.get(e) is not None:
                for m in (lokal(d["t"]).month, 0):
                    s[k][m][0] += d[e]
                    s[k][m][1] += d[k]
    return {k: {m: min(1.0, a / b) for m, (a, b) in x.items() if b > 0} for k, x in s.items()}


# Frühere Preise der Gemeinschaft für gelieferten Strom: (bis einschließlich Monat, Cent). Danach gilt der eingestellte Preis.
EEG_FRUEHER = [("2026-09", 13.0)]


def eeg_preis(jahr, monat, preise, frueher=None):
    m = f"{jahr:04d}-{monat:02d}"
    return next((c for bis, c in sorted(EEG_FRUEHER if frueher is None else frueher) if m <= bis), preise["eeg_ein"])


def eeg_wechsel(frueher, alt, neu, heute):
    """Neuer Preis gilt ab diesem Monat, die Monate davor behalten den alten."""
    vormonat = str(heute.replace(day=1) - dt.timedelta(1))[:7]
    if alt == neu or any(bis >= vormonat for bis, _ in frueher):
        return frueher
    return sorted([*frueher, (vormonat, alt)])


def gemeinschaft(daten, preise, frueher=None):
    """Gemessene kWh von und an die Energiegemeinschaft, je Monat, letzte zwölf Monate mit Daten. None ohne Netz NÖ-Spalte.
    Die ganze Einspeisung zählt, auch Viertelstunden ohne Angabe zum Anteil. Ohne jede Angabe zur Lieferung ist hin None, nicht 0."""
    mon = {}
    for d in daten:
        if "eeg_e" not in d:                 # nur eigene Messung, keine Werte von Netz NÖ
            continue
        l, ge, gb = lokal(d["t"]), d["eeg_e"], d["eeg_b"]
        x = mon.setdefault((l.year, l.month), {"hin": 0.0, "einsp": 0.0, "her": 0.0, "n": 0, "ne": 0, "nb": 0})
        x["einsp"] += d["einsp"]
        x["n"] += 1
        if ge is not None:
            x["hin"] += min(ge, d["einsp"])
            x["ne"] += 1
        if gb is not None:
            x["her"] += gb
            x["nb"] += 1
    mon = {k: x for k, x in mon.items() if x["ne"] or x["nb"]}
    if not any(x["hin"] or x["her"] for x in mon.values()):
        return None
    liste = []
    for (j, m), x in sorted(mon.items())[-12:]:
        hin = round(x["hin"], 1) if x["ne"] else None
        tage, cent = calendar.monthrange(j, m)[1], eeg_preis(j, m, preise, frueher)
        liste.append({"jahr": j, "monat": m, "hin": hin, "evn": round(x["einsp"] - x["hin"], 1), "her": round(x["her"], 1),
                      "euro": None if hin is None else round(x["hin"] * cent / 100, 2), "cent": cent,
                      "tage": min(tage, round(x["n"] / 96)), "von": tage, "voll": x["n"] >= 96 * tage - 8})
    s = {k: round(sum(x[k] or 0 for x in liste), 1) for k in ("hin", "evn", "her", "euro")}
    kennt = [x for x in liste if x["hin"] is not None]
    alles = sum(x["hin"] + x["evn"] for x in kennt)
    if not kennt:
        s["hin"] = s["euro"] = None
    return {"monate": liste, **s, "prozent": None if not kennt else round(s["hin"] / alles * 100) if alles else 0}


def gemeinschaft_heute(daten, ant, jetzt):
    """Netz NÖ meldet erst Tage später. Bis dahin schätzen: üblicher Anteil in diesem Monat zu dieser Stunde mal eigene Messung."""
    if not ant["einsp"].get(0):
        return None
    l = lokal(jetzt)
    s = defaultdict(lambda: [0.0, 0.0])
    for d in daten:
        if d.get("eeg_e") is not None:
            x = lokal(d["t"])
            if x.month == l.month:
                s[x.hour][0] += d["eeg_e"]
                s[x.hour][1] += d["einsp"]
    monat = ant["einsp"].get(l.month, ant["einsp"][0])
    def teil(h):
        return min(1.0, s[h][0] / s[h][1]) if s[h][1] >= 1 else monat
    heute = [(lokal(d["t"]).hour, d["einsp"]) for d in daten if d["t"] > jetzt - 90000 and lokal(d["t"]).date() == l.date()]
    return {"tag": str(l.date()), "stunden": [round(teil(h), 3) for h in range(24)], "einsp": round(sum(e for _, e in heute), 1),
            "kwh": round(sum(e * teil(h) for h, e in heute), 1)}


def bepreist(daten, preise, ant):
    """[(t, Monat, bezug, einsp, Cent je gekaufter kWh, Cent je verkaufter kWh)]"""
    aus = []
    for d in daten:
        l = lokal(d["t"])
        m, b, e = l.month, d["bezug"], d["einsp"]
        def anteil(k, eeg, menge):
            if d.get(eeg) is not None and menge > 0:
                return min(1.0, d[eeg] / menge)
            return ant[k].get(m, ant[k].get(0, 0.0))
        ab, ae = anteil("bezug", "eeg_b", b), anteil("einsp", "eeg_e", e)
        kauf = preise["neben"] if nebenzeit(l) else preise["haupt"]
        aus.append((d["t"], m, b, e, (1 - ab) * kauf + ab * preise["eeg_bezug"],
                    (1 - ae) * preise["monate"][m - 1] + ae * preise["eeg_ein"]))
    return aus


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
    """Je Kalendermonat [gesparter Bezug, entgangene Einspeisung, Spitze vorher, Spitze nachher, Euro]."""
    monate = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0.0])
    for (_, m, bez, _, pb, pe), (ab, lade) in zip(reihe, schritte(reihe, kap, leistung)):
        x = monate[m]
        x[0] += ab
        x[1] += lade
        x[4] += (ab * pb - lade * pe) / 100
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


def _tage_je_monat(reihe):
    n = defaultdict(int)
    for x in reihe:
        n[x[1]] += 1
    return {m: k / 96 for m, k in n.items()}


def speicher(daten, preise, wr_kw, ant=None):
    """Vergleicht alle Speichergrößen. Hochgerechnet wird nur, wenn alle zwölf Monate belegt sind."""
    if not daten:
        return {"status": "leer", "monate": [], "tage": 0}
    ende = daten[-1]["t"]
    reihe = bepreist([d for d in daten if d["t"] > ende - 365 * 86400], preise, ant or anteile(daten))
    tage = _tage_je_monat(reihe)
    belegt = sorted(m for m, n in tage.items() if n >= 20)
    jahr = len(belegt) == 12
    faktor = {m: calendar.monthrange(2027, m)[1] / tage[m] for m in tage} if jahr else {m: 1.0 for m in tage}
    bez0 = sum(b * faktor[m] for _, m, b, *_ in reihe)
    ein0 = sum(e * faktor[m] for _, m, _, e, *_ in reihe)
    zeilen = []
    for kap in PREISE:
        p = min(kap * 0.5, 10.0, wr_kw)
        mon = simuliere(reihe, kap, p)
        spar = sum(x[0] * faktor[m] for m, x in mon.items())
        euro = sum(x[4] * faktor[m] for m, x in mon.items())
        spitze = sum(leistungskosten(x[2] * 4) - leistungskosten(x[3] * 4) for x in mon.values())
        kosten = max(0, preis(kap, preise["speicher_kwh"]) + preise["montage"] - preise["foerderung"])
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
        geld = {m: [0.0, 0.0] for m in range(1, 13)}
        for _, m, b, e, pb, pe in reihe:
            geld[m][0] += b * pb / 100 * faktor[m]
            geld[m][1] += e * pe / 100 * faktor[m]
        aus["geld"] = [[round(k), round(v)] for k, v in geld.values()]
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


def speicher_sofort(daten, strahlung, preise, wr_kw, pv_kw, max_kw):
    """Vorläufige Empfehlung, solange kein ganzes Jahr gemessen ist – mit Bandbreite, wenn Verbrauch oder Sonne 20 % abweichen."""
    ant = anteile(daten)
    erg = speicher(daten, preise, wr_kw, ant)
    if erg["status"] == "jahr" or not strahlung:
        return erg
    mitte = schaetzjahr(daten, strahlung, pv_kw, max_kw)
    if not mitte:
        return erg
    s = speicher(mitte[0], preise, wr_kw, ant)
    if s["status"] != "jahr":
        return erg
    s.update(status="schaetz", monate=erg["monate"], echt=mitte[1], tage=erg["tage"])
    proben = [s]
    for fl, fp in ((0.8, 1), (1.2, 1), (1, 0.8), (1, 1.2)):
        proben.append(speicher(schaetzjahr(daten, strahlung, pv_kw, max_kw, fl, fp)[0], preise, wr_kw, ant))
    beste = [p["best"] for p in proben if p["lohnt"]]
    eu = [next(z["euro"] for z in p["groessen"] if z["kwh"] == s["best"]) for p in proben]
    s["band"] = {"lohnt": len(beste), "von": min(beste, default=None), "bis": max(beste, default=None),
                 "euro_von": round(min(eu)), "euro_bis": round(max(eu))}
    return s


# ------------------------------------------------------------ Strom mit dem anderen Haus teilen
NETZ_CENT = 9.04                      # Netz-Arbeitspreis NÖ 2027 brutto, laut Entwurf
RABATT = {"lokal": 0.49, "regional": 0.22}   # Abschlag für geteilten Strom 2027, laut Entwurf


def teil_gewinn(preise, bereich, verkauf):
    """Euro je geteilter kWh für beide Häuser zusammen: gesparte Energie und Netzkosten minus entgangene Einspeisevergütung."""
    return (preise["energie"] + RABATT[bereich] * NETZ_CENT - verkauf) / 100


def ganzes_jahr(daten, strahlung, preise, wr_kw, pv_kw, max_kw):
    """(Reihe übers Jahr, geschätzt?) oder None"""
    if speicher(daten, preise, wr_kw)["status"] == "jahr":
        return daten, False
    x = schaetzjahr(daten, strahlung, pv_kw, max_kw) if strahlung and daten else None
    return (x[0], True) if x else None


def teilen(hier, dort, strahlung, preise, wr_kw, pv_kw, max_kw, pv_dort):
    """Wie viel Überschuss könnte das andere Haus in derselben Viertelstunde brauchen – und umgekehrt?"""
    if not hier or not dort:
        return {"status": "leer"}
    a = ganzes_jahr(hier, strahlung, preise, wr_kw, pv_kw, max_kw)
    b = ganzes_jahr(dort, strahlung, preise, wr_kw, pv_dort, pv_dort)
    aus = None
    for x, y, art in ((a, b, "jahr"), ((hier, False), (dort, False), "teil")):
        if not x or not y:
            continue
        m = {d["t"]: d for d in y[0]}
        ende = min(x[0][-1]["t"], y[0][-1]["t"])
        gemeinsam = [d for d in x[0] if ende - 365 * 86400 < d["t"] <= ende and d["t"] in m]
        # Verkaufspreis im anderen Haus: dieselben Monatspreise
        r = [q + (m[q[0]]["bezug"], m[q[0]]["einsp"], preise["monate"][q[1] - 1]) for q in bepreist(gemeinsam, preise, anteile(hier))]
        tage = _tage_je_monat(r)
        if art == "jahr" and sum(n >= 20 for n in tage.values()) < 12:
            continue
        if sum(tage.values()) < 3:
            return {"status": "leer"}
        fak = {k: calendar.monthrange(2027, k)[1] / n if art == "jahr" else 1.0 for k, n in tage.items()}
        hin = sum(min(q[3], q[6]) * fak[q[1]] for q in r)
        her = sum(min(q[7], q[2]) * fak[q[1]] for q in r)
        aus = {"status": ("schaetz" if x[1] or y[1] else "jahr") if art == "jahr" else "teil", "tage": round(sum(tage.values())),
               "hin": round(hin), "her": round(her),
               "euro": {k: round(sum((min(q[3], q[6]) * teil_gewinn(preise, k, q[5]) + min(q[7], q[2]) * teil_gewinn(preise, k, q[8])) * fak[q[1]]
                                     for q in r)) for k in RABATT}}
        break
    if not aus or aus["status"] == "teil":
        return aus or {"status": "leer"}
    # Speicher hier: was er einlagert oder deckt, kann nicht mehr geteilt werden
    zeilen = []
    for kap in PREISE:
        euro = 0.0
        for q, (ab, lade) in zip(r, schritte(r, kap, min(kap * 0.5, 10.0, wr_kw))):
            weg = (min(q[3] - lade, q[6]) - min(q[3], q[6])) * teil_gewinn(preise, "regional", q[5]) \
                + (min(q[7], q[2] - ab) - min(q[7], q[2])) * teil_gewinn(preise, "regional", q[8])
            euro += ((ab * q[4] - lade * q[5]) / 100 + weg) * fak[q[1]]
        kosten = max(0, preis(kap, preise["speicher_kwh"]) + preise["montage"] - preise["foerderung"])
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


def analyse(daten, preise, ant):
    """Kennzahlen und Tipps aus den letzten 30 Tagen."""
    if not daten:
        return {"tipps": [], "profil": [], "tage": 0}
    ende = daten[-1]["t"]
    d30 = [d for d in daten if d["t"] > ende - 30 * 86400]
    tage = len(d30) / 96
    aus = {"tage": round(tage, 1), "profil": tagesprofil(daten), "tipps": []}
    if tage < 3:
        return aus
    pr = bepreist(d30, preise, ant)
    mb, me = sum(x[2] for x in pr), sum(x[3] for x in pr)
    sp = sum(x[2] * x[4] for x in pr) / mb / 100 if mb else preise["haupt"] / 100
    es = sum(x[3] * x[5] for x in pr) / me / 100 if me else 0.0
    aus["geld30"] = {"kosten": round(mb * sp / tage * 30), "erloes": round(me * es / tage * 30)}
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
        tipps.append({"art": "gut", "titel": "Geräte bei Sonne laufen lassen",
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


# ------------------------------------------------------------ Auto
LADE_MIN = 1.4          # darunter lädt die Wallbox nicht (6 A, einphasig)
LADE_ETA = 0.90         # Verlust beim Laden


SCHICHT = {"e": (6, 14), "s": (14, 22), "n": (22, 30)}      # Beginn und Ende in Stunden ab Mitternacht
LADBAR = ("s", "n")                           # in diesen Schichten kann das Auto in der Arbeit laden
WEG = {"e": range(5, 15), "s": range(13, 23), "n": range(21, 24)}  # in diesen Stunden steht das Auto nicht daheim
NUMMER = {1: "e", 2: "s", 3: "n"}
RHYTHMUS_VORGABE = {"an": False, "montag": "2027-01-04", "nr": 1, "nacht_sonntag": False}


def rhythmus_pruefen(d):
    try:
        mo = dt.date.fromisoformat(d["montag"])
        nr = int(d["nr"])
        if mo.weekday() or nr not in NUMMER:
            raise ValueError
        return {"an": bool(d["an"]), "montag": str(mo), "nr": nr, "nacht_sonntag": bool(d["nacht_sonntag"])}
    except (KeyError, TypeError, ValueError):
        raise ValueError("Schicht: Eingabe unlesbar")


def schicht_nummer(tag, rhy):
    """Rhythmus 3, 2, 1, 3, 2, 1 … je Kalenderwoche"""
    wochen = (tag - dt.date.fromisoformat(rhy["montag"])).days // 7
    return (rhy["nr"] - 1 - wochen) % 3 + 1


def schicht_am(tag, rhy, ausnahmen):
    """'' frei, 'e' 6–14, 's' 14–22, 'n' 22–6. Eine Ausnahme für den Tag geht vor."""
    x = ausnahmen.get(str(tag))
    if x:
        return "" if x == "f" else x
    if not rhy["an"]:
        return ""
    if rhy["nacht_sonntag"]:           # Nachtwoche läuft Sonntag bis Donnerstag
        if tag.weekday() == 6:
            return "n" if schicht_nummer(tag + dt.timedelta(days=1), rhy) == 3 else ""
        if tag.weekday() == 4 and schicht_nummer(tag, rhy) == 3:
            return ""
    return NUMMER[schicht_nummer(tag, rhy)] if tag.weekday() < 5 else ""


def schichten(von, tage, rhy, ausnahmen):
    d = (von + dt.timedelta(days=i) for i in range(tage))
    return {str(t): a for t in d if (a := schicht_am(t, rhy, ausnahmen))}


def schicht_ics(heute, rhy, ausnahmen):
    """Kalender von vor zwei Wochen bis gut ein Jahr voraus."""
    z = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Energie-Berater//Schicht//DE", "CALSCALE:GREGORIAN", "X-WR-CALNAME:Schicht"]
    utc = lambda t, h: (dt.datetime(t.year, t.month, t.day, tzinfo=TZ).replace(hour=h % 24) if h < 24 else
                        dt.datetime.combine(t + dt.timedelta(days=1), dt.time(h - 24), TZ)).astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for tag, art in schichten(heute - dt.timedelta(days=14), 400, rhy, ausnahmen).items():
        von, bis = SCHICHT[art]
        t = dt.date.fromisoformat(tag)
        nr = {v: k for k, v in NUMMER.items()}[art]
        z += ["BEGIN:VEVENT", f"UID:schicht-{tag}@energie-berater", f"DTSTAMP:{utc(t, 0)}", f"DTSTART:{utc(t, von)}", f"DTEND:{utc(t, bis)}",
              f"SUMMARY:Schicht {nr} ({von}–{bis % 24} Uhr)", "TRANSP:TRANSPARENT", "END:VEVENT"]
    return "\r\n".join(z + ["END:VCALENDAR", ""])


def _tagname(tag, heute):
    n = (tag - heute).days
    return {-1: "gestern", 0: "heute", 1: "morgen"}.get(n) or "am " + "Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag".split()[tag.weekday()]


def naechste_schicht(plan, jetzt):
    l = lokal(jetzt)
    for n in range(-1, 7):
        tag = l.date() + dt.timedelta(days=n)
        art = plan.get(str(tag))
        if art in LADBAR:
            von, bis = SCHICHT[art]
            std = n * -24 + l.hour + l.minute / 60       # Stunden seit Mitternacht dieses Tages
            if std < bis - 1:
                return {"art": art, "tage": n, "laeuft": std >= von, "wann": f"{_tagname(tag, l.date())} {von} bis {bis % 24} Uhr"}
    return None


def auto_plan(stand, preise, prog, plan=None, ant=None, jetzt=0):
    """Was fehlt bis zum Ziel, und wo lädt das Auto am billigsten: Sonne daheim, Netz daheim oder Arbeit?"""
    if stand is None or not 0 <= stand <= 100 or preise["akku_kwh"] <= 0:
        return None
    plan, l = plan or {}, lokal(jetzt)
    fehlt = max(0.0, preise["akku_ziel"] - stand) / 100 * preise["akku_kwh"] / LADE_ETA
    m = l.month
    eeg = ((ant or {}).get("einsp") or {})
    e = eeg.get(m, eeg.get(0, 0.0))
    sonne = (1 - e) * preise["monate"][m - 1] + e * preise["eeg_ein"]
    orte = [{"ort": "Sonne daheim", "cent": round(sonne, 1)}, {"ort": "Netz daheim 16–10 Uhr" if 4 <= m <= 9 else "Netz daheim", "cent": preise["haupt"]}]
    if 4 <= m <= 9:
        orte.append({"ort": "Netz daheim 10–16 Uhr", "cent": preise["neben"]})
    if preise["arbeit"]:
        orte.append({"ort": "Arbeit", "cent": preise["arbeit"]})
    orte.sort(key=lambda x: x["cent"])
    aus = {"stand": round(stand), "ziel": round(preise["akku_ziel"]), "fehlt": round(fehlt, 1),
           "orte": orte, "sonne": [], "rat": "", "schicht": naechste_schicht(plan, jetzt)}
    sch = aus["schicht"] if preise["arbeit"] else None
    rest = fehlt
    for n, p in enumerate(prog or []):
        # "Heute" fehlt spät am Abend in der Prognose, darum nach dem Namen gehen
        tag = l.date() + dt.timedelta(days={"Heute": 0, "Morgen": 1}.get(p["name"], n))
        weg = WEG.get(plan.get(str(tag)), ())
        frueh = range(0, 7) if plan.get(str(tag - dt.timedelta(days=1))) == "n" else ()
        k = min(rest, sum(u for h, u in p.get("laden", []) if h not in weg and h not in frueh))
        if k >= 1:
            aus["sonne"].append({"name": p["name"].lower(), "kwh": round(k), "prozent": round(k * LADE_ETA / preise["akku_kwh"] * 100)})
            rest -= k
    aus["rest"] = round(rest, 1)
    if fehlt < 0.5:
        aus["rat"] = "Voll genug, du musst nicht laden."
        return aus
    teile = []
    if aus["sonne"]:
        teile.append("Mit Sonne daheim laden: " + ", ".join(f"{x['name']} etwa {x['kwh']} kWh" for x in aus["sonne"]) + ".")
    if rest >= 1:
        def euro(c):
            return f"{rest * c / 100:.2f} €".replace(".", ",")
        menge = ("Den Rest von " if aus["sonne"] else "Die ") + f"{round(rest)} kWh "
        daheim = min(preise["haupt"], preise["neben"]) if 4 <= m <= 9 else preise["haupt"]
        ortszeit = " zwischen 10 und 16 Uhr" if 4 <= m <= 9 and preise["neben"] < preise["haupt"] else ""
        if sch and sch["tage"] <= 2 and preise["arbeit"] < daheim:
            teile.append(f"{menge}{'jetzt' if sch['laeuft'] else ''} in der Arbeit laden ({sch['wann']}): {euro(preise['arbeit'])} statt {euro(daheim)} daheim.".replace("  ", " "))
        else:
            teile.append(f"{menge}daheim{ortszeit} aus dem Netz: {euro(daheim)}." +
                         (f" In der Arbeit wären es {euro(preise['arbeit'])}." if preise["arbeit"] and preise["arbeit"] < daheim else ""))
    else:
        teile.append("Das reicht, Netz und Arbeit brauchst du nicht.")
    aus["rat"] = " ".join(teile)
    return aus


def anstecken(steckt, netz, auto_kw, preise, prog, ant, jetzt):
    """Für ein Auto ohne Akkustand: Lohnt es sich jetzt anzustecken, und wenn nicht, wann?"""
    m = lokal(jetzt).month
    eeg = (ant or {}).get("einsp") or {}
    e = eeg.get(m, eeg.get(0, 0.0))
    aus = {"steckt": steckt, "sonne": round((1 - e) * preise["monate"][m - 1] + e * preise["eeg_ein"], 1), "netz": preise["neben"] if nebenzeit(lokal(jetzt)) else preise["haupt"], "tage": []}
    for p in prog or []:
        l = p.get("laden", [])
        if sum(u for _, u in l) >= 2:
            aus["tage"].append({"name": p["name"], "von": l[0][0], "bis": l[-1][0] + 1, "kwh": round(sum(u for _, u in l))})
    t = aus["tage"][0] if aus["tage"] else None
    wann = f"{t['name']} von {t['von']} bis {t['bis']} Uhr sind etwa {t['kwh']} kWh Sonne übrig." if t else \
        ("Heute und morgen bleibt voraussichtlich wenig Sonne übrig." if prog else "")
    viel = netz is not None and netz >= LADE_MIN
    if auto_kw is not None and auto_kw > 0.1:
        sonne = netz is not None and netz > -0.3
        aus.update(art="laedt", titel=f"Lädt mit {komma(auto_kw)} kW", text="Mit eigenem Sonnenstrom." if sonne else "Dabei kommt auch Strom aus dem Netz.")
    elif steckt is False:
        aus.update(art="jetzt" if viel else "bitte", titel="Jetzt anstecken" if viel else "Bitte anstecken",
                   text=(f"{komma(netz)} kW Sonnenstrom sind gerade übrig." if viel else
                         "Am besten immer, wenn das Auto daheim steht. Es lädt von selbst, sobald Sonne übrig ist. " + wann).strip())
    elif steckt:
        aus.update(art="gut", titel="Angesteckt, passt", text=("Sonne ist übrig. Wenn es nicht voll ist, lädt es gleich." if viel else "Es lädt von selbst, sobald genug Sonne übrig ist. " + wann).strip())
    else:
        aus.update(art="offen", titel="Wallbox meldet sich nicht", text=wann)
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
        erg = {"name": name, "pv_kwh": round(sum(e for _, e, _ in std), 1), "von": None,
               "uebrig_kwh": round(sum(max(0.0, u) for _, _, u in std), 1), "laden": [(h, round(u, 2)) for h, _, u in std if u >= LADE_MIN]}
        fenster = [((a[2] + b[2]) / 2, a[0]) for a, b in zip(std, std[1:]) if b[0] == a[0] + 1]
        if fenster:
            u, h = max(fenster)
            erg["kw"] = round(u, 1)
            if u >= 0.5:
                erg["von"], erg["bis"] = h, h + 2
        tage.append(erg)
    return tage or None
