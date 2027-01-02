#!/usr/bin/env python3
"""FF Prüfkartei – kleiner Server für Home Assistant (Add-on).

Speichert die Daten der Prüfkartei zentral, damit Handy, Tablet, PC und
Fernseher denselben Stand sehen. Nur Python-Standardbibliothek.
"""
import base64
import copy
import datetime as dt
import hmac
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import auth
import kiosk
import lage
import online
import schank
import wastl

VERSION = "2.1.11"
DATA_DIR = os.environ.get("FF_DATA_DIR", "/data")
WWW_DIR = os.environ.get("FF_WWW_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "www"))
SHARE_DIR = os.environ.get("FF_SHARE_DIR", "/share/ff_pruefkartei")
KIOSK_PORT = int(os.environ.get("FF_KIOSK_PORT", "8097"))
PORT = int(os.environ.get("FF_PORT", "8099"))  # im Container; nach außen 8098
# Eigener, strengerer Eingang fürs Internet. Nur innerhalb des Containers erreichbar, solange ihn niemand weiterleitet.
NETZ_PORT = int(os.environ.get("FF_NETZ_PORT", "8096"))
NETZ_GESPERRT = ("/api/restore", "/api/kiosk", "/api/wastl", "/api/pinstand")
GEMINI_URL = os.environ.get("FF_GEMINI_URL", "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent")
INGRESS_IP = "172.30.32.2"
MAX_BODY = 60 * 1024 * 1024
STATE_FILE = os.path.join(DATA_DIR, "state.json")

LOCK = threading.Lock()
DB = {"rev": 0, "state": None}


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def load_options():
    try:
        with open(os.path.join(DATA_DIR, "options.json"), encoding="utf-8") as f:
            o = json.load(f)
    except Exception:
        o = {}
    return {
        "zugangscode": str(o.get("zugangscode") or os.environ.get("FF_KEY", "")).strip(),
        "gemini_api_key": str(o.get("gemini_api_key") or os.environ.get("FF_GEMINI_KEY", "")).strip(),
        "gemini_model": str(o.get("gemini_model") or "gemini-2.5-flash").strip(),
        "backup_tage": int(o.get("backup_tage") or 30),
        "ki_erkennung": bool(o.get("ki_erkennung", True)),
        "ki_entity": str(o.get("ki_entity") or "").strip(),
        "kalender_url": str(o.get("kalender_ics_url") or "").strip(),
        "bl_kunde": str(o.get("blaulichtsms_kundennummer") or "").strip(),
        "bl_user": str(o.get("blaulichtsms_benutzer") or "").strip(),
        "bl_pass": str(o.get("blaulichtsms_passwort") or "").strip(),
        "einsatz_namen": str(o.get("einsatz_namen") or "kurz").strip(),
        "einsatz_stunden": float(o.get("einsatz_stunden") or 3),
    }


OPT = load_options()


# ---------------------------------------------------------------- Speicher
def load_db():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                d = json.load(f)
            DB["rev"] = int(d.get("rev", 0))
            DB["state"] = d.get("state")
            log(f"Daten geladen (Stand {DB['rev']})")
            return
        except Exception as e:  # beschädigte Datei: letzte Sicherung versuchen
            log(f"state.json nicht lesbar: {e}")
            for p in sorted(backup_files(), reverse=True):
                try:
                    with open(p, encoding="utf-8") as f:
                        d = json.load(f)
                    DB["rev"] = int(d.get("rev", 0))
                    DB["state"] = d.get("state")
                    log(f"Aus Sicherung wiederhergestellt: {p}")
                    return
                except Exception:
                    continue
    DB["rev"] = 0
    DB["state"] = None


def backup_dir():
    for d in (SHARE_DIR, os.path.join(DATA_DIR, "backups")):
        try:
            os.makedirs(d, exist_ok=True)
            return d
        except Exception:
            continue
    return DATA_DIR


def backup_files():
    d = backup_dir()
    return [os.path.join(d, f) for f in os.listdir(d) if re.match(r"pruefkartei-\d{4}-\d{2}-\d{2}\.json$", f)]


def save_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"rev": DB["rev"], "state": DB["state"], "saved": dt.datetime.now().isoformat()}, f, ensure_ascii=False)
    os.replace(tmp, STATE_FILE)
    daily_backup()


def daily_backup():
    try:
        d = backup_dir()
        name = os.path.join(d, "pruefkartei-" + dt.date.today().isoformat() + ".json")
        shutil.copyfile(STATE_FILE, name)  # Tagesstand: wird über den Tag laufend aktualisiert
        cutoff = dt.date.today() - dt.timedelta(days=max(3, OPT["backup_tage"]))
        for p in backup_files():
            m = re.search(r"(\d{4}-\d{2}-\d{2})", p)
            if m and dt.date.fromisoformat(m.group(1)) < cutoff:
                os.remove(p)
    except Exception as e:
        log(f"Backup fehlgeschlagen: {e}")


# ---------------------------------------------------------------- Zusammenführen
def max_inv(inv):
    m = 0
    for it in inv or []:
        x = re.search(r"(\d+)\s*$", str(it.get("id", "")))
        if x:
            m = max(m, int(x.group(1)))
    return m


_MISSING = object()


def merge3(server, base, mine):
    """Dreiwege-Zusammenführung: übernimmt nur, was dieses Gerät geändert hat."""
    if mine == base:
        return server
    if server == base or server is _MISSING:
        return mine
    if isinstance(mine, dict) and isinstance(server, dict) and isinstance(base, dict):
        out = {}
        for k in set(server) | set(mine) | set(base):
            v = merge3(server.get(k, _MISSING), base.get(k, _MISSING), mine.get(k, _MISSING))
            if v is not _MISSING:
                out[k] = v
        return out
    if isinstance(mine, list) and isinstance(server, list) and isinstance(base, list) and len(mine) == len(base) == len(server):
        return [merge3(a, b, c) for a, b, c in zip(server, base, mine)]
    return mine


def apply_patches(state, patches):
    """Wendet Änderungen eines Geräts auf den zentralen Stand an.
    Gleiche Logik wie applyPatch() im Browser."""
    renamed = {}
    state.setdefault("sheets", {})
    state.setdefault("inventory", [])
    for p in patches:
        k = p.get("k")
        if k == "sheet":
            cat, sid, v = p.get("cat"), p.get("id"), p.get("v")
            for c in list(state["sheets"].keys()):
                lst = state["sheets"][c]
                idx = next((i for i, s in enumerate(lst) if s.get("id") == sid), -1)
                if idx >= 0 and (c != cat or v is None):
                    lst.pop(idx)
            if v is not None:
                lst = state["sheets"].setdefault(cat, [])
                idx = next((i for i, s in enumerate(lst) if s.get("id") == sid), -1)
                if idx >= 0:
                    lst[idx] = merge3(lst[idx], p["b"], v) if isinstance(p.get("b"), dict) else v
                else:
                    lst.append(v)
        elif k == "inv":
            iid, v = p.get("id"), p.get("v")
            inv = state["inventory"]
            idx = next((i for i, it in enumerate(inv) if it.get("id") == iid), -1)
            if v is None:
                if idx >= 0:
                    inv.pop(idx)
            elif idx >= 0 and p.get("isNew"):
                # zwei Geräte haben gleichzeitig dieselbe Nummer vergeben -> neue Nummer
                nid = "FF-INV-" + str(max(max_inv(inv), int(state.get("invCounter") or 0)) + 1).zfill(3)
                v = dict(v, id=nid)
                inv.append(v)
                renamed[iid] = nid
            elif idx >= 0:
                inv[idx] = merge3(inv[idx], p["b"], v) if isinstance(p.get("b"), dict) else v
            else:
                inv.append(v)
        elif k == "top":
            key = p.get("key")
            if "b" in p and isinstance(p.get("v"), dict):
                state[key] = merge3(state.get(key, _MISSING), p["b"], p.get("v"))
            else:
                state[key] = p.get("v")
    state["invCounter"] = max(int(state.get("invCounter") or 0), max_inv(state.get("inventory")))
    return renamed


# ---------------------------------------------------------------- KI
HA_API = os.environ.get("FF_HA_API", "http://supervisor/core/api")
MEDIA_DIR = os.environ.get("FF_MEDIA_DIR", "/media")
_KI_CACHE = {"t": 0, "ent": None}


def ha_token():
    t = os.environ.get("SUPERVISOR_TOKEN") or os.environ.get("HASSIO_TOKEN") or ""
    if not t:
        for p in ("/run/s6/container_environment/SUPERVISOR_TOKEN", "/var/run/s6/container_environment/SUPERVISOR_TOKEN"):
            try:
                with open(p) as f:
                    t = f.read().strip()
                if t:
                    break
            except OSError:
                pass
    return t


def ha_request(method, path, body=None, timeout=20):
    req = urllib.request.Request(HA_API + path, method=method,
                                 data=json.dumps(body).encode("utf-8") if body is not None else None,
                                 headers={"Authorization": "Bearer " + ha_token(), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def qr_lesen(data_url):
    """QR-Code aus einem Foto lesen (zbarimg), für Geräte ohne https-Kamera."""
    import base64, shutil, subprocess, tempfile
    if not shutil.which("zbarimg"):
        return {"ok": False, "error": "QR-Leser fehlt am Server – bitte App aktualisieren"}
    try:
        raw = base64.b64decode(data_url.split(",", 1)[-1])
    except Exception:
        return {"ok": False, "error": "Bild unlesbar"}
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
        f.write(raw)
        path = f.name
    try:
        out = subprocess.run(["zbarimg", "--raw", "-q", path], capture_output=True, text=True, timeout=25).stdout
    except (OSError, subprocess.SubprocessError):
        out = ""
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    hits = [z.strip() for z in out.splitlines() if z.strip() and not z.startswith("_R1")]
    if not hits:
        return {"ok": False, "error": "Kein QR-Code erkannt. Bitte näher ran und scharf fotografieren."}
    return {"ok": True, "text": hits[0]}


def ki_entity():
    """KI von Home Assistant (AI Task, z. B. Google Gemini) – wie bei der Inventar-App."""
    if not OPT["ki_erkennung"] or not ha_token():
        return None
    if OPT["ki_entity"]:
        return OPT["ki_entity"]
    if time.time() - _KI_CACHE["t"] < 300:
        return _KI_CACHE["ent"]
    ent = None
    try:
        ids = [x["entity_id"] for x in ha_request("GET", "/states")
               if x["entity_id"].startswith("ai_task.") and x.get("state") != "unavailable"]
        ent = ids[0] if ids else None
    except Exception as e:
        log(f"KI-Suche fehlgeschlagen: {e}")
    _KI_CACHE.update(t=time.time(), ent=ent)
    return ent


def ki_available():
    return bool(OPT["gemini_api_key"]) or bool(ki_entity())


def ha_ai_task(mime, raw, prompt):
    ent = ki_entity()
    if not ent:
        raise RuntimeError("Keine KI in Home Assistant gefunden (AI Task, z. B. Google Gemini einrichten).")
    os.makedirs(os.path.join(MEDIA_DIR, "ff_pruefkartei"), exist_ok=True)
    name = "scan_%d.jpg" % int(time.time() * 1000)
    ziel = os.path.join(MEDIA_DIR, "ff_pruefkartei", name)
    try:
        with open(ziel, "wb") as f:
            f.write(raw)
        try:
            res = ha_request("POST", "/services/ai_task/generate_data?return_response", {
                "entity_id": ent, "task_name": "Feuerwehrgerät erkennen", "instructions": prompt,
                "attachments": [{"media_content_id": "media-source://media_source/local/ff_pruefkartei/" + name,
                                 "media_content_type": mime}]}, timeout=120)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"KI meldet Fehler {e.code}: {e.read().decode('utf-8', 'replace')[:200]}")
        data = (res.get("service_response") or res).get("data")
        if isinstance(data, str):
            mm = re.search(r"\{.*\}", data, re.S)
            data = json.loads(mm.group(0)) if mm else None
        if not isinstance(data, dict):
            raise RuntimeError("Antwort der KI konnte nicht gelesen werden.")
        return data
    finally:
        try:
            os.remove(ziel)
        except OSError:
            pass


def ki_fragen(image_data_url, prompt):
    """Schickt Foto und Auftrag an die KI (Gemini-Schlüssel oder Home Assistant) und liefert die JSON-Antwort."""
    key = OPT["gemini_api_key"]
    if not key and not ki_entity():
        raise RuntimeError("Keine KI verfügbar: in Home Assistant eine KI (AI Task, z. B. Google Gemini) einrichten oder einen Gemini-Schlüssel in den Einstellungen eintragen.")
    m = re.match(r"data:(image/[a-z+.-]+);base64,(.*)$", image_data_url or "", re.S)
    if not m:
        raise RuntimeError("Kein gültiges Foto übermittelt.")
    mime, b64 = m.group(1), m.group(2)
    if not key:
        return ha_ai_task(mime, base64.b64decode(b64), prompt)
    body = {
        "contents": [{"parts": [{"text": prompt}, {"inline_data": {"mime_type": mime, "data": b64}}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
    }
    req = urllib.request.Request(
        GEMINI_URL.format(model=OPT["gemini_model"]),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            res = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"Gemini meldet Fehler {e.code}: {detail}")
    except Exception as e:
        raise RuntimeError(f"Gemini nicht erreichbar: {e}")
    try:
        text = res["candidates"][0]["content"]["parts"][0]["text"]
        text = re.sub(r"^```(json)?|```$", "", text.strip()).strip()
        out = json.loads(text)
    except Exception:
        out = None
    if not isinstance(out, dict):
        raise RuntimeError("Antwort der KI konnte nicht gelesen werden.")
    return out


def gemini_recognize(image_data_url, categories):
    prompt = (
        "Du hilfst einer österreichischen Freiwilligen Feuerwehr bei der Geräteprüfung. "
        "Auf dem Foto ist ein Feuerwehrgerät, sein Typenschild oder ein ausgefülltes Prüfkarteiblatt aus Papier (Formular des ÖBFV). "
        "1) Wähle aus dieser Liste das passende Prüfkarteiblatt (genau so geschrieben, wie es in der Liste steht), "
        "oder lass das Feld leer, wenn keines passt:\n- " + "\n- ".join(categories) + "\n"
        "2) Lies vom Typenschild, Etikett oder Papierblatt nur ab, was wirklich lesbar ist: Hersteller, Bezeichnung/Typ, "
        "Seriennummer, Herstellungsjahr bzw. Herstellungsdatum, Ablauf-/Ausscheidedatum, Inventarnummer. "
        "Nichts erfinden oder schätzen – nicht Lesbares bleibt ein leerer Text. "
        "3) papierblatt ist \"ja\", wenn das Foto ein Prüfkarteiblatt aus Papier zeigt, sonst \"nein\". "
        "Antworte nur mit JSON: {\"papierblatt\":\"ja|nein\",\"kategorie\":\"\",\"hersteller\":\"\",\"bezeichnung\":\"\",\"seriennummer\":\"\","
        "\"herstellungsjahr\":\"\",\"ausscheiden\":\"\",\"inventarnummer\":\"\",\"sicherheit\":\"hoch|mittel|niedrig\",\"hinweis\":\"\"}"
    )
    out = ki_fragen(image_data_url, prompt)
    if out.get("kategorie") not in categories:
        out["kategorie"] = ""
    return {k: str(out.get(k) or "") for k in
            ("papierblatt", "kategorie", "hersteller", "bezeichnung", "seriennummer", "herstellungsjahr", "ausscheiden",
             "inventarnummer", "sicherheit", "hinweis")}


def schild_lesen(image_data_url, art="name"):
    """Liest am Helm den Namen (Pickerl oder Namensschild) oder das Typenschild innen."""
    if art == "typ":
        out = ki_fragen(image_data_url, (
            "Auf dem Foto ist das Typenschild innen in einem Feuerwehrhelm. Lies nur ab, was wirklich dort steht: "
            "hersteller (Markenname), type (Modellbezeichnung, z. B. F 210) und jahr (Herstellungsjahr, vierstellig). "
            "Die Nummer einer Norm wie EN 443, die Kopfgröße und die Nummer neben dem CE-Zeichen sind weder Type noch Jahr. "
            "jahr nur angeben, wenn es eindeutig als Jahr oder Datum erkennbar ist, sonst leer lassen. Nichts erfinden. "
            "Antworte nur mit JSON: {\"hersteller\":\"\",\"type\":\"\",\"jahr\":\"\"}"))
        return {k: _kurz(out.get(k), 60) for k in ("hersteller", "type", "jahr")}
    out = ki_fragen(image_data_url, (
        "Auf dem Foto ist ein Feuerwehrhelm mit einem Namenspickerl oder ein Namensschild an einem Garderobenplatz. "
        "Schreib den Namen der Person genau so ab, wie er dort steht (z. B. Muster M.), ohne Dienstgrad. "
        "Herstellernamen und der Name der Feuerwehr zählen nicht. Nichts erfinden oder ergänzen. "
        "Ist kein Name sicher lesbar, bleibt das Feld leer. Antworte nur mit JSON: {\"name\":\"\"}"))
    return {"name": " ".join(_kurz(out.get("name"), 60).split())}


BLATT_KOPF = ("blatt_nr", "bezeichnung", "hersteller", "lieferant", "lagerungsort", "herstellungsjahr", "lfd_nr",
              "inventarnummer", "seriennummer", "ausscheiden", "jahr")
SPALTEN = 7


def _kurz(v, n=200):
    return "" if v is None or isinstance(v, (dict, list)) else str(v).strip()[:n]


def blatt_lesen(image_data_url, kategorie, punkte, felder, namen):
    """Liest ein ausgefülltes Prüfkarteiblatt aus Papier samt allen Prüfungen aus."""
    punkte = [_kurz(p) for p in punkte or []][:60]
    felder = [_kurz(p) for p in felder or []][:12]
    namen = [_kurz(n, 40) for n in namen or [] if _kurz(n, 40)][:30]
    prompt = (
        "Auf dem Foto ist ein von Hand ausgefülltes Prüfkarteiblatt einer österreichischen Feuerwehr (Art: " + _kurz(kategorie) + "). "
        "Schreib genau ab, was dort steht. Nichts erfinden, nichts ergänzen: Leere Felder bleiben ein leerer Text. "
        "Durchgestrichenes zählt nicht. Ist etwas schwer lesbar, gib deine beste Lesung an und beschreibe es kurz in \"unsicher\".\n"
        "KOPF: blatt_nr, bezeichnung (Gerätebezeichnung neben dem Wort Prüfkarteiblatt), hersteller, lieferant, lagerungsort, "
        "herstellungsjahr, lfd_nr, inventarnummer, seriennummer, ausscheiden (längstens auszuscheiden), jahr.\n"
        "PRÜFUNGEN: Die Tabelle hat bis zu 7 Spalten von links nach rechts. Gib jede Spalte an, in der etwas steht, mit ihrer Position (spalte 1 bis 7). "
        "datum als TT.MM.JJJJ (zweistellige Jahre ergänzen; steht nur Monat und Jahr da, dann MM/JJJJ), befund wie geschrieben, "
        "pruefer ist der Name in der Zeile Name Geräteprüfer. "
        "unterschrift_pruefer und unterschrift_kommandant sind \"ja\", wenn dort unterschrieben ist, sonst \"nein\".\n"
        "punkte: für jede Zeile dieser Liste der Eintrag in der Spalte, Schlüssel ist die Nummer:\n"
        + "\n".join(f"{i}: {p or '(Leerzeile, handschriftlich ergänzt)'}" for i, p in enumerate(punkte, 1)) + "\n"
        "Erlaubte Einträge: \"ok\" bei Haken oder i.O., \"mangel\" bei n.i.O., Kreuz als Mangel oder beschriebenem Mangel, \"entfaellt\" bei einem Strich, "
        "\"\" wenn das Feld leer ist, sonst der geschriebene Text (z. B. ein Datum). Verfolge jede Zeile genau waagrecht, das Blatt kann schräg fotografiert sein.\n"
        + ("felder: diese Zeilen haben je Spalte einen eigenen Text, Schlüssel ist die Nummer:\n"
           + "\n".join(f"{i}: {p}" for i, p in enumerate(felder, 1)) + "\n" if felder else "")
        + ("Diese Namen kommen bei der Feuerwehr vor. Nimm einen davon nur, wenn er zur Handschrift passt: " + ", ".join(namen) + "\n" if namen else "")
        + "Antworte nur mit JSON: {" + ",".join(f'"{k}":""' for k in BLATT_KOPF)
        + ',"pruefungen":[{"spalte":1,"datum":"","befund":"","pruefer":"","unterschrift_pruefer":"ja|nein","unterschrift_kommandant":"ja|nein",'
        + '"punkte":{"1":"ok"},"felder":{}}],"unsicher":[""]}'
    )
    out = ki_fragen(image_data_url, prompt)
    res = {k: _kurz(out.get(k)) for k in BLATT_KOPF}
    laeufe = {}
    for n, p in enumerate(out.get("pruefungen") if isinstance(out.get("pruefungen"), list) else [], 1):
        if not isinstance(p, dict):
            continue
        try:
            sp = int(p.get("spalte") or n)
        except (TypeError, ValueError):
            sp = n
        if not 1 <= sp <= SPALTEN or sp in laeufe:
            continue
        pk = p.get("punkte") if isinstance(p.get("punkte"), dict) else {}
        fe = p.get("felder") if isinstance(p.get("felder"), dict) else {}
        laeufe[sp] = {
            "spalte": sp, "datum": _kurz(p.get("datum"), 20), "befund": _kurz(p.get("befund")), "pruefer": _kurz(p.get("pruefer"), 60),
            "unterschrift_pruefer": _kurz(p.get("unterschrift_pruefer"), 5), "unterschrift_kommandant": _kurz(p.get("unterschrift_kommandant"), 5),
            "punkte": [_kurz(pk.get(str(i))) for i in range(1, len(punkte) + 1)],
            "felder": [_kurz(fe.get(str(i))) for i in range(1, len(felder) + 1)]}
    res["pruefungen"] = [laeufe[k] for k in sorted(laeufe)]
    u = out.get("unsicher")
    res["unsicher"] = [_kurz(x) for x in (u if isinstance(u, list) else [u]) if _kurz(x)][:12]
    return res


# ---------------------------------------------------------------- HTTP
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".png": "image/png",
         ".svg": "image/svg+xml", ".ico": "image/x-icon", ".woff": "font/woff", ".json": "application/json", ".webmanifest": "application/manifest+json"}


class Handler(BaseHTTPRequestHandler):
    server_version = "FFNeukirchen"
    sys_version = ""
    netz = False
    timeout = 60

    def log_message(self, fmt, *args):
        if not any(x in str(args[0] if args else "") for x in ("/api/rev", "/api/schank")):
            log("%s%s %s" % ("Internet " if self.netz else "", self._ip(), re.sub(r"([?&]key=)[^&\s]+", r"\1***", fmt % args)))

    def _ip(self):
        if self.netz:  # die letzte Adresse trägt der eigene Weiterleiter ein
            h = getattr(self, "headers", None)
            x = (h.get("X-Forwarded-For") if h else "") or ""
            return x.split(",")[-1].strip()[:60] or "unbekannt"
        return self.client_address[0]

    def _wer(self, neu_ok=False):
        return auth.user_for(DB["state"], self.headers.get("X-FF-Token") or "", self.netz, neu_ok)

    def _fernseher(self, q):
        """Fernseher-Ansicht im eigenen Netz: ohne Anmeldung, dafür gekürzt."""
        ref = urlparse(self.headers.get("Referer") or "")
        return not self.netz and ("tv" in q or ref.path.rstrip("/").endswith("/tv") or "tv" in parse_qs(ref.query, keep_blank_values=True))

    def _send(self, code, obj=None, raw=None, ctype="application/json; charset=utf-8"):
        data = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.netz:
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.end_headers()
        self.wfile.write(data)

    def _route(self):
        p = urlparse(self.path)
        path = p.path
        i = path.rfind("/api/")
        return (path[i:] if i >= 0 else path), parse_qs(p.query, keep_blank_values=True)

    def _authorized(self, q):
        if self.netz or not OPT["zugangscode"]:  # im Internet zählt nur die Anmeldung mit Name und PIN
            return True
        if self.client_address[0] == INGRESS_IP:  # über Home Assistant angemeldet
            return True
        k = self.headers.get("X-FF-Key") or (q.get("key") or [""])[0]
        return hmac.compare_digest(str(k).encode("utf-8"), OPT["zugangscode"].encode("utf-8"))

    def _body(self, grenze=MAX_BODY):
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 <= n <= grenze:
            raise ValueError("zu groß")
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

    def do_GET(self):
        path, q = self._route()
        if path == "/api/info" and self.netz:
            return self._send(200, {"server": True, "netz": True, "ai": ki_available(), "lage": True, "keyRequired": False})
        if path == "/api/info":
            return self._send(200, {"server": True, "version": VERSION, "ai": ki_available(), "lage": True,
                                    "blaulicht": bool(OPT["bl_kunde"]), "kalender": bool(OPT["kalender_url"]),
                                    "keyRequired": bool(OPT["zugangscode"]) and self.client_address[0] != INGRESS_IP})
        if path.startswith("/api/"):
            if not self._authorized(q):
                return self._send(401, {"error": "Zugangscode falsch oder fehlt"})
            with LOCK:
                uid, user = self._wer()
                if path == "/api/rev":
                    r = {"rev": DB["rev"]}
                    if user and "tv" not in q:  # nur Angemeldete sehen, wer da ist; Fernseher zählen nicht
                        online.melden(self.headers.get("X-FF-Token"), uid)
                        r["v"] = VERSION
                        if user.get("rolle") != "bestellen":
                            r["online"] = online.liste(DB["state"].get("users"))
                    return self._send(200, r)
                if path == "/api/state":
                    if user:
                        return self._send(200, {"rev": DB["rev"], "state": auth.fuer(DB["state"], uid, user), "klein": user.get("rolle") == "bestellen"})
                    if DB["state"] is not None and self._fernseher(q):
                        return self._send(200, {"rev": DB["rev"], "state": kiosk.gekuerzt(DB["state"], True)})
                    return self._send(200, {"rev": DB["rev"], "state": None, "leer": DB["state"] is None and not self.netz,
                                            "anmeldung": auth.anmeldeliste(DB["state"], self.netz)})
                if self.netz and (not user or user.get("rolle") == "bestellen"):
                    return self._send(403, {"error": "Bitte neu anmelden", "login": not user})
                st = json.loads(json.dumps(DB["state"] or {}))  # Kopie, Netzabfragen ohne Sperre
            if path == "/api/lage":
                return self._send(200, lage.lage(st, OPT))
            if path == "/api/geocode":
                qq = (q.get("q") or [""])[0].strip()
                if not qq:
                    return self._send(400, {"error": "Suchbegriff fehlt"})
                try:
                    s = st.get("settings") or {}
                    return self._send(200, {"ok": True, "treffer": lage.geocode(qq, s.get("lat"), s.get("lon"))})
                except Exception as e:
                    return self._send(200, {"ok": False, "error": str(e)})
            return self._send(404, {"error": "unbekannt"})
        # statische Dateien
        name = path.rsplit("/", 1)[-1] or "index.html"
        if name in ("", "tv"):
            name = "index.html"
        fp = os.path.join(WWW_DIR, os.path.basename(name))
        if not os.path.isfile(fp):
            fp = os.path.join(WWW_DIR, "index.html")
        with open(fp, "rb") as f:
            raw = f.read()
        return self._send(200, raw=raw, ctype=TYPES.get(os.path.splitext(fp)[1], "application/octet-stream"))

    def do_POST(self):
        path, q = self._route()
        if not self._authorized(q):
            return self._send(401, {"error": "Zugangscode falsch oder fehlt"})
        if self.netz:  # erst prüfen, dann lesen: Unbekannte können nichts Großes schicken
            if path in NETZ_GESPERRT:
                return self._send(403, {"error": "Das geht nur im eigenen Netz, nicht übers Internet"})
            with LOCK:
                uid, user = self._wer()
            if not user and path not in ("/api/login", "/api/abmelden"):
                return self._send(403, {"error": "Bitte neu anmelden", "login": True})
        try:
            body = self._body(8192 if path in ("/api/login", "/api/abmelden", "/api/setpin") else MAX_BODY)
            if not isinstance(body, dict):
                raise ValueError("Format")
        except Exception as e:
            self.close_connection = True
            return self._send(400, {"error": f"Ungültige Anfrage: {e}"})
        token = self.headers.get("X-FF-Token") or ""
        if path == "/api/login":
            with LOCK:
                tok, uid, err, neu = auth.login(DB["state"], str(body.get("id") or ""), str(body.get("pin") or ""),
                                                self.netz, str(body.get("name") or ""), self._ip())
            if not tok:
                log(("Internet: " if self.netz else "") + "Anmeldung abgelehnt von " + self._ip())
                if self.netz:
                    time.sleep(0.5)
                return self._send(200, {"ok": False, "error": err})
            return self._send(200, {"ok": True, "token": tok, "id": uid, "neuePin": neu})
        if path == "/api/abmelden":
            online.abmelden(token)
            auth.abmelden(token)
            return self._send(200, {"ok": True})
        if path == "/api/setpin":
            with LOCK:
                aid, actor = self._wer(neu_ok=True)
                if not actor:
                    return self._send(403, {"error": "Bitte neu anmelden", "login": True})
                ziel = str(body.get("id") or "")
                if ziel != aid and not self._wer()[1]:
                    return self._send(403, {"error": "Bitte zuerst die eigene PIN ändern"})
                err = auth.set_pin(DB["state"], aid, actor, ziel, body.get("pin"), token, self.netz, body.get("alt"))
                return self._send(200, {"ok": not err, "error": err})
        if path == "/api/pinstand":
            with LOCK:
                aid, actor = self._wer()
                if not actor or actor.get("rolle") != "admin":
                    return self._send(403, {"error": "Nur der Administrator", "login": not actor})
                return self._send(200, {"ok": True, "stand": auth.pin_stand(DB["state"])})
        if path == "/api/patch":
            with LOCK:
                if DB["state"] is None:
                    if self.netz or not isinstance(body.get("init"), dict):
                        return self._send(409, {"error": "Server noch leer", "rev": DB["rev"]})
                    DB["state"] = body["init"]
                    auth.migrate(DB["state"])
                    DB["rev"] += 1
                    save_db()
                    return self._send(200, {"rev": DB["rev"], "state": auth.public(DB["state"]), "renamed": {}})
                uid, user = self._wer()
                patches = body.get("patches") or []
                if not user:
                    return self._send(403, {"error": "Bitte neu anmelden", "login": True, "rev": DB["rev"]})
                if user.get("rolle") == "bestellen":
                    return self._send(403, {"error": "Keine Berechtigung"})
                patches, rejected = auth.filter_patches(DB["state"], user, patches, self.netz)
                vorher = copy.deepcopy(DB["state"])
                renamed = apply_patches(DB["state"], patches)
                if any(p.get("k") == "top" and p.get("key") == "users" for p in patches):
                    auth.migrate(DB["state"])
                if DB["state"] != vorher:  # ohne echte Änderung kein neuer Stand und kein Schreiben
                    DB["rev"] += 1
                    save_db()
                return self._send(200, {"rev": DB["rev"], "state": auth.public(DB["state"]), "renamed": renamed, "abgelehnt": rejected})
        if path == "/api/restore":
            st = body.get("state")
            if not isinstance(st, dict):
                return self._send(400, {"error": "kein Stand übermittelt"})
            with LOCK:
                uid, user = self._wer()
                if not user or user.get("rolle") != "admin":
                    return self._send(403, {"error": "Nur der Administrator darf ein Backup einspielen"})
                keep = DB["state"].get("users") if isinstance(DB["state"], dict) else None
                DB["state"] = st
                if keep and not st.get("users"):
                    st["users"] = keep  # Backup ohne Benutzer: bestehende Benutzer behalten
                auth.migrate(DB["state"])
                DB["rev"] += 1
                save_db()
                return self._send(200, {"rev": DB["rev"], "state": auth.public(DB["state"])})
        if path == "/api/kiosk":
            with LOCK:
                aid, actor = self._wer()
            if not actor or actor.get("rolle") != "admin":
                return self._send(403, {"error": "Nur der Administrator verwaltet Kiosk-Freigaben", "login": not actor})
            a = body.get("aktion")
            if a == "neu":
                kiosk.anlegen(body.get("name"), body.get("namen"))
            elif a == "weg":
                kiosk.loeschen(str(body.get("id") or ""))
            return self._send(200, {"ok": True, "links": kiosk.liste(), "port": KIOSK_PORT})
        if path == "/api/wastl":
            with LOCK:
                aid, actor = self._wer()
                s = dict((DB["state"] or {}).get("settings") or {})
            if not actor or actor.get("rolle") != "admin":
                return self._send(403, {"error": "Nur der Administrator verwaltet den Infoscreen", "login": not actor})
            a = body.get("aktion")
            jetzt = lage.now_local()
            if a == "ein":
                if not OPT["zugangscode"]:
                    return self._send(200, {"ok": False, "error": "Bitte zuerst in Home Assistant bei der App einen Zugangscode setzen. Sonst könnte jeder im Netzwerk die Einsätze sehen."})
                wastl.einschalten(True)
            elif a == "aus":
                wastl.einschalten(False)
            elif a == "trennen":
                wastl.trennen()
            elif a == "karte":
                wastl.karte(body.get("an"))
            elif a == "test":
                wastl.test_starten(jetzt)
            if a in ("ein", "pruefen") and OPT["zugangscode"]:
                wastl.abfragen(jetzt, lambda q: lage.geocode(q, s.get("lat"), s.get("lon")), sofort=True)
            return self._send(200, dict(wastl.info(True), ok=True, zugangscode=bool(OPT["zugangscode"])))
        if path == "/api/schank":
            with LOCK:
                uid, user = self._wer()
            if not user:
                return self._send(403, {"error": "Bitte neu anmelden", "login": True})
            if not schank.darf(user) and not schank.nur_bestellen(user):
                return self._send(403, {"error": "Keine Berechtigung für den Ausschank"})
            try:
                return self._send(200, schank.abgleich(uid, user, body))
            except (ValueError, AttributeError) as e:
                return self._send(400, {"error": str(e)})
        if path == "/api/qr":
            with LOCK:
                uid, user = self._wer()
            if not user or user.get("rolle") == "bestellen":
                return self._send(403, {"ok": False, "error": "Bitte neu anmelden", "login": not user})
            return self._send(200, qr_lesen(body.get("bild") or ""))
        if path in ("/api/erkennen", "/api/blattlesen", "/api/helmschild"):
            with LOCK:
                uid, user = self._wer()
            if not user or user.get("rolle") in ("lesen", "bestellen"):
                return self._send(403, {"error": "Keine Berechtigung", "login": not user})
            try:
                if path == "/api/blattlesen":
                    res = blatt_lesen(body.get("image"), body.get("kategorie"), body.get("punkte"), body.get("felder"), body.get("namen"))
                    return self._send(200, {"ok": True, "result": res})
                if path == "/api/helmschild":
                    return self._send(200, {"ok": True, "result": schild_lesen(body.get("image"), body.get("art"))})
                res = gemini_recognize(body.get("image"), [str(c) for c in body.get("categories") or []])
                return self._send(200, {"ok": True, "result": res})
            except Exception as e:
                return self._send(200, {"ok": False, "error": str(e)})
        return self._send(404, {"error": "unbekannt"})


class NetzHandler(Handler):
    """Eingang fürs Internet: Name und PIN statt Namensliste, längere Sperren, keine Verwaltung."""
    netz = True
    timeout = 30


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    load_db()
    auth.init(DATA_DIR)
    if DB["state"] is not None and auth.migrate(DB["state"]):
        save_db()
        log("Benutzer eingerichtet / PINs aus dem Datenstand übernommen")
    log(f"FF Neukirchen {VERSION} läuft auf Port {PORT}")
    if not OPT["zugangscode"]:
        log("ACHTUNG: Kein Zugangscode gesetzt – jeder im Netzwerk kann die Daten sehen.")
    log("blaulichtSMS: " + ("eingerichtet" if OPT["bl_kunde"] else "nicht eingerichtet") + " · Kalender: " + ("ja" if OPT["kalender_url"] else "nein"))
    log("KI-Erkennung: " + ("Gemini-Schlüssel (" + OPT["gemini_model"] + ")" if OPT["gemini_api_key"] else ("Home-Assistant-KI: " + str(ki_entity()) if ki_entity() else "aus – keine KI gefunden")))
    kiosk.init(DATA_DIR)
    wastl.init(DATA_DIR)
    online.init(DATA_DIR)
    schank.init(DATA_DIR, backup_dir(), log)
    log("WASTL-Infoscreen: " + ("eingeschaltet" if wastl.S["aktiv"] else "ausgeschaltet"))
    kh = kiosk.make_handler({"db": DB, "lock": LOCK, "www_dir": WWW_DIR, "version": VERSION, "lage": lage.lage, "opt": OPT})
    threading.Thread(target=ThreadingHTTPServer(("0.0.0.0", KIOSK_PORT), kh).serve_forever, daemon=True).start()
    log(f"Kiosk-Freigaben (nur Fernseher-Ansicht) auf Port {KIOSK_PORT}: {len(kiosk.K['links'])} Links")
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", NETZ_PORT), NetzHandler).serve_forever, daemon=True).start()
    log("Internet-Eingang: vorbereitet, von außen noch nicht erreichbar")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
