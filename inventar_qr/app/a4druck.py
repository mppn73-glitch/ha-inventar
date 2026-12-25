"""Belege auf einem A4-Netzwerkdrucker ausgeben.

1. IPP (Port 631): Der Drucker nennt seine Formate und lehnt Unbekanntes ab.
2. Sonst Port 9100 mit PostScript und ausdruecklicher PJL-Sprachumschaltung.
Ein PDF wird nie roh an Port 9100 geschickt: Steht der Drucker auf PCL, druckt er es als Textsalat.
"""
import base64
import glob
import io
import os
import socket
import struct
import subprocess
import tempfile

import requests
from PIL import Image, ImageOps

import scan

MAX_SEITEN = 20


class A4Fehler(RuntimeError):
    pass


def seiten(pfad, roh=False):
    """Liste fertiger A4-Seiten (PIL-Bilder)."""
    if not os.path.isfile(pfad):
        raise A4Fehler("Die Belegdatei fehlt.")
    if os.path.splitext(pfad)[1].lower() == ".pdf":
        with tempfile.TemporaryDirectory() as t:
            try:
                subprocess.run(["pdftoppm", "-r", str(scan.DPI), "-l", str(MAX_SEITEN), "-jpeg", pfad, f"{t}/s"],
                               check=True, capture_output=True, timeout=120)
            except (OSError, subprocess.SubprocessError) as e:
                raise A4Fehler("Das PDF konnte nicht gelesen werden.") from e
            bilder = [Image.open(p).convert("RGB") for p in sorted(glob.glob(f"{t}/s*.jpg"))]
        if not bilder:
            raise A4Fehler("Das PDF enthält keine Seiten.")
        aus = []
        for b in bilder:
            if b.width > b.height:
                b = b.rotate(90, expand=True)
            b = ImageOps.contain(b, scan.A4, Image.Resampling.LANCZOS)
            s = Image.new("RGB", scan.A4, "white")
            s.paste(b, ((scan.A4[0] - b.width) // 2, 0))
            aus.append(s)
        return aus
    try:
        img = Image.open(pfad)
        img.load()
    except Exception as e:
        raise A4Fehler("Dieses Bildformat kann nicht gedruckt werden. Bitte als JPG oder PDF hinterlegen.") from e
    if roh:
        return [scan.auf_a4(ImageOps.exif_transpose(img).convert("RGB"))]
    img, gefunden = scan.aufbereiten(img)
    return [scan.auf_a4(img, voll=gefunden)]


def _jpeg(s):
    b = io.BytesIO()
    s.save(b, "JPEG", quality=88)
    return b.getvalue()


def als_pdf(liste):
    b = io.BytesIO()
    liste[0].save(b, "PDF", resolution=scan.DPI, quality=88, save_all=True, append_images=liste[1:])
    return b.getvalue()


def als_ps(liste):
    """PostScript Level 2, reines ASCII, mit PJL-Umschaltung auf KPDL/PostScript."""
    o = [b"\x1b%-12345X@PJL JOB\r\n@PJL SET PAPER=A4\r\n@PJL ENTER LANGUAGE=POSTSCRIPT\r\n",
         b"%!PS-Adobe-3.0\n%%LanguageLevel: 2\n%%BoundingBox: 0 0 595 842\n%%Pages: " + str(len(liste)).encode() + b"\n%%EndComments\n"]
    for n, s in enumerate(liste, 1):
        a = base64.a85encode(_jpeg(s), wrapcol=76)
        # Zeilen duerfen nicht mit % beginnen (DSC-Kommentar)
        a = b"\n".join((b" " + z if z.startswith(b"%") else z) for z in a.split(b"\n"))
        o.append(f"%%Page: {n} {n}\ngsave\n595 842 scale\n/DeviceRGB setcolorspace\n"
                 f"<< /ImageType 1 /Width {s.width} /Height {s.height} /BitsPerComponent 8 "
                 f"/Decode [0 1 0 1 0 1] /ImageMatrix [{s.width} 0 0 -{s.height} 0 {s.height}] "
                 f"/DataSource currentfile /ASCII85Decode filter /DCTDecode filter >> image\n".encode())
        o.append(a + b"~>\ngrestore\nshowpage\n")
    o.append(b"%%EOF\n\x1b%-12345X@PJL EOJ\r\n\x1b%-12345X")
    return b"".join(o)


# ---------------------------------------------------------------- IPP
def _attr(tag, name, wert):
    n, w = name.encode(), wert.encode()
    return struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(w)) + w


def _ipp(ip, op, pfad, extra=b"", job=b"", daten=b""):
    kopf = struct.pack(">BBHI", 1, 1, op, 1) + b"\x01"
    kopf += _attr(0x47, "attributes-charset", "utf-8") + _attr(0x48, "attributes-natural-language", "de")
    kopf += _attr(0x45, "printer-uri", f"ipp://{ip}{pfad}") + _attr(0x42, "requesting-user-name", "Inventar")
    kopf += extra + (b"\x02" + job if job else b"") + b"\x03"
    r = requests.post(f"http://{ip}:631{pfad}", data=kopf + daten, timeout=(5, 60), allow_redirects=False,
                      headers={"Content-Type": "application/ipp"})
    if r.status_code != 200 or len(r.content) < 8:
        return None, b""
    return struct.unpack(">H", r.content[2:4])[0], r.content


def _per_ipp(ip, liste):
    """True = vom Drucker angenommen, False = IPP hier nicht nutzbar."""
    for pfad in ("/ipp/print", "/ipp"):
        try:
            status, antwort = _ipp(ip, 0x000B, pfad, _attr(0x44, "requested-attributes", "document-format-supported"))
        except requests.RequestException:
            return False
        if status is None or status >= 0x0100:
            continue
        if b"application/pdf" in antwort:
            fmt, daten = "application/pdf", als_pdf(liste)
        elif b"image/jpeg" in antwort and len(liste) == 1:
            fmt, daten = "image/jpeg", _jpeg(liste[0])
        else:
            return False
        extra = _attr(0x42, "job-name", "Rechnung") + _attr(0x49, "document-format", fmt)
        try:
            status, _ = _ipp(ip, 0x0002, pfad, extra, _attr(0x44, "media", "iso_a4_210x297mm"), daten)
        except requests.RequestException as e:
            # Auftrag koennte schon angekommen sein: nicht doppelt drucken
            raise A4Fehler("Verbindung beim Senden abgebrochen. Bitte am Drucker nachsehen, bevor du es nochmal versuchst.") from e
        return status is not None and status < 0x0100
    return False


def drucken(pfad, ip, roh=False):
    ip = (ip or "").strip()
    if not ip:
        raise A4Fehler("Kein A4-Drucker eingestellt (App-Optionen: a4_drucker_ip).")
    liste = seiten(pfad, roh)
    if _per_ipp(ip, liste):
        return "IPP"
    try:
        with socket.create_connection((ip, 9100), timeout=6) as s:
            s.settimeout(60)
            s.sendall(als_ps(liste))
            s.shutdown(socket.SHUT_WR)
    except OSError as e:
        raise A4Fehler(f"A4-Drucker {ip} nicht erreichbar. Eingeschaltet und am Netzwerk? ({e})") from e
    return "PostScript"
