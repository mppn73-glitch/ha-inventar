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
DATA = {"dir": "/data", "pins": {}, "tokens": {}, "stark": {}}
TAGE = 30        # Anmeldung läuft ab, wenn sie so lange nicht benutzt wurde
TAGE_NETZ = 14   # dasselbe für Anmeldungen aus dem Internet
PIN_MIN, PIN_MAX = 6, 12
NETZ_FEHLER = "Name oder PIN falsch. Übers Internet geht es nur mit einer PIN ab 6 Ziffern."
NETZ_SPERRE = "Zu viele Fehlversuche. Bitte später nochmal versuchen."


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
    DATA["stark"] = _load("pins_stark.json")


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
    # Ohne PIN kann sich niemand anmelden. Nur wenn sonst kein Administrator hineinkäme (neue Installation,
    # fremdes Backup), gilt einmalig 000 und muss beim ersten Anmelden geändert werden.
    admins = [i for i, u in users.items() if isinstance(u, dict) and u.get("rolle") == "admin" and u.get("aktiv") is not False]
    if admins and not any(i in DATA["pins"] for i in admins):
        for i in admins:
            DATA["pins"][i] = pin_hash(i, "000")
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


def anmeldeliste(state, netz=False):
    """Was ein Gerät vor der Anmeldung bekommt: Name der Feuerwehr und wer sich anmelden kann. Im Internet auch das nicht."""
    st = state if isinstance(state, dict) else {}
    out = {"ffName": (st.get("settings") or {}).get("ffName") or "", "users": {}}
    if not netz:
        out["users"] = {k: {"name": u.get("name"), "rolle": u.get("rolle"), "kats": [], "aktiv": True}
                        for k, u in (st.get("users") or {}).items() if isinstance(u, dict) and u.get("aktiv") is not False}
    return out


def fuer(state, uid, user):
    """Stand für einen angemeldeten Benutzer. Wer nur bestellt, bekommt keine Prüfkartei."""
    if (user or {}).get("rolle") != "bestellen":
        return public(state)
    return {"version": state.get("version"), "settings": {"ffName": (state.get("settings") or {}).get("ffName")},
            "users": {uid: {k: v for k, v in user.items() if k != "pinHash"}}}


def _norm(name):
    return " ".join(str(name or "").split()).casefold()[:80]


def _gesperrt(key, now):
    f = _FAILS.get(key)
    return bool(f) and now < f[1]


def _fehlversuch(key, now, netz, ab):
    """Im eigenen Netz nach 5 Fehlern 1 Minute Pause. Im Internet ab `ab` Fehlern 15 Minuten, dann jedes Mal doppelt, höchstens 24 Stunden."""
    if len(_FAILS) > 5000:
        for k in sorted(_FAILS, key=lambda k: _FAILS[k][2])[:2500]:
            _FAILS.pop(k, None)
    n, _, zuletzt = _FAILS.get(key, (0, 0, 0))
    if now - zuletzt > (172800 if netz else 600):
        n = 0
    n += 1
    if netz:
        bis = now + min(86400, 900 * 2 ** min(n - ab, 10)) if n >= ab else 0
    else:
        bis = now + 60 if n >= ab else 0
    _FAILS[key] = (n, bis, now)


def _raeumen(now):
    for t in [t for t, e in DATA["tokens"].items() if _abgelaufen(e, now)]:
        DATA["tokens"].pop(t, None)


def _abgelaufen(ent, now):
    return now - max(ent.get("t", 0), ent.get("z", 0)) > 86400 * (TAGE_NETZ if ent.get("netz") else TAGE)


def login(state, uid, pin, netz=False, name="", ip=""):
    """Liefert (Token, Benutzer-ID, Fehlertext, neue PIN nötig)."""
    users = {k: u for k, u in ((state or {}).get("users") or {}).items() if isinstance(u, dict) and u.get("aktiv") is not False}
    now, pin = time.time(), str(pin)
    if netz:
        n = _norm(name)
        treffer = [k for k, u in users.items() if n and _norm(u.get("name")) == n]
        uid = treffer[0] if len(treffer) == 1 else ""
        keys = [(("netz", n), 5), (("ip", ip), 20)]
        if any(_gesperrt(k, now) for k, _ in keys):
            return None, "", NETZ_SPERRE, False
        # Immer gleich viel rechnen und immer derselbe Text: verrät nicht, ob es den Namen gibt oder die PIN zu kurz ist
        gut = secrets.compare_digest(DATA["pins"].get(uid) or "-", pin_hash(uid, pin)) and bool(DATA["stark"].get(uid))
        if not gut:
            for k, ab in keys:
                _fehlversuch(k, now, True, ab)
            return None, "", NETZ_FEHLER, False
        _FAILS.pop(keys[0][0], None)
    else:
        if uid not in users:
            return None, "", "Unbekannter Benutzer", False
        if _gesperrt(uid, now):
            return None, "", "Zu viele Fehlversuche – bitte 1 Minute warten", False
        if uid not in DATA["pins"]:
            return None, "", "Für dich ist noch keine PIN eingerichtet. Bitte den Administrator fragen.", False
        if not secrets.compare_digest(DATA["pins"][uid], pin_hash(uid, pin)):
            _fehlversuch(uid, now, False, 5)
            return None, "", "Falsche PIN", False
        _FAILS.pop(uid, None)
    neu = default_pin(uid)
    tok = secrets.token_hex(24)
    with _LOCK:
        _raeumen(now)
        DATA["tokens"][tok] = dict({"u": uid, "t": int(now)}, **({"netz": True} if netz else {}), **({"neu": True} if neu else {}))
        if len(DATA["tokens"]) > 500:  # alte Anmeldungen aufräumen
            for k in sorted(DATA["tokens"], key=lambda k: DATA["tokens"][k]["t"])[:100]:
                DATA["tokens"].pop(k, None)
        _save("tokens.json", DATA["tokens"])
    return tok, uid, "", neu


def user_for(state, token, netz=False, neu_ok=False):
    ent = DATA["tokens"].get(token) if token else None
    now = time.time()
    if not ent or _abgelaufen(ent, now) or bool(ent.get("netz")) != netz or (ent.get("neu") and not neu_ok):
        return None, None
    u = ((state or {}).get("users") or {}).get(ent["u"])
    if not isinstance(u, dict) or u.get("aktiv") is False:
        return None, None
    if now - max(ent.get("t", 0), ent.get("z", 0)) > 43200:  # höchstens zweimal am Tag schreiben
        with _LOCK:
            ent["z"] = int(now)
            _save("tokens.json", DATA["tokens"])
    return ent["u"], u


def abmelden(token):
    with _LOCK:
        if DATA["tokens"].pop(token, None):
            _save("tokens.json", DATA["tokens"])


def pin_fehler(pin):
    if not (pin.isascii() and pin.isdigit()) or not PIN_MIN <= len(pin) <= PIN_MAX:
        return "PIN: 6 bis 12 Ziffern"
    if len(set(pin)) < 3 or pin in "012345678901234567890" or pin in "098765432109876543210":
        return "Diese PIN ist zu leicht zu erraten"
    return ""


def set_pin(state, actor_id, actor, uid, pin, token="", netz=False, alt=""):
    pin = str(pin or "")
    if netz and actor_id != uid:
        return "PINs anderer Personen gehen nur im eigenen Netz, nicht übers Internet"
    if actor_id != uid and (actor or {}).get("rolle") != "admin":
        return "Nur der Administrator darf PINs anderer ändern"
    if netz:
        now, key = time.time(), ("alt", uid)
        if _gesperrt(key, now):
            return NETZ_SPERRE
        if not secrets.compare_digest(DATA["pins"].get(uid) or "-", pin_hash(uid, str(alt or ""))):
            _fehlversuch(key, now, True, 5)
            return "Die bisherige PIN stimmt nicht"
    err = pin_fehler(pin)
    if err:
        return err
    # Ein Benutzer, der eben erst angelegt wurde, ist im Stand vielleicht noch nicht da: trotzdem merken
    with _LOCK:
        DATA["pins"][uid] = pin_hash(uid, pin)
        DATA["stark"][uid] = 1
        _save("pins.json", DATA["pins"])
        _save("pins_stark.json", DATA["stark"])
        for t in [t for t, e in DATA["tokens"].items() if e["u"] == uid and t != token]:
            DATA["tokens"].pop(t, None)  # andere Geräte müssen sich mit der neuen PIN anmelden
        if token in DATA["tokens"]:
            DATA["tokens"][token].pop("neu", None)
        _save("tokens.json", DATA["tokens"])
    _FAILS.pop(uid, None)
    return ""


def default_pin(uid):
    return DATA["pins"].get(uid) == pin_hash(uid, "000")


def pin_stand(state):
    """Für den Administrator: wessen PIN fehlt, noch 000 ist, zu kurz fürs Internet ist oder passt."""
    return {k: "fehlt" if k not in DATA["pins"] else "start" if default_pin(k) else "gut" if DATA["stark"].get(k) else "kurz"
            for k in ((state or {}).get("users") or {})}


PRUEFER_TOP = {"termine", "einsatz", "kontroll", "lastBackup", "seedVersion", "version"}


def blatt_ungeprueft(s):
    """True, wenn auf dem Blatt noch keine Prüfung eingetragen ist."""
    if not isinstance(s, dict):
        return True
    if any(any(s.get(k) or []) for k in ("dates", "findings", "names", "sigs", "cmdSigs")):
        return False
    return not any(any(v or []) for v in (s.get("vals") or {}).values())


def filter_patches(state, user, patches, netz=False):
    """Lässt nur die Änderungen durch, die dieser Benutzer machen darf."""
    rolle = (user or {}).get("rolle")
    if netz:  # Benutzer und Rechte nur im eigenen Netz ändern
        n = len(patches)
        patches = [p for p in patches if not (p.get("k") == "top" and p.get("key") == "users")]
        ok, rejected = filter_patches(state, user, patches)
        return ok, rejected + n - len(patches)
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
