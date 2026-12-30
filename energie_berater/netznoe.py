"""Holt die Viertelstundenwerte aus dem Smart-Meter-Portal von Netz NÖ (keine offizielle Schnittstelle, nur lesen).
Ablauf und Datenformat nach den MIT-lizenzierten Projekten phiilu/netz-noe-smartmeter und TheJoeIaut/hass-NetzNOESmartMeter."""
import datetime as dt
import http.cookiejar
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from rechnen import MAX_KWH, Q, lokal, tag_verteilen, tag_viertel

BASIS = os.environ.get("EB_NETZNOE", "https://smartmeter.netz-noe.at/orchestration")
PAUSE = float(os.environ.get("EB_NETZNOE_PAUSE", 1.0))      # Sekunden zwischen zwei Anfragen
ZURUECK, NACHLAUF, JE_LAUF = 370, 10, 400                   # Tage


class Fehler(Exception):
    """Vorübergehend, später noch einmal probieren."""


class Anmeldung(Fehler):
    """Zugangsdaten falsch: nicht von selbst wiederholen, sonst sperrt das Portal das Konto."""


def _tls():
    # Das Portal schickt seit 23.12.2026 sein Zwischenzertifikat nicht mit. Geprüft wird trotzdem voll bis zur Wurzel.
    c = ssl.create_default_context()
    c.load_verify_locations(cafile=os.path.join(os.path.dirname(os.path.abspath(__file__)), "zwischenzertifikat.pem"))
    c.verify_flags &= ~getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
    return c


class _Abgelaufen(Fehler):
    pass


class Portal:
    def __init__(self, benutzer, passwort):
        self._zugang = {"user": benutzer, "pwd": passwort}
        self.raus = []            # Messfehler vom zuletzt geholten Tag: (t, kWh)
        self.summe = False        # zuletzt geholter Tag war nur eine Tagessumme
        self._web = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_tls()),
                                                urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def _ruf(self, pfad, body=None):
        r = urllib.request.Request(f"{BASIS}/{pfad}", data=None if body is None else json.dumps(body).encode(),
                                   headers={"Accept": "application/json, text/plain, */*", "Content-Type": "application/json",
                                            "Origin": "https://smartmeter.netz-noe.at", "Referer": "https://smartmeter.netz-noe.at/"})
        try:
            with self._web.open(r, timeout=60) as a:
                return a.read()
        except urllib.error.HTTPError as e:
            if e.code == 401 and body is not None:
                raise Anmeldung("Netz NÖ nimmt Benutzername oder Passwort nicht an.")
            if e.code == 401:
                raise _Abgelaufen("Netz NÖ hat die Sitzung beendet.")
            if e.code == 429:
                raise Fehler("Netz NÖ bremst gerade, zu viele Anfragen.")
            raise Fehler("Das Portal von Netz NÖ wird gerade gewartet." if e.code == 999 else f"Netz NÖ antwortet mit Fehler {e.code}.")
        except (urllib.error.URLError, OSError):
            raise Fehler("Netz NÖ ist gerade nicht erreichbar.")

    def _json(self, pfad):
        time.sleep(PAUSE)
        try:
            try:
                return json.loads(self._ruf(pfad))
            except _Abgelaufen:           # langes Nachholen: einmal neu anmelden
                self.anmelden()
                return json.loads(self._ruf(pfad))
        except ValueError:
            raise Fehler("Netz NÖ hat unlesbare Daten geschickt.")

    def anmelden(self):
        self._ruf("Authentication/Login", self._zugang)

    def abmelden(self):
        try:
            self._ruf("Authentication/Logout")
        except Fehler:
            pass

    def zaehlpunkte(self):
        d = self._json("User/GetMeteringPointsByBusinesspartnerId?context=2")
        return [str(x["meteringPointId"]) for x in d if isinstance(x, dict) and x.get("meteringPointId")] if isinstance(d, list) else []

    def tag(self, zp, tag, art="einsp"):
        """{t: (kWh, kWh der Energiegemeinschaft oder None)}. Zeiten kommen als UTC und nennen das Ende der Viertelstunde."""
        self.raus, self.summe = [], False
        d = self._json("ConsumptionRecord/Day?" + urllib.parse.urlencode({"meterId": zp, "day": str(tag)}))
        if isinstance(d, list):          # ein Eintrag je Gemeinschaft, die Summe hat ec_id null
            d = next((x for x in d if isinstance(x, dict) and x.get("ec_id") is None), d[0] if d else {})
        if not isinstance(d, dict):
            return {}
        zeiten, werte, eeg = (d.get(k) or [] for k in ("peakDemandTimes", "meteredValues", "selfCoverageValues"))
        aus = {}
        for i, (z, v) in enumerate(zip(zeiten, werte)):
            if z is None or v is None:
                continue
            try:
                ende = dt.datetime.fromisoformat(str(z).replace("Z", "+00:00"))
                v = float(v)
            except ValueError:
                continue
            ende = ende if ende.tzinfo else ende.replace(tzinfo=dt.timezone.utc)
            t = int(ende.timestamp()) - Q
            if t % Q or not v >= 0 or lokal(t).date() != tag:
                continue
            g = eeg[i] if i < len(eeg) else None
            aus[t] = (v, None if g is None else min(max(0.0, float(g)), v))
        ende = tag_viertel(tag)[-1]
        if ende in aus and (len(aus) == 1 or aus[ende][0] > 0 and not any(v for t, (v, _) in aus.items() if t != ende)):
            v, g = aus[ende]              # nur ein Wert um Mitternacht: Tagessumme
            self.summe = True
            teile = tag_verteilen(tag, v, art)
            aus = {t: (x, None if g is None else g * x / v if v else 0.0) for t, x in teile.items()}
        self.raus = [(t, v) for t, (v, _) in aus.items() if v > MAX_KWH]
        return {t: x for t, x in aus.items() if x[0] <= MAX_KWH}


def zuordnen(portal, punkte, heute):
    """Welcher Zählpunkt ist Bezug, welcher Einspeisung? In der Nacht speist die PV nicht ein, das Haus braucht aber immer etwas."""
    aus = {}
    for zp in punkte:
        nacht = tag = n = 0.0
        for i in range(2, 7):
            w = portal.tag(zp, heute - dt.timedelta(days=i))
            nacht += sum(v for t, (v, _) in w.items() if lokal(t).hour < 4 or lokal(t).hour >= 22)
            tag += sum(v for v, _ in w.values())
            n += bool(w)
            if n >= 2 and tag > 0.5:
                break
        if tag <= 0.5:
            continue
        art = "bezug" if nacht > 0.05 else "einsp"
        if art in aus:
            raise Fehler("Im Konto sind mehrere gleiche Zählpunkte. Bitte beide Zählpunkte in der Konfiguration eintragen.")
        aus[art] = zp
    return aus


def tage_offen(da, heute, letzte=NACHLAUF, zurueck=ZURUECK):
    """da: Tage mit vollständigen Werten. Die letzten Tage immer, weil der Gemeinschafts-Anteil später kommt. Neueste zuerst."""
    return [t for i in range(1, zurueck) if (t := heute - dt.timedelta(days=i)) and (i <= letzte or t not in da)][:JE_LAUF]
