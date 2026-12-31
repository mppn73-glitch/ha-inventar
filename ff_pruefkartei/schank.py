"""Ausschank der Feuerwehr: lückenloses Buchungsprotokoll.

Jeder Tipp ist ein eigener Eintrag mit eindeutiger Kennung. Einträge werden nur angehängt, nie geändert
oder gelöscht. Darum darf ein Gerät dieselben Einträge nach einem Ausfall gefahrlos nochmals schicken,
und mehrere Geräte können gleichzeitig buchen. Zählerstände rechnet die Oberfläche aus dem Protokoll.
"""
import datetime as dt
import json
import os
import re
import sqlite3
import threading
import time

_LOCK = threading.Lock()
S = {"db": None, "ziel": None, "zuletzt": 0.0, "log": print}
BILD = re.compile(r"[a-z]{1,20}")
ID = re.compile(r"[A-Za-z0-9_.-]{1,80}")
ZEIT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,3})?Z")
GRUPPEN = ("kalt", "heiss", "alkohol", "speisen")
# Was jemand mit der Rolle „Nur bestellen“ bekommt: keine Zahlungen und keine Striche
SICHTBAR_BESTELLEN = ("art", "va", "va_ende", "uhr", "zeiten", "pers", "best", "best_ende")
# Startkarte, solange noch nie etwas angelegt wurde
KARTE = [("almdudler", "Almdudler", "kalt", 250), ("frucade", "Frucade", "kalt", 250), ("murelli", "Murelli", "kalt", 250),
         ("cola", "Cola", "kalt", 250), ("kaffee", "Kaffee", "heiss", 250), ("tee", "Tee", "heiss", 200),
         ("bier", "Bier", "alkohol", 300), ("weinflasche", "Wein Flasche", "alkohol", 1200),
         ("feuerwasser", "Feuerwasser", "alkohol", 250), ("schichtfleisch", "Schichtfleisch", "speisen", 1200),
         ("wuerstel", "Würstel", "speisen", 400), ("kuchen", "Kuchen", "speisen", 250)]


def init(data_dir, backup_dir, log):
    S["ziel"], S["log"] = backup_dir, log
    db = sqlite3.connect(os.path.join(data_dir, "ausschank.db"), check_same_thread=False)
    db.execute("pragma synchronous = full")
    with db:
        db.execute("create table if not exists buch(nr integer primary key autoincrement, id text unique not null, "
                   "empfangen text not null, uid text, wer text, inhalt text not null)")
        if not db.execute("select 1 from buch limit 1").fetchone():
            for n, (a, name, gruppe, preis) in enumerate(KARTE, 1):
                e = {"id": "start-" + a, "zeit": "2026-01-01T00:00:00Z", "typ": "art", "a": a, "name": name,
                     "gruppe": gruppe, "preis": preis, "sort": n, "aktiv": True}
                db.execute("insert into buch(id, empfangen, uid, wer, inhalt) values(?,?,?,?,?)",
                           (e["id"], e["zeit"], "", "Startkarte", json.dumps(e, ensure_ascii=False)))
    S["db"] = db


def darf(user):
    return bool(user) and (user.get("rolle") in ("admin", "kdt") or user.get("schank") is True)


def nur_bestellen(user):
    return bool(user) and user.get("rolle") == "bestellen"


def _id(e, k, leer=False):
    v = e.get(k)
    if leer and v in ("", None):
        return ""
    if not isinstance(v, str) or not ID.fullmatch(v):
        raise ValueError("Feld " + k)
    return v


def _text(e, k):
    v = str(e.get(k) or "").strip()[:60]
    if not v:
        raise ValueError("Feld " + k)
    return v


def _zahl(e, k, von, bis, leer=False):
    v = e.get(k)
    if leer and v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or not von <= v <= bis:
        raise ValueError("Feld " + k)
    return v


def pruefe(e):
    """Nimmt nur bekannte Felder mit gültigen Werten."""
    if not isinstance(e, dict):
        raise ValueError("kein Eintrag")
    typ, r = e.get("typ"), {"id": _id(e, "id"), "zeit": e.get("zeit"), "typ": e.get("typ")}
    if not isinstance(r["zeit"], str) or not ZEIT.fullmatch(r["zeit"]):
        raise ValueError("Feld zeit")
    if typ == "art":
        if e.get("gruppe") not in GRUPPEN:
            raise ValueError("Feld gruppe")
        r.update(a=_id(e, "a"), name=_text(e, "name"), gruppe=e["gruppe"], preis=_zahl(e, "preis", 0, 9999999, True),
                 sort=_zahl(e, "sort", 0, 99999), aktiv=e.get("aktiv") is not False)
        if e.get("bild"):  # selbst gewähltes Bild; ohne Angabe wählt die Oberfläche nach dem Namen
            if not isinstance(e["bild"], str) or not BILD.fullmatch(e["bild"]):
                raise ValueError("Feld bild")
            r["bild"] = e["bild"]
    else:
        r["v"] = _id(e, "v")
        if typ == "va":
            dt.date.fromisoformat(str(e.get("datum")))
            r.update(name=_text(e, "name"), datum=e["datum"], probe=e.get("probe") is True)
            if e.get("kassa") == "zeit":  # Kassa mit Ausschankzeit, Tischen und Bestellungen
                if e.get("fuer") not in ("ff", "verein", "privat"):
                    raise ValueError("Feld fuer")
                r.update(kassa="zeit", fuer=e["fuer"], traeger=_text(e, "traeger"), tische=_zahl(e, "tische", 0, 60))
        elif typ == "uhr":
            r["an"] = e.get("an") is True
        elif typ == "zeiten":
            for k in ("von", "bis"):
                if not isinstance(e.get(k), str) or not ZEIT.fullmatch(e[k]):
                    raise ValueError("Feld " + k)
            if e["bis"] <= e["von"]:
                raise ValueError("Feld bis")
            r.update(von=e["von"], bis=e["bis"])
        elif typ == "best":
            pos = e.get("pos")
            if not isinstance(pos, list) or not 1 <= len(pos) <= 100:
                raise ValueError("Feld pos")
            r.update(p=_id(e, "p", True), pos=[{"a": _id(q, "a"), "n": _zahl(q, "n", 1, 999)} for q in pos],
                     notiz=str(e.get("notiz") or "").strip()[:120])
        elif typ == "best_ende":
            if e.get("st") not in ("fertig", "offen", "weg"):
                raise ValueError("Feld st")
            r.update(ref=_id(e, "ref"), st=e["st"])
        elif typ == "va_ende":
            r["zu"] = e.get("zu") is True
        elif typ == "pers":
            r.update(p=_id(e, "p"), name=_text(e, "name"), weg=e.get("weg") is True)
        elif typ == "strich":
            r.update(p=_id(e, "p", True), a=_id(e, "a"), n=_zahl(e, "n", -9999, 9999))
        elif typ == "storno":
            r["ref"] = _id(e, "ref")
        elif typ == "zahl":
            pos = e.get("pos")
            if e.get("art") not in ("bezahlt", "rest") or not isinstance(pos, list) or not 1 <= len(pos) <= 200:
                raise ValueError("Feld pos")
            liste = []
            for q in pos:
                x = {"a": _id(q, "a"), "name": _text(q, "name"), "n": _zahl(q, "n", 1, 9999), "preis": _zahl(q, "preis", 0, 9999999),
                     "eig": _zahl(q, "eig", 0, 9999), "extra": _zahl(q, "extra", 0, 9999)}
                if x["eig"] + x["extra"] > x["n"]:
                    raise ValueError("Feld pos")
                liste.append(x)
            summe = sum(x["n"] * x["preis"] for x in liste) if e["art"] == "bezahlt" else 0
            if e.get("summe") != summe:
                raise ValueError("Summe stimmt nicht")
            if e["art"] == "bezahlt" and e.get("tg") is not None:  # Trinkgeld, zählt nicht zur Summe der Waren
                r["tg"] = _zahl(e, "tg", 0, 9999999)
            r.update(p=_id(e, "p", True), art=e["art"], pos=liste, summe=summe, gegeben=_zahl(e, "gegeben", 0, 9999999, True))
        else:
            raise ValueError("unbekannte Art")
    if e.get("direkt") is True and typ in ("strich", "zahl"):
        r["direkt"] = True
    if e.get("herkunft"):
        r["herkunft"] = str(e["herkunft"])[:40]
    return r


def abgleich(uid, user, body):
    """Neue Einträge anhängen und alles seit 'seit' zurückgeben – ein Aufruf für beides."""
    db, ok, nein, neu = S["db"], [], [], body.get("neu") or []
    if not isinstance(neu, list) or len(neu) > 500:
        raise ValueError("zu viele Einträge")
    nurb = nur_bestellen(user)
    jetzt = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _LOCK:
        with db:
            for e in neu:
                try:
                    r = pruefe(e)
                    if nurb and not _darf_bestellen(db, uid, r):
                        raise ValueError("Nur Bestellen erlaubt")
                except (ValueError, TypeError, AttributeError) as x:
                    nein.append({"id": str((e.get("id") if isinstance(e, dict) else "") or ""), "grund": str(x)})
                    continue
                db.execute("insert or ignore into buch(id, empfangen, uid, wer, inhalt) values(?,?,?,?,?)",
                           (r["id"], jetzt, uid, str(user.get("name") or "")[:60], json.dumps(r, ensure_ascii=False)))
                ok.append(r["id"])
        ende = db.execute("select coalesce(max(nr), 0) from buch").fetchone()[0]
        seit = body.get("seit") if isinstance(body.get("seit"), int) else 0
        alles = seit <= 0 or seit > ende  # Gerät ist weiter als der Server: Sicherung wurde zurückgespielt
        zeilen = db.execute("select nr, wer, empfangen, inhalt from buch where nr > ? order by nr", (0 if alles else seit,)).fetchall()
        if ok:
            _sichern(any(e.get("typ") == "va_ende" for e in neu if isinstance(e, dict)))
    buch = [dict(json.loads(i), nr=n, wer=w, empfangen=z) for n, w, z, i in zeilen]
    if nurb:
        buch = [e for e in buch if e.get("typ") in SICHTBAR_BESTELLEN]
    return {"ok": True, "nr": ende, "alles": alles, "genommen": ok, "abgelehnt": nein, "nurb": nurb, "buch": buch}


def _darf_bestellen(db, uid, r):
    """Rolle „Nur bestellen“: Bestellung aufgeben, Tisch oder Name anlegen, eigene Bestellung zurücknehmen."""
    if r["typ"] == "best":
        return True
    if r["typ"] == "pers":
        return not r["weg"]
    if r["typ"] == "best_ende" and r["st"] == "weg":
        z = db.execute("select uid from buch where id = ?", (r["ref"],)).fetchone()
        return bool(z) and z[0] == uid
    return False


def _sichern(sofort):
    """Tageskopie neben die Prüfkartei-Sicherungen, höchstens alle 5 Minuten, beim Abschluss sofort."""
    if not sofort and time.time() - S["zuletzt"] < 300:
        return
    S["zuletzt"] = time.time()
    try:
        p = os.path.join(S["ziel"], "ausschank-" + dt.date.today().isoformat() + ".db")
        with sqlite3.connect(p + ".tmp") as z:
            S["db"].backup(z)
        z.close()
        os.replace(p + ".tmp", p)
    except Exception as x:
        S["log"](f"Ausschank-Sicherung fehlgeschlagen: {x}")
