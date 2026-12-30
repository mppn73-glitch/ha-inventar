"""Wächter: pingt die wichtigen Geräte an, schreibt Ausfälle mit und zeigt sie an."""
import json
import os
import re
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from urteil import KERN, urteil

DATEN = os.environ.get("WA_DATEN", "/data")
DB = os.path.join(DATEN, "waechter.db")
WWW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "www", "index.html")
ERLAUBT = set(os.environ.get("WA_ERLAUBT", "172.30.32.2").split(","))
TAKT, NOETIG, TAGE = 10, 2, 30
HAEUSER = {
    "H51": {"name": "Haus 51", "wechselrichter": "192.168.1.104", "archer_ip": "192.168.1.3", "archer_mac": 0x1AA8},
    "H27": {"name": "Haus 27", "wechselrichter": "192.168.1.200", "archer_ip": "", "archer_mac": None},
}
IPV4 = re.compile(r"^(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)$")
MAC = re.compile(r"^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$")


def optionen():
    try:
        with open(os.path.join(DATEN, "options.json"), encoding="utf-8") as f:
            o = json.load(f)
    except (OSError, ValueError):
        o = {}
    h = o.get("haus") if o.get("haus") in HAEUSER else "H51"

    def ip(name, sonst):
        w = str(o.get(name) or "").strip()
        if w and not IPV4.match(w):
            print(f"{name}: '{w}' ist keine gültige Adresse, nehme {sonst}")
        return w if IPV4.match(w) else sonst
    return h, ip("hauptrouter", "192.168.1.1"), ip("wechselrichter", HAEUSER[h]["wechselrichter"])


KENNUNG, ROUTER, WR = optionen()
HAUS = HAEUSER[KENNUNG]
SPERRE = threading.RLock()


# ---------- Ablage ----------
def db():
    c = sqlite3.connect(DB, timeout=20)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def anlegen():
    with closing(db()) as c, c:
        c.execute("CREATE TABLE IF NOT EXISTS minute(t INTEGER, ziel TEXT, ok INTEGER, n INTEGER, ms REAL, PRIMARY KEY(t,ziel)) WITHOUT ROWID")
        c.execute("CREATE TABLE IF NOT EXISTS ausfall(id INTEGER PRIMARY KEY, von REAL, bis REAL, art TEXT, weg TEXT, kabel INTEGER, am_archer INTEGER, archer_da INTEGER)")
        c.execute("CREATE TABLE IF NOT EXISTS wahl(k TEXT PRIMARY KEY, v TEXT)")


def wahl():
    w = {"ip": "", "mac": "", "sicher": False, "am_archer": True}
    with closing(db()) as c:
        for k, v in c.execute("SELECT k,v FROM wahl"):
            w[k] = json.loads(v)
    return w


def wahl_setzen(**neu):
    with SPERRE, closing(db()) as c, c:
        c.executemany("INSERT OR REPLACE INTO wahl VALUES(?,?)", [(k, json.dumps(v)) for k, v in neu.items()])
        WAHL.update(neu)


# ---------- Messen ----------
def ping(ip, warten=2):
    try:
        r = subprocess.run(["ping", "-c", "1", "-W", str(warten), ip], capture_output=True, text=True, timeout=warten + 3)
    except (subprocess.TimeoutExpired, OSError):
        return None
    m = re.search(r"time[=<]([\d.]+)", r.stdout)
    return float(m.group(1)) if r.returncode == 0 and m else None


def erreichbar(ziel, ip):
    """Millisekunden oder None. Internet: eine von zwei Adressen reicht."""
    if ziel == "internet":
        a = ping("8.8.8.8")
        return a if a is not None else ping("1.1.1.1")
    a = ping(ip)
    if a is None and ziel in ("router", "archer", "archer2"):   # mancher Router ignoriert Pings
        t = time.time()
        try:
            socket.create_connection((ip, 80), 2).close()
            return (time.time() - t) * 1000
        except ConnectionRefusedError:
            return (time.time() - t) * 1000
        except OSError:
            return None
    return a


def karte():
    """Netzwerkkarte, über die der Lenovo ins Haus geht."""
    try:
        with open("/proc/net/route") as f:
            for z in f.readlines()[1:]:
                t = z.split()
                if t[1] == "00000000" and not t[0].startswith(("tailscale", "docker", "hassio", "veth")):
                    return t[0]
    except (OSError, IndexError):
        pass
    return ""


def kabelzaehler(name):
    """Zählt mit, wie oft die Kabelverbindung gewechselt hat. None, wenn die Karte das nicht liefert."""
    try:
        with open(f"/sys/class/net/{name}/carrier_changes") as f:
            return int(f.read())
    except (OSError, ValueError):
        return None


def nachbarn():
    """ip -> mac aus der Nachbartabelle vom Lenovo."""
    raus = {}
    try:
        with open(os.environ.get("WA_ARP", "/proc/net/arp")) as f:
            for z in f.readlines()[1:]:
                t = z.split()
                if len(t) >= 4 and t[2] != "0x0" and t[3] != "00:00:00:00:00:00":
                    raus[t[0]] = t[3].lower()
    except OSError:
        pass
    return raus


def titel(ip):
    """Überschrift der Geräteseite, zum Erkennen."""
    try:
        with socket.create_connection((ip, 80), 1.5) as s:
            s.settimeout(1.5)
            s.sendall(f"GET / HTTP/1.0\r\nHost: {ip}\r\n\r\n".encode())
            roh = b""
            ende = time.time() + 3
            while len(roh) < 20000 and time.time() < ende:
                b = s.recv(4096)
                if not b:
                    break
                roh += b
    except OSError:
        if not locals().get("roh"):
            return ""
    m = re.search(rb"<title[^>]*>([^<]{1,80})", roh, re.I)
    return m.group(1).decode("utf-8", "replace").strip() if m else ""


def suchen():
    """Alle Geräte im Netz auflisten und den Archer erkennen."""
    if not SUCHE.acquire(blocking=False):
        return
    try:
        STAND["sucht"] = True
        vor = ROUTER.rsplit(".", 1)[0]
        with ThreadPoolExecutor(40) as p:
            list(p.map(lambda i: ping(f"{vor}.{i}", 1), range(1, 255)))
        n = {ip: mac for ip, mac in nachbarn().items() if ip.startswith(vor + ".")}
        ips = sorted(n, key=lambda x: int(x.rsplit(".", 1)[1]))
        with ThreadPoolExecutor(12) as p:
            # Beim Wechselrichter nicht anklopfen, sein Dongle verträgt nur wenige Verbindungen
            namen = list(p.map(lambda i: "" if i == WR else titel(i), ips))
        liste = []
        for ip, name in zip(ips, namen):
            fest = {ROUTER: "Hauptrouter", WR: "Wechselrichter"}.get(ip)
            passt = HAUS["archer_mac"] is not None and abs(int(n[ip][-5:].replace(":", ""), 16) - HAUS["archer_mac"]) <= 2
            liste.append({"ip": ip, "mac": n[ip], "name": fest or name, "fest": bool(fest), "archer": passt or "archer" in name.lower()})
        STAND["geraete"], STAND["gesucht"] = liste, time.time()
        frei = [g for g in liste if not g["fest"]]
        if WAHL["mac"]:                      # gleiches Gerät, vielleicht neue Adresse
            g = next((g for g in frei if g["mac"] == WAHL["mac"]), None)
            if g and g["ip"] != WAHL["ip"]:
                print(f"Archer hat jetzt {g['ip']} statt {WAHL['ip']}")
                wahl_setzen(ip=g["ip"])
        else:
            sicher = [g for g in frei if g["archer"] and HAUS["archer_mac"] is not None
                      and abs(int(g["mac"][-5:].replace(":", ""), 16) - HAUS["archer_mac"]) <= 2]
            g = sicher[0] if len(sicher) == 1 else next((g for g in frei if g["ip"] == HAUS["archer_ip"]), None)
            if g:
                wahl_setzen(ip=g["ip"], mac=g["mac"], sicher=len(sicher) == 1)
                print(f"Archer: {g['ip']} {g['mac']} {'erkannt' if len(sicher) == 1 else 'vermutet'}")
    except Exception as e:                   # Suche darf das Messen nie stören
        print("Suche fehlgeschlagen:", repr(e))
    finally:
        STAND["sucht"] = False
        SUCHE.release()


def suchen_nebenbei():
    threading.Thread(target=suchen, daemon=True).start()


SUCHE = threading.Lock()
STAND = {"geraete": [], "gesucht": 0, "sucht": False, "live": {}, "kabel": None}


class Buch:
    """Macht aus einzelnen Messrunden Ausfälle. t und Messwerte kommen von außen, damit es prüfbar bleibt."""

    def __init__(self):
        self.fehl, self.seit, self.je = {}, {}, set()   # Fehler in Folge, erster Fehler, hat je geantwortet
        self.offen = {}                                 # "netz" / "wechselrichter" -> id
        self.kabel_alt, self.kabel_t = None, 0
        self.minute = {}
        with closing(db()) as c:
            self.je = {z for z, in c.execute("SELECT DISTINCT ziel FROM minute WHERE ok>0")}

    def vergessen(self, ziel):
        for d in (self.fehl, self.seit):
            d.pop(ziel, None)
        self.je.discard(ziel)

    def start(self, t, hochgefahren):
        """Lücke seit dem letzten Lauf festhalten und liegen gebliebene Ausfälle schließen."""
        with closing(db()) as c, c:
            letzte = c.execute("SELECT MAX(t) FROM minute").fetchone()[0]
            if letzte is None:
                return
            ende = letzte + 60
            c.execute("UPDATE ausfall SET bis=MAX(von,?) WHERE bis IS NULL", (ende,))
            if t - ende > 120:
                art = "neustart" if hochgefahren > ende - 60 else "pause"
                c.execute("INSERT INTO ausfall(von,bis,art,weg,kabel,am_archer,archer_da) VALUES(?,?,?,'[]',0,0,0)", (ende, t, art))

    def runde(self, t, werte, kabel, am_archer):
        """werte: ziel -> ms oder None"""
        for z, ms in werte.items():
            m = self.minute.setdefault((int(t // 60 * 60), z), [0, 0, 0.0])
            m[1] += 1
            if ms is not None:
                m[0] += 1
                m[2] += ms
                self.je.add(z)
                self.fehl[z] = 0
            else:
                self.fehl[z] = self.fehl.get(z, 0) + 1
                if self.fehl[z] == 1:
                    self.seit[z] = t
        if kabel is not None:
            if self.kabel_alt is not None and kabel != self.kabel_alt:
                self.kabel_t = t
            self.kabel_alt = kabel
        weg = {z for z in werte if self.fehl.get(z, 0) >= NOETIG and z in self.je}
        wackelt = {z for z in werte if self.fehl.get(z, 0) and z in self.je}
        riss = self.kabel_t and t - self.kabel_t < 90
        kern = weg & set(KERN)
        with closing(db()) as c, c:
            da = int("archer" in self.je and "archer" in werte)
            if "netz" in self.offen:
                i = self.offen["netz"]
                alt, k, von = c.execute("SELECT weg,kabel,von FROM ausfall WHERE id=?", (i,)).fetchone()
                neu = sorted(set(json.loads(alt)) | kern)
                c.execute("UPDATE ausfall SET weg=?,kabel=? WHERE id=?", (json.dumps(neu), int(k or self.kabel_t >= von - 30), i))
                if not wackelt & set(KERN):
                    c.execute("UPDATE ausfall SET bis=? WHERE id=?", (t, i))
                    del self.offen["netz"]
                    self.kabel_t = 0
            elif kern or (riss and self.kabel_t == t):
                # Reißt nur das Kabel kurz ab, zählt das auch, selbst wenn kein Ping verloren ging
                von = min([self.seit[z] for z in kern] + ([self.kabel_t] if riss else []))
                self.offen["netz"] = c.execute(
                    "INSERT INTO ausfall(von,art,weg,kabel,am_archer,archer_da) VALUES(?,'netz',?,?,?,?)",
                    (von, json.dumps(sorted(kern)), int(bool(riss)), int(am_archer), da)).lastrowid
                if "wechselrichter" in self.offen:       # fiel mit dem Netz zusammen aus: gehört dazu
                    w = self.offen["wechselrichter"]
                    if c.execute("SELECT von FROM ausfall WHERE id=?", (w,)).fetchone()[0] >= von - 60 and kern & {"archer", "router"}:
                        c.execute("DELETE FROM ausfall WHERE id=?", (w,))
                        del self.offen["wechselrichter"]
            if "wechselrichter" in self.offen:
                if not self.fehl.get("wechselrichter"):
                    c.execute("UPDATE ausfall SET bis=? WHERE id=?", (t, self.offen.pop("wechselrichter")))
            elif "wechselrichter" in weg and not wackelt & {"archer", "router"} and "netz" not in self.offen and t - self.seit["wechselrichter"] >= 60:
                self.offen["wechselrichter"] = c.execute(
                    "INSERT INTO ausfall(von,art,weg,kabel,am_archer,archer_da) VALUES(?,'geraet','[\"wechselrichter\"]',0,?,?)",
                    (max(self.seit["wechselrichter"], self.netz_ende(c)), int(am_archer), da)).lastrowid
            fertig = [k for k in self.minute if k[0] < int(t // 60 * 60)]
            for k in fertig:
                ok, n, ms = self.minute.pop(k)
                c.execute("INSERT OR REPLACE INTO minute VALUES(?,?,?,?,?)", (*k, ok, n, round(ms / ok, 1) if ok else None))
            if fertig and int(t // 60) % 60 == 0:
                c.execute("DELETE FROM minute WHERE t<?", (t - TAGE * 86400,))
                c.execute("DELETE FROM ausfall WHERE bis<?", (t - TAGE * 86400,))
        return weg

    @staticmethod
    def netz_ende(c):
        return c.execute("SELECT MAX(bis) FROM ausfall WHERE art='netz'").fetchone()[0] or 0


def ziele():
    z = {"router": ROUTER, "internet": "8.8.8.8", "wechselrichter": WR}
    if WAHL["ip"]:
        z["archer"] = WAHL["ip"]
    return z


def schleife():
    suchen_nebenbei()
    with ThreadPoolExecutor(8) as p:
        while True:
            t = time.time()
            try:
                z = ziele()
                werte = dict(zip(z, p.map(lambda k: erreichbar(k, z[k]), z)))
                name = karte() or STAND.get("karte", "")
                STAND["karte"] = name
                zahl = kabelzaehler(name) if name else None
                STAND["kabel"] = zahl is not None
                with SPERRE:
                    # Wurde der Archer während der Runde umgewählt, zählt diese Messung nicht für ihn
                    if WAHL["ip"] != z.get("archer", ""):
                        werte.pop("archer", None)
                    weg = BUCH.runde(t, werte, zahl, WAHL["am_archer"])
                    STAND["live"] = {k: {"ms": v, "weg": k in weg, "nie": k not in BUCH.je} for k, v in werte.items()}
                    STAND["t"] = t
                fehlt = not WAHL["ip"] or "archer" in weg or "archer" not in BUCH.je
                if fehlt and "router" not in weg and t - STAND["gesucht"] > 900 and not STAND["sucht"]:
                    suchen_nebenbei()
            except Exception as e:
                print("Messrunde fehlgeschlagen:", repr(e))
            time.sleep(max(1, TAKT - (time.time() - t)))


# ---------- Anzeige ----------
def liste(ab):
    raus = []
    with closing(db()) as c:
        for von, bis, art, weg, kabel, am, da in c.execute(
                "SELECT von,bis,art,weg,kabel,am_archer,archer_da FROM ausfall WHERE bis IS NULL OR bis>=? ORDER BY von DESC LIMIT 300", (ab,)):
            if art == "neustart":
                u = ("lenovo", "Lenovo neu gestartet", "Der Lenovo war aus oder hat neu gestartet. In dieser Zeit wurde nicht gemessen.")
            elif art == "pause":
                u = ("", "Wächter war aus", "In dieser Zeit wurde nicht gemessen, zum Beispiel wegen eines Updates.")
            else:
                u = urteil(json.loads(weg), kabel, am, da)
            raus.append({"von": von, "bis": bis, "schuld": u[0], "titel": u[1], "text": u[2]})
    return raus


def balken(stunden, jetzt):
    """Je Ziel 96 Felder: 0 keine Messung, 1 in Ordnung, 2 teilweise weg, 3 weg."""
    breite = stunden * 3600 / 96
    ab = jetzt - stunden * 3600
    raus = {}
    with closing(db()) as c:
        for t, z, ok, n in c.execute("SELECT t,ziel,ok,n FROM minute WHERE t>=?", (ab - 60,)):
            i = int((t + 30 - ab) // breite)
            if 0 <= i < 96:
                f = raus.setdefault(z, [[0, 0] for _ in range(96)])[i]
                f[0] += ok
                f[1] += n
    # Ein einzelner verlorener Ping färbt noch nicht
    return {z: [0 if not n else 1 if n - ok < 2 else 3 if ok * 2 < n else 2 for ok, n in f] for z, f in raus.items()}


class Seite(BaseHTTPRequestHandler):
    server_version, sys_version = "Waechter", ""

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
        if not self.darf():
            return
        u = urllib.parse.urlparse(self.path)
        pfad = u.path.rstrip("/")
        if pfad in ("", "/index.html"):
            with open(WWW, "rb") as f:
                return self.antwort(200, f.read(), "text/html; charset=utf-8")
        if pfad == "/api/daten":
            st = urllib.parse.parse_qs(u.query).get("h", ["24"])[0]
            st = int(st) if st in ("3", "24", "168") else 24
            t = time.time()
            with closing(db()) as c:
                erste = c.execute("SELECT MIN(t) FROM minute").fetchone()[0]
            return self.antwort(200, {"haus": HAUS["name"], "kennung": KENNUNG, "jetzt": t, "stunden": st, "seit": erste, "live": STAND["live"],
                                      "t": STAND.get("t"), "kabel": STAND["kabel"], "wahl": WAHL, "balken": balken(st, t), "ausfaelle": liste(t - st * 3600),
                                      "geraete": STAND["geraete"], "sucht": STAND["sucht"], "ips": {"router": ROUTER, "wechselrichter": WR}})
        self.antwort(404, {"fehler": "Nicht gefunden"})

    def do_POST(self):
        if not self.darf():
            return
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2000:
            return self.antwort(413, {"fehler": "Zu groß"})
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
            assert isinstance(d, dict)
        except (ValueError, AssertionError):
            return self.antwort(400, {"fehler": "Eingabe unlesbar"})
        if self.path == "/api/suchen":
            suchen_nebenbei()
            return self.antwort(200, {"ok": True})
        if self.path == "/api/wahl":
            if isinstance(d.get("am_archer"), bool):
                wahl_setzen(am_archer=d["am_archer"])
            if "mac" in d:
                g = next((g for g in STAND["geraete"] if g["mac"] == d["mac"] and not g["fest"]), None)
                if not g or not MAC.match(g["mac"]):
                    return self.antwort(400, {"fehler": "Gerät nicht gefunden, bitte neu suchen."})
                with SPERRE:
                    if g["mac"] != WAHL["mac"]:
                        BUCH.vergessen("archer")
                        with closing(db()) as c, c:      # alte Messung gehörte zu einem anderen Gerät
                            c.execute("DELETE FROM minute WHERE ziel='archer'")
                        BUCH.minute = {k: v for k, v in BUCH.minute.items() if k[1] != "archer"}
                    wahl_setzen(ip=g["ip"], mac=g["mac"], sicher=True)
            return self.antwort(200, {"ok": True})
        self.antwort(404, {"fehler": "Nicht gefunden"})


def hochgefahren():
    try:
        with open("/proc/uptime") as f:
            return time.time() - float(f.read().split()[0])
    except (OSError, ValueError):
        return 0


anlegen()
WAHL = wahl()
BUCH = Buch()

if __name__ == "__main__":
    print(f"Wächter {HAUS['name']}: Hauptrouter {ROUTER}, Wechselrichter {WR}, Netzwerkkarte {karte() or 'unbekannt'}")
    BUCH.start(time.time(), hochgefahren())
    threading.Thread(target=schleife, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("WA_PORT", 8177))), Seite).serve_forever()
