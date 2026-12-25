"""Belege auf einem normalen A4-Netzwerkdrucker ausgeben (Port 9100, PDF-Direktdruck).

Gedacht fuer (laut Datenblatt PDF-faehig): Kyocera TASKalfa 5052ci (PDF Direct Print).
"""
import io
import os
import socket

from PIL import Image, ImageOps

DPI = 250
A4 = (2067, 2923)      # 210 x 297 mm bei 250 dpi
RAND = 98              # 10 mm


class A4Fehler(RuntimeError):
    pass


def als_pdf(pfad):
    """PDF unveraendert, Fotos auf eine A4-Seite eingepasst."""
    if os.path.splitext(pfad)[1].lower() == ".pdf":
        with open(pfad, "rb") as f:
            daten = f.read()
        if b"%PDF" not in daten[:1024]:
            raise A4Fehler("Die gespeicherte Datei ist kein gültiges PDF.")
        return daten
    try:
        img = ImageOps.exif_transpose(Image.open(pfad)).convert("RGB")
    except Exception as e:
        raise A4Fehler("Dieses Bildformat kann nicht gedruckt werden. Bitte als JPG oder PDF hinterlegen.") from e
    if img.width > img.height:
        img = img.rotate(90, expand=True)
    img = ImageOps.contain(img, (A4[0] - 2 * RAND, A4[1] - 2 * RAND), Image.LANCZOS)
    seite = Image.new("RGB", A4, "white")
    seite.paste(img, ((A4[0] - img.width) // 2, RAND))
    buf = io.BytesIO()
    seite.save(buf, "PDF", resolution=DPI, quality=88)
    return buf.getvalue()


def drucken(pfad, ip, port=9100):
    ip = (ip or "").strip()
    if not ip:
        raise A4Fehler("Kein A4-Drucker eingestellt (App-Optionen: a4_drucker_ip).")
    if not os.path.isfile(pfad):
        raise A4Fehler("Die Belegdatei fehlt.")
    daten = als_pdf(pfad)
    try:
        with socket.create_connection((ip, port), timeout=6) as s:
            s.settimeout(30)
            s.sendall(daten)
            s.shutdown(socket.SHUT_WR)
    except OSError as e:
        raise A4Fehler(f"A4-Drucker {ip} nicht erreichbar. Eingeschaltet und am Netzwerk? ({e})") from e
