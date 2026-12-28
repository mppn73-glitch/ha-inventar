"""Ausschank: kleiner Speicher (SQLite) plus Oberfläche, nur über Home Assistant (Ingress) erreichbar."""
import json
import os
import re
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DATA = os.environ.get("AS_DATA", "/data")
ERLAUBT = set(os.environ.get("AS_ERLAUBT", "172.30.32.2").split(","))
WWW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "www")
SAMMLUNGEN = ("artikel", "konten", "zahlungen")
PFAD = re.compile(r"(artikel|konten|zahlungen)/([A-Za-z0-9_-]{1,60})")
SCHLOSS = threading.Lock()

KARTE = [("almdudler", "Almdudler", "flasche", "#c8102e"), ("frucade", "Frucade", "flasche", "#f58220"),
         ("murelli", "Murelli", "glas", "#f9b233"), ("bier", "Bier", "krug", "#8a5a12"),
         ("kaffee", "Kaffee", "tasse", "#5a3420"), ("cola", "Cola", "glas", "#2b1512"),
         ("kuchen", "Kuchen", "kuchen", "#c2457a"), ("gluehwein", "Glühwein", "tasse", "#7b1e3a")]

DB = sqlite3.connect(os.path.join(DATA, "ausschank.db"), check_same_thread=False)
with DB:
    DB.execute("create table if not exists dok(samml text, id text, inhalt text, primary key(samml, id))")
    DB.execute("create table if not exists stand(samml text primary key, rev integer)")
    if not DB.execute("select 1 from stand").fetchone():
        DB.executemany("insert into stand values(?, 1)", [(s,) for s in SAMMLUNGEN])
        for n, (i, name, symbol, farbe) in enumerate(KARTE, 1):
            DB.execute("insert into dok values('artikel', ?, ?)", (i, json.dumps(
                {"name": name, "symbol": symbol, "farbe": farbe, "sort": n, "preis": None, "aktiv": True})))
    if DB.execute("pragma user_version").fetchone()[0] < 1:  # 1.1.0: Schichtfleisch dazu, auch bei bestehender Karte
        karte = [json.loads(t) for (t,) in DB.execute("select inhalt from dok where samml = 'artikel'")]
        if not any(a["name"].strip().lower() == "schichtfleisch" and a.get("aktiv", True) for a in karte):
            DB.execute("insert or ignore into dok values('artikel', 'schichtfleisch', ?)", (json.dumps(
                {"name": "Schichtfleisch", "symbol": "teller", "farbe": "#2f5d62", "preis": None, "aktiv": True,
                 "sort": max([a.get("sort") or 0 for a in karte], default=0) + 1}),))
            DB.execute("update stand set rev = (select max(rev) from stand) + 1 where samml = 'artikel'")
        DB.execute("pragma user_version = 1")


def rev():
    return DB.execute("select max(rev) from stand").fetchone()[0]


def lesen(seit):
    with SCHLOSS:
        r = rev()
        if seit > r:  # Sicherung zurückgespielt: alles neu schicken
            seit = 0
        neu = {}
        for (s,) in DB.execute("select samml from stand where rev > ?", (seit,)).fetchall():
            sql = "select id, inhalt from dok where samml = ?"
            if s == "zahlungen":
                sql += " order by json_extract(inhalt, '$.zeit') desc limit 1000"
            neu[s] = {i: json.loads(t) for i, t in DB.execute(sql, (s,))}
        return {"rev": r, "neu": neu}


def schreiben(samml, id_, inhalt):
    with SCHLOSS, DB:
        if inhalt is None:
            DB.execute("delete from dok where samml = ? and id = ?", (samml, id_))
        else:
            DB.execute("insert or replace into dok values(?, ?, ?)", (samml, id_, json.dumps(inhalt)))
        r = rev() + 1
        DB.execute("update stand set rev = ? where samml = ?", (r, samml))
        return {"rev": r}


class Seite(BaseHTTPRequestHandler):
    def antwort(self, code, daten, typ="application/json"):
        if not isinstance(daten, bytes):
            daten = json.dumps(daten).encode()
        self.send_response(code)
        self.send_header("Content-Type", typ + "; charset=utf-8")
        self.send_header("Content-Length", str(len(daten)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(daten)

    def erlaubt(self):
        if self.client_address[0] in ERLAUBT:
            return True
        self.antwort(403, {"fehler": "Nur über Home Assistant"})
        return False

    def do_GET(self):
        if not self.erlaubt():
            return
        u = urlparse(self.path)
        if u.path.endswith("/api/stand"):
            wert = parse_qs(u.query).get("seit", ["0"])[0]
            return self.antwort(200, lesen(int(wert) if wert.isdigit() else 0))
        name, typ = ("speicher.js", "text/javascript") if u.path.endswith("/speicher.js") else ("index.html", "text/html")
        with open(os.path.join(WWW, name), "rb") as f:
            self.antwort(200, f.read(), typ)

    def do_POST(self):
        if not self.erlaubt():
            return
        try:
            laenge = int(self.headers.get("Content-Length", 0))
            if not 0 < laenge <= 200_000:
                raise ValueError("Länge")
            d = json.loads(self.rfile.read(laenge))
            m = PFAD.fullmatch(d["pfad"])
            if not m or not (d["inhalt"] is None or isinstance(d["inhalt"], dict)):
                raise ValueError("Pfad oder Inhalt")
        except (ValueError, KeyError, TypeError) as e:
            return self.antwort(400, {"fehler": str(e)})
        self.antwort(200, schreiben(m[1], m[2], d["inhalt"]))

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print("Ausschank läuft", flush=True)
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("AS_PORT", 8099))), Seite).serve_forever()
