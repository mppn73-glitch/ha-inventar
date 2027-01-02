"""Kiosk-Freigaben: eigener Port, der ausschließlich die Fernseher-Ansicht liefert.

Jede Freigabe hat einen eigenen Geheimcode (kiosk.json, nur am Server).
Mit dem Code gibt es nur: die Seite /tv, einen gekürzten Datenstand und die Lagedaten.
Keine Anmeldung, keine Änderungen, kein Inventar, keine Benutzer, keine Bilder außer dem Kopfzeilen-Foto.
"""
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

_LOCK = threading.Lock()
K = {"dir": "/data", "links": {}}

SETTINGS_OK = ("ffName", "ffAddr", "bgImage", "lat", "lon", "ortName", "waldbrandVO", "tvSeiten", "tvSek")
SHEET_DROP = ("sigs", "cmdSigs", "manualName", "manualType", "manualData", "photo", "fotos", "paperPhoto", "sigInfo")


def init(data_dir):
    K["dir"] = data_dir
    try:
        with open(os.path.join(data_dir, "kiosk.json"), encoding="utf-8") as f:
            d = json.load(f)
            K["links"] = d if isinstance(d, dict) else {}
    except Exception:
        K["links"] = {}


def _save():
    p = os.path.join(K["dir"], "kiosk.json")
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(K["links"], f, ensure_ascii=False)
    os.replace(p + ".tmp", p)


def liste():
    return [{"id": v["id"], "name": v["name"], "namen": bool(v.get("namen")), "angelegt": v.get("angelegt"),
             "zuletzt": v.get("zuletzt"), "token": t} for t, v in K["links"].items()]


def anlegen(name, namen):
    t = secrets.token_urlsafe(18)
    with _LOCK:
        K["links"][t] = {"id": secrets.token_hex(4), "name": str(name or "Kiosk")[:60], "namen": bool(namen),
                         "angelegt": time.strftime("%Y-%m-%d %H:%M"), "zuletzt": None}
        _save()
    return t


def loeschen(lid):
    with _LOCK:
        for t, v in list(K["links"].items()):
            if v["id"] == lid:
                del K["links"][t]
        _save()


def gueltig(token):
    v = K["links"].get(token or "")
    if v:
        now = time.strftime("%Y-%m-%d %H:%M")
        if v.get("zuletzt") != now:
            v["zuletzt"] = now
            try:
                with _LOCK:
                    _save()
            except OSError:
                pass
    return v


def gekuerzt(state, namen):
    """Nur, was der Fernseher braucht."""
    st = state or {}
    out = {
        "version": st.get("version"), "categories": st.get("categories"), "hidden": st.get("hidden"),
        "custom": st.get("custom"), "seedVersion": st.get("seedVersion"),
        "settings": {k: v for k, v in (st.get("settings") or {}).items() if k in SETTINGS_OK},
        "inventory": [], "kontroll": [], "users": {}, "standorte": [], "gruppen": [],
    }
    sheets = {}
    for cat, lst in (st.get("sheets") or {}).items():
        sheets[cat] = []
        for s in lst or []:
            s2 = {k: v for k, v in s.items() if k not in SHEET_DROP}
            if isinstance(s2.get("meta"), dict):
                s2["meta"] = {k: v for k, v in s2["meta"].items() if "photo" not in k.lower() and "foto" not in k.lower()}
            if not namen:
                (s2.get("meta") or {}).pop("traeger", None)
                s2["names"] = ["" for _ in (s.get("names") or [])]
                s2["mfix"] = {k: dict(v, von="") for k, v in (s.get("mfix") or {}).items() if isinstance(v, dict)}
            sheets[cat].append(s2)
    out["sheets"] = sheets
    out["termine"] = {k: (v if namen else dict(v, von="")) for k, v in (st.get("termine") or {}).items() if isinstance(v, dict)}
    e = st.get("einsatz")
    out["einsatz"] = (e if namen else dict(e, von="")) if isinstance(e, dict) else None
    return out


def make_handler(core):
    """core: dict mit db, lock, www_dir, version, lage, opt."""

    class KioskHandler(BaseHTTPRequestHandler):
        server_version = "FFKiosk/" + core["version"]

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, obj=None, raw=None, ctype="application/json; charset=utf-8", extra=None):
            data = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Robots-Tag", "noindex")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            return self._send(403, {"error": "Nur ansehen"})

        do_PUT = do_DELETE = do_PATCH = do_POST

        def do_GET(self):
            p = urlparse(self.path)
            q = parse_qs(p.query)
            tok = self.headers.get("X-FF-Key") or (q.get("key") or [""])[0]
            link = gueltig(tok)
            if not link:
                return self._send(403, raw="<h1>Kein gültiger Kiosk-Link</h1>".encode("utf-8"), ctype="text/html; charset=utf-8")
            path = p.path
            if path in ("/", ""):
                return self._send(302, raw=b"", extra={"Location": "/tv?key=" + tok})
            if path == "/tv":
                fp = os.path.join(core["www_dir"], "index.html")
                with open(fp, "rb") as f:
                    return self._send(200, raw=f.read(), ctype="text/html; charset=utf-8")
            if path == "/api/info":
                return self._send(200, {"server": True, "version": core["version"], "ai": False, "lage": True, "kiosk": True})
            if path == "/api/rev":
                return self._send(200, {"rev": core["db"]["rev"]})
            if path == "/api/state":
                with core["lock"]:
                    st = json.loads(json.dumps(core["db"]["state"] or {}))
                    rev = core["db"]["rev"]
                return self._send(200, {"rev": rev, "state": gekuerzt(st, link.get("namen"))})
            if path == "/api/lage":
                with core["lock"]:
                    st = json.loads(json.dumps(core["db"]["state"] or {}))
                d = core["lage"](st, core["opt"])
                # Einsätze vom Infoscreen gehen nie über einen Kiosk-Link hinaus
                d["alarme"] = [a for a in d.get("alarme") or [] if a.get("quelle") != "WASTL"]
                d.pop("wastl", None)
                if not link.get("namen"):
                    for a in d.get("alarme") or []:
                        a["komme"] = [dict(r, name="") for r in a.get("komme") or []]
                        a["kommeNicht"] = [dict(r, name="") for r in a.get("kommeNicht") or []]
                return self._send(200, d)
            return self._send(403, {"error": "Nur die Fernseher-Ansicht ist freigegeben"})

    return KioskHandler
