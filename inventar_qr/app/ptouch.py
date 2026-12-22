"""Brother P-touch (PT-P710BT, PT-P750W, PT-P700, PT-E550W) per USB.

Raster-Protokoll nach Brother "Raster Command Reference PT-E550W/P750W/P710BT".
Druckkopf: 128 Punkte, 180 dpi. Das Bild wird quer zum Band aufgebaut:
Bildhoehe = bedruckbare Punkte des Bandes, Bildbreite = Etikettlaenge.
"""
import time

VENDOR = 0x04F9
MODELLE = {0x20AF: "PT-P710BT", 0x2062: "PT-P750W", 0x2061: "PT-P700", 0x2060: "PT-E550W",
           0x2073: "PT-D800W", 0x20E0: "PT-D410", 0x20DF: "PT-D610BT"}
KOPF = 128
# Bandbreite (mm) -> bedruckbare Punkte
BAND_PUNKTE = {4: 24, 6: 32, 9: 50, 12: 70, 18: 112, 24: 128}
FEHLER1 = {0x01: "Kein Band eingelegt", 0x04: "Band ist zu Ende", 0x08: "Schneidmesser blockiert",
           0x10: "Akku leer", 0x20: "Drucker beschaeftigt", 0x40: "Drucker ist aus", 0x80: "Zu heiss"}
FEHLER2 = {0x01: "Falsches Band", 0x10: "Abdeckung offen", 0x20: "Ueberhitzt"}


class DruckerFehler(RuntimeError):
    pass


def _geraet():
    try:
        import usb.core
        import usb.util
    except ImportError as e:
        raise DruckerFehler("USB-Bibliothek fehlt – bitte App aktualisieren.") from e
    try:
        dev = usb.core.find(idVendor=VENDOR, custom_match=lambda d: d.idProduct in MODELLE)
    except usb.core.NoBackendError as e:
        raise DruckerFehler("USB-Treiber (libusb) fehlt – bitte App aktualisieren.") from e
    if dev is None:
        raise DruckerFehler("Kein Brother-P-touch per USB gefunden. Kabel am Lenovo anstecken, "
                            "Drucker einschalten und kurz warten.")
    try:
        if dev.is_kernel_driver_active(0):
            dev.detach_kernel_driver(0)
    except Exception:
        pass
    try:
        dev.set_configuration()
    except Exception:
        pass  # schon konfiguriert
    cfg = dev.get_active_configuration()
    intf = cfg[(0, 0)]
    ep_out = usb.util.find_descriptor(intf, custom_match=lambda e: usb.util.endpoint_direction(
        e.bEndpointAddress) == usb.util.ENDPOINT_OUT)
    ep_in = usb.util.find_descriptor(intf, custom_match=lambda e: usb.util.endpoint_direction(
        e.bEndpointAddress) == usb.util.ENDPOINT_IN)
    if ep_out is None or ep_in is None:
        raise DruckerFehler("Drucker gefunden, aber keine USB-Verbindung moeglich.")
    return dev, ep_out, ep_in


def _status_lesen(ep_out, ep_in):
    ep_out.write(b"\x1b\x69\x53")
    for _ in range(20):
        try:
            d = bytes(ep_in.read(32, timeout=500))
        except Exception:
            d = b""
        if len(d) == 32 and d[0] == 0x80:
            return d
        time.sleep(0.1)
    raise DruckerFehler("Drucker antwortet nicht. Bitte aus- und wieder einschalten.")


def _status_auswerten(d):
    fehler = [t for b, t in FEHLER1.items() if d[8] & b] + [t for b, t in FEHLER2.items() if d[9] & b]
    return {"band_mm": d[10], "band_typ": d[11], "fehler": fehler,
            "modell": MODELLE.get(0, ""), "status_typ": d[18]}


def status():
    """Fuer die Anzeige: Modell, Band, Fehler."""
    dev, ep_out, ep_in = _geraet()
    import usb.util
    try:
        ep_out.write(b"\x00" * 100 + b"\x1b\x40")
        s = _status_auswerten(_status_lesen(ep_out, ep_in))
        s["modell"] = MODELLE.get(dev.idProduct, "P-touch")
        return s
    finally:
        usb.util.dispose_resources(dev)


def band_punkte(mm):
    return BAND_PUNKTE.get(int(mm or 12), 70)


def rasterzeilen(img):
    """Bild (Hoehe = bedruckbare Punkte) -> Liste von 16-Byte-Rasterzeilen, eine pro Bildspalte."""
    bw = img.convert("1")
    w, h = bw.size
    px = bw.load()
    offset = KOPF // 2 - h // 2
    zeilen = []
    for x in range(w):
        z = bytearray(16)
        for i in range(h):
            if px[x, h - 1 - i] == 0:  # schwarz
                p = offset + i
                if 0 <= p < KOPF:
                    z[15 - p // 8] |= 1 << (p % 8)
        zeilen.append(bytes(z))
    return zeilen


def befehle(img, band_mm, abschneiden=True):
    """Kompletter Druckauftrag als Bytes (auch ohne Drucker pruefbar)."""
    zeilen = rasterzeilen(img)
    n = len(zeilen)
    out = bytearray()
    out += b"\x00" * 100 + b"\x1b\x40"            # Ungueltig machen + Initialisieren
    out += b"\x1b\x69\x61\x01"                     # Raster-Modus
    out += b"\x1b\x69\x7a" + bytes([0x84, 0x00, band_mm & 0xFF, 0x00]) + n.to_bytes(4, "little") + b"\x00\x00"
    out += b"\x1b\x69\x4d" + bytes([0x40 if abschneiden else 0x00])   # automatisch schneiden
    out += b"\x1b\x69\x41\x01"                     # nach jedem Etikett
    out += b"\x1b\x69\x4b\x08"                     # keine Kettendruck-Verzoegerung
    out += b"\x1b\x69\x64\x0e\x00"                 # Rand 14 Punkte (2 mm)
    out += b"\x4d\x02"                             # TIFF/PackBits
    for z in zeilen:
        if not any(z):
            out += b"\x5a"
        else:  # ein einziger Literal-Block: Laenge-1, dann 16 Bytes
            out += b"\x47" + (len(z) + 1).to_bytes(2, "little") + bytes([len(z) - 1]) + z
    out += b"\x1a"                                 # drucken und auswerfen
    return bytes(out)


def drucken(img_fn):
    """img_fn(band_mm, punkte) liefert das Etikettbild. Band wird automatisch erkannt."""
    dev, ep_out, ep_in = _geraet()
    import usb.util
    try:
        ep_out.write(b"\x00" * 100 + b"\x1b\x40")
        s = _status_auswerten(_status_lesen(ep_out, ep_in))
        if s["fehler"]:
            raise DruckerFehler(", ".join(s["fehler"]))
        mm = s["band_mm"] or 12
        if mm not in BAND_PUNKTE:
            raise DruckerFehler(f"Unbekannte Bandbreite {mm} mm")
        img = img_fn(mm, BAND_PUNKTE[mm])
        daten = befehle(img, mm)
        for i in range(0, len(daten), 4096):
            ep_out.write(daten[i:i + 4096], timeout=5000)
        # auf Fertig-Meldung warten (Statustyp 0x01 = Druck fertig)
        ende = time.time() + 25
        while time.time() < ende:
            try:
                d = bytes(ep_in.read(32, timeout=1000))
            except Exception:
                continue
            if len(d) == 32 and d[0] == 0x80:
                if d[8] or d[9]:
                    raise DruckerFehler(", ".join(_status_auswerten(d)["fehler"]) or "Druckfehler")
                if d[18] == 0x01:
                    break
        return {"band_mm": mm, "laenge_mm": round(img.size[0] / 180 * 25.4 + 4, 1),
                "modell": MODELLE.get(dev.idProduct, "P-touch")}
    finally:
        usb.util.dispose_resources(dev)
