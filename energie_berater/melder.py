"""Entscheidet, wann eine Nachricht aufs Handy geht. Bekommt alle paar Sekunden die aktuelle Leistung."""
from collections import deque

from rechnen import Q, komma, lokal

STANDARD = {"geraete": [], "ueberschuss": True, "spitze": True, "ab_kw": 2.0, "grenze_kw": 10.0}


def pruefen(d):
    if not isinstance(d, dict) or not isinstance(d.get("geraete"), list) or len(d["geraete"]) > 20:
        raise ValueError("Eingabe unlesbar")
    if any(not isinstance(g, str) or not g.startswith("mobile_app_") or not g.replace("_", "").isalnum() for g in d["geraete"]):
        raise ValueError("Unbekanntes Handy")
    try:
        ab, gr = (float(str(d[k]).replace(",", ".")) for k in ("ab_kw", "grenze_kw"))
    except (KeyError, ValueError):
        raise ValueError("Bitte beide kW-Felder mit Zahlen ausfüllen.")
    if not 0.5 <= ab <= 30:
        raise ValueError("Überschuss: bitte 0,5 bis 30 kW.")
    if not 2 <= gr <= 50:
        raise ValueError("Spitze: bitte 2 bis 50 kW.")
    return {"geraete": d["geraete"], "ueberschuss": bool(d.get("ueberschuss")), "spitze": bool(d.get("spitze")),
            "ab_kw": round(ab, 1), "grenze_kw": round(gr, 1)}


class Melder:
    def __init__(self, stand=None):
        self.stand = stand or {}          # überlebt einen Neustart: letzte Meldungen
        self.verlauf = deque()            # (t, netz, dauer)
        self.viertel, self.energie, self.gemessen = None, 0.0, 0.0

    def _darf(self, art, t, hoechstens, pause):
        s = self.stand.get(art, {})
        n = s.get("n", 0) if s.get("tag") == str(lokal(t).date()) else 0
        return n < hoechstens and t - s.get("t", 0) >= pause

    def _merken(self, art, t):
        tag, s = str(lokal(t).date()), self.stand.get(art, {})
        self.stand[art] = {"tag": tag, "n": (s.get("n", 0) if s.get("tag") == tag else 0) + 1, "t": t}

    def pruefe(self, von, t, netz, auto, opt, steckt=None):
        """netz in kW, plus = Einspeisung. Liefert (art, titel, text) oder None."""
        if netz is None or not 0 < t - von <= 45:
            self.verlauf.clear()
            self.viertel = None
            return None
        self.verlauf.append((t, netz, t - von))
        while self.verlauf and self.verlauf[0][0] < t - 600:
            self.verlauf.popleft()
        v = int(t // Q * Q)
        if v != self.viertel:
            self.viertel, self.energie, self.gemessen = v, 0.0, 0.0
            von = max(von, v)
        self.energie += max(0.0, -netz) * (t - von)
        self.gemessen += t - von

        def mittel(sek):
            x = [(n, d) for z, n, d in self.verlauf if z > t - sek]
            return sum(n * d for n, d in x) / sum(d for _, d in x)

        # Leistungsspitze: worauf läuft diese Viertelstunde hinaus?
        if opt["spitze"] and t - v >= 120 and self.gemessen >= 0.8 * (t - v):
            jetzt = max(0.0, -mittel(60))
            ende = (self.energie / self.gemessen * (t - v) + jetzt * (v + Q - t)) / Q
            if ende > opt["grenze_kw"] and jetzt > opt["grenze_kw"] and self._darf("spitze", t, 3, 3600):
                self._merken("spitze", t)
                was = f"Das Auto lädt gerade mit {komma(auto)} kW. " if auto and auto >= 1 else ""
                return ("spitze", "Gerade sehr viel Strom aus dem Netz",
                        f"{komma(jetzt)} kW. Diese Viertelstunde kommt so auf {komma(ende)} kW. {was}Wenn es geht, ein großes Gerät ausschalten.")
        # Überschuss: seit 10 Minuten stabil genug übrig
        if opt["ueberschuss"] and 8 <= lokal(t).hour < 18 and self.verlauf[0][0] <= t - 570:
            m = mittel(600)
            if m >= opt["ab_kw"] and min(n for _, n, _ in self.verlauf) >= opt["ab_kw"] / 2 and self._darf("ueberschuss", t, 2, 3 * 3600):
                self._merken("ueberschuss", t)
                return ("ueberschuss", f"{komma(m)} kW Sonnenstrom übrig", ("Bitte das Auto anstecken, dann lädt es mit Sonne." if steckt is False and m >= 1.4 else
                                                                                   "Jetzt Waschmaschine, Trockner oder Geschirrspüler einschalten."))
        return None
