"""Benutzer, PINs und Berechtigungen der Prüfkartei.

Die PINs liegen nur hier am Server (pins.json, als SHA-256 mit Benutzer-ID),
nie im allgemeinen Datenstand, den alle Geräte bekommen.
"""
import hashlib
import json
import os
import secrets
import threading
import time

ROLLEN = ("admin", "kdt", "pruefer", "lesen", "bestellen")
_LOCK = threading.Lock()
_FAILS = {}
DATA = {"dir": "/data", "pins": {}, "tokens": {}}


def pin_hash(uid, pin):
    return hashlib.sha256(("ffpk:%s:%s" % (uid, pin)).encode("utf-8")).hexdigest()


def _path(name):
    return os.path.join(DATA["dir"], name)


def _load(name):
    try:
        with open(_path(name), encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(name, obj):
    tmp = _path(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, _path(name))


def init(data_dir):
    DATA["dir"] = data_dir
    DATA["pins"] = _load("pins.json")
    DATA["tokens"] = _load("tokens.json")


def migrate(state):
    """Legt die ersten Benutzer an und holt PINs aus dem Datenstand heraus. True = Stand geändert."""
    if not isinstance(state, dict):
        return False
    changed = False
    users = state.get("users")
    if not isinstance(users, dict):
        users = {}
        state["users"] = users
        changed = True
    if not users:
        s = state.get("settings") or {}
        users["u_admin"] = {"name": "Administrator", "rolle": "admin", "kats": [], "aktiv": True}
        users["u_gw"] = {"name": "Gerätewart", "rolle": "pruefer", "kats": [], "aktiv": True}
        with _LOCK:
            DATA["pins"].setdefault("u_admin", pin_hash("u_admin", str(s.get("pinCmd") or "000")))
            DATA["pins"].setdefault("u_gw", pin_hash("u_gw", str(s.get("pinSd") or "000")))
        changed = True
    moved = False
    for uid, u in users.items():
        if isinstance(u, dict) and u.get("pinHash"):
            with _LOCK:
                DATA["pins"].setdefault(uid, u["pinHash"])
            del u["pinHash"]
            changed = moved = True
    for uid in users:
        if uid not in DATA["pins"]:
            DATA["pins"][uid] = pin_hash(uid, "000")
            moved = True
    s = state.get("settings")
    if isinstance(s, dict):
        for k in ("pinCmd", "pinSd"):
            if k in s:
                del s[k]
                changed = True
    if changed or moved:
        with _LOCK:
            _save("pins.json", DATA["pins"])
    return changed


def public(state):
    """Stand für die Geräte: ohne PIN-Daten."""
    if not isinstance(state, dict):
        return state
    out = dict(state)
    if isinstance(state.get("users"), dict):
        out["users"] = {k: {kk: vv for kk, vv in v.items() if kk != "pinHash"} for k, v in state["users"].items() if isinstance(v, dict)}
    s = state.get("settings")
    if isinstance(s, dict) and ("pinCmd" in s or "pinSd" in s):
        out["settings"] = {k: v for k, v in s.items() if k not in ("pinCmd", "pinSd")}
    return out


def login(state, uid, pin):
    users = (state or {}).get("users") or {}
    u = users.get(uid)
    if not isinstance(u, dict) or u.get("aktiv") is False:
        return None, "Unbekannter Benutzer"
    now = time.time()
    f = _FAILS.get(uid, [0, 0])
    if f[0] >= 5 and now - f[1] < 60:
        return None, "Zu viele Fehlversuche – bitte 1 Minute warten"
    if (DATA["pins"].get(uid) or pin_hash(uid, "000")) != pin_hash(uid, str(pin)):
        _FAILS[uid] = [f[0] + 1 if now - f[1] < 600 else 1, now]
        return None, "Falsche PIN"
    _FAILS.pop(uid, None)
    tok = secrets.token_hex(24)
    with _LOCK:
        DATA["tokens"][tok] = {"u": uid, "t": int(now)}
        if len(DATA["tokens"]) > 500:  # alte Anmeldungen aufräumen
            for k in sorted(DATA["tokens"], key=lambda k: DATA["tokens"][k]["t"])[:100]:
                DATA["tokens"].pop(k, None)
        _save("tokens.json", DATA["tokens"])
    return tok, ""


def user_for(state, token):
    if not token:
        return None, None
    ent = DATA["tokens"].get(token)
    if not ent:
        return None, None
    u = ((state or {}).get("users") or {}).get(ent["u"])
    if not isinstance(u, dict) or u.get("aktiv") is False:
        return None, None
    return ent["u"], u


def set_pin(state, actor_id, actor, uid, pin):
    pin = str(pin or "")
    if not pin.isdigit() or not 3 <= len(pin) <= 8:
        return "PIN: 3 bis 8 Ziffern"
    if actor_id != uid and (actor or {}).get("rolle") != "admin":
        return "Nur der Administrator darf PINs anderer ändern"
    if actor_id != uid and uid not in ((state or {}).get("users") or {}):
        # Benutzer wurde eben erst angelegt und ist noch nicht übertragen: trotzdem merken
        pass
    with _LOCK:
        DATA["pins"][uid] = pin_hash(uid, pin)
        _save("pins.json", DATA["pins"])
    return ""


def default_pin(uid):
    return DATA["pins"].get(uid) == pin_hash(uid, "000")


PRUEFER_TOP = {"termine", "einsatz", "kontroll", "lastBackup", "seedVersion", "version"}


def blatt_ungeprueft(s):
    """True, wenn auf dem Blatt noch keine Prüfung eingetragen ist."""
    if not isinstance(s, dict):
        return True
    if any(any(s.get(k) or []) for k in ("dates", "findings", "names", "sigs", "cmdSigs")):
        return False
    return not any(any(v or []) for v in (s.get("vals") or {}).values())


def filter_patches(state, user, patches):
    """Lässt nur die Änderungen durch, die dieser Benutzer machen darf."""
    rolle = (user or {}).get("rolle")
    if rolle == "admin":
        return patches, 0
    if rolle not in ("kdt", "pruefer"):
        return [], len(patches)
    kats = [str(k) for k in (user.get("kats") or [])]
    ok, rejected = [], 0
    for p in patches:
        k = p.get("k")
        if k == "top":
            key = p.get("key")
            if key == "users" or (rolle == "pruefer" and key not in PRUEFER_TOP):
                rejected += 1
                continue
            ok.append(p)
        elif k == "sheet":
            if rolle == "kdt":
                ok.append(p)
                continue
            cat, sid, v = p.get("cat"), p.get("id"), p.get("v")
            if kats and cat not in kats:
                rejected += 1
                continue
            if v is None:  # löschen: ungeprüfte Blätter immer, geprüfte nur mit eigener Erlaubnis
                alle = [(c, s) for c, l in (state.get("sheets") or {}).items() for s in l if s.get("id") == sid]
                if all((not kats or c in kats) and (user.get("loeschen") is True or blatt_ungeprueft(s)) for c, s in alle):
                    ok.append(p)
                else:
                    rejected += 1
                continue
            old = next((s for s in (state.get("sheets") or {}).get(cat, []) if s.get("id") == sid), None)
            v = dict(v)
            v["cmdSigs"] = (old or {}).get("cmdSigs") or [""] * len(v.get("cmdSigs") or [])
            # Vermerke zur Kommandanten-Unterschrift: nur beim neuen Blatt (Papier ausgelesen), später nicht änderbar
            info = v.get("sigInfo") if isinstance(v.get("sigInfo"), dict) else {}
            kdt = ((old.get("sigInfo") or {}).get("k") or {}) if old else {
                n: e for n, e in (info.get("k") or {}).items() if isinstance(e, dict) and e.get("art") == "papier"}
            if "sigInfo" in v or kdt:
                v["sigInfo"] = dict(info, k=kdt)
            q = dict(p, v=v)
            if isinstance(p.get("b"), dict):
                q["b"] = dict(p["b"], cmdSigs=v["cmdSigs"])
                if "sigInfo" in v:
                    q["b"]["sigInfo"] = dict(q["b"].get("sigInfo") or {}, k=kdt)
            ok.append(q)
        elif k == "inv":
            if rolle == "pruefer" and p.get("v") is None:
                rejected += 1
                continue
            ok.append(p)
        else:
            rejected += 1
    return ok, rejected
