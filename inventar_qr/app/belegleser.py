"""Belegleser: liest Haendler, Datum, Artikel und Betrag aus einem Rechnungsfoto.

Laeuft komplett lokal:
- zbarimg liest den RKSV-QR-Code (oesterreichische Registrierkasse) -> Datum, Uhrzeit, Summe
- tesseract (OCR, Deutsch) liest den Text -> Haendler, Artikel, Preise
"""
import os
import re
import shutil
import subprocess
import tempfile
from datetime import date

from PIL import Image, ImageFilter, ImageOps

HAENDLER = [
    "Eisenstark", "MediaMarkt", "Media Markt", "Saturn", "Hornbach", "OBI", "Bauhaus",
    "Lagerhaus", "Hagebau", "Hofer", "Aldi", "Billa", "Spar", "Interspar", "Eurospar",
    "Lidl", "Penny", "Merkur", "dm", "Bipa", "Müller", "XXXLutz", "Lutz", "Möbelix",
    "Mömax", "IKEA", "Kika", "Leiner", "Amazon", "Conrad", "electronic4you", "Hartlauer",
    "Cyberport", "Libro", "Thalia", "Würth", "Intersport", "Hervis", "Sports Direct",
    "Fressnapf", "Maxi Zoo", "Metro", "Bellaflora", "Dehner", "Jysk", "Action",
    "Tchibo", "Pagro", "Expert", "Red Zac", "Euronics", "Apple", "Samsung", "Huawei",
    "Unimarkt", "Nah&Frisch", "Fussl", "C&A", "H&M", "Deichmann", "Humanic",
]

UNWICHTIG = re.compile(
    r"summe|gesamt|total|zwischensumme|mwst|ust|netto|brutto|bar\b|bargeld|r[üu]ckgeld|"
    r"wechselgeld|karte|bankomat|maestro|visa|mastercard|kreditkarte|zahlung|gegeben|"
    r"rabatt.*gesamt|beleg|kassa|kasse|datum|uhrzeit|uid|atu|steuer|tel\.?|www\.|danke|"
    r"filiale|bon|signatur|pfand|trinkgeld|kunde|treue|punkte",
    re.I,
)
PREIS = re.compile(r"(-?\d{1,5}(?:[.\s]\d{3})*[,.]\d{2})\s*(?:€|eur|[abcd]|\*)?\s*$", re.I)
DATUM = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\b")


def verfuegbar():
    return {"ocr": bool(shutil.which("tesseract")), "qr": bool(shutil.which("zbarimg"))}


def _zahl(s):
    s = s.strip().replace(" ", "")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return round(float(s), 2)
    except ValueError:
        return None


# ------------------------------------------------------------ RKSV-QR-Code
def lies_qr(pfad):
    """Liefert {'kaufdatum','uhrzeit','summe'} aus dem RKSV-Code oder {}."""
    if not shutil.which("zbarimg"):
        return {}
    try:
        out = subprocess.run(["zbarimg", "--raw", "-q", "-Sqrcode.enable", pfad],
                             capture_output=True, text=True, timeout=25).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    for zeile in out.splitlines():
        teile = zeile.strip().split("_")
        # _R1-AT1_KassenID_Belegnr_Datum_BetragNormal_Erm1_Erm2_Null_Besonders_...
        if len(teile) >= 10 and teile[1].startswith("R1"):
            try:
                dt = teile[4]
                summe = sum(_zahl(x) or 0 for x in teile[5:10])
                return {"kaufdatum": dt[:10], "uhrzeit": dt[11:16],
                        "summe": round(summe, 2), "quelle_qr": True}
            except (IndexError, ValueError):
                continue
    return {}


# ------------------------------------------------------------ OCR
def _vorbereiten(img):
    img = ImageOps.exif_transpose(img).convert("L")
    if max(img.size) < 1600:
        f = 1600 / max(img.size)
        img = img.resize((int(img.width * f), int(img.height * f)), Image.LANCZOS)
    img = ImageOps.autocontrast(img, cutoff=2)
    return img.filter(ImageFilter.SHARPEN)


def _tesseract(img, psm="6"):
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as t:
        img.save(t.name)
        name = t.name
    try:
        r = subprocess.run(["tesseract", name, "stdout", "-l", "deu", "--psm", psm, "tsv"],
                           capture_output=True, text=True, timeout=90)
    finally:
        os.unlink(name)
    woerter, confs, zeilen = [], [], {}
    for z in r.stdout.splitlines()[1:]:
        f = z.split("\t")
        if len(f) < 12 or not f[11].strip():
            continue
        try:
            conf = float(f[10])
        except ValueError:
            continue
        key = (f[2], f[3], f[4])
        zeilen.setdefault(key, []).append(f[11])
        if conf >= 0:
            confs.append(conf)
            woerter.append(f[11])
    text = "\n".join(" ".join(v) for v in zeilen.values())
    gute = sum(1 for w, c in zip(woerter, confs) if c > 60 and len(w) >= 3)
    return text, gute


def ocr(pfad):
    """Probiert 0/90/270/180 Grad und nimmt die lesbarste Ausrichtung."""
    if not shutil.which("tesseract"):
        return ""
    img = _vorbereiten(Image.open(pfad))
    klein = img.copy()
    klein.thumbnail((1200, 1200))
    beste, punkte = 0, -1
    for winkel in (0, 90, 270, 180):
        _, p = _tesseract(klein.rotate(winkel, expand=True))
        if p > punkte:
            beste, punkte = winkel, p
    text, _ = _tesseract(img.rotate(beste, expand=True))
    return text


# ------------------------------------------------------------ Auswerten
def _haendler(zeilen):
    gesamt = " ".join(zeilen[:15]).lower()
    for h in HAENDLER:
        if re.search(r"(?<![a-zäöü])" + re.escape(h.lower()) + r"(?![a-zäöü])", gesamt):
            return h
    for z in zeilen[:6]:  # sonst: erste "richtige" Zeile oben am Beleg
        z2 = re.sub(r"[^A-Za-zÄÖÜäöüß&\-\s]", "", z).strip()
        if len(z2) >= 4 and not UNWICHTIG.search(z2):
            return z2.title()[:40]
    return ""


def _datum(text):
    for m in DATUM.finditer(text):
        t, mo, j = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if j < 100:
            j += 2000
        try:
            d = date(j, mo, t)
            if 2000 <= j <= date.today().year + 1:
                return d.isoformat()
        except ValueError:
            continue
    return ""


def _artikel(zeilen):
    gefunden = []
    for z in zeilen:
        z = z.strip()
        m = PREIS.search(z)
        if not m:
            continue
        name = z[:m.start()].strip(" .:-*x")
        name = re.sub(r"^\d+\s*[xX*]\s*", "", name)          # "1 x " vorne weg
        name = re.sub(r"\s+\d+[,.]\d{2}\s*$", "", name)       # Einzelpreis hinten weg
        name = re.sub(r"\s{2,}", " ", name)
        preis = _zahl(m.group(1))
        buchst = sum(c.isalpha() for c in name)
        if not preis or preis <= 0 or buchst < 3 or UNWICHTIG.search(name):
            continue
        gefunden.append({"name": name[:80], "preis": preis})
    return gefunden


def lies_beleg(pfad):
    ergebnis = {"haendler": "", "kaufdatum": "", "summe": None, "artikel": [], "text": ""}
    qr = lies_qr(pfad)
    text = ocr(pfad)
    zeilen = [z for z in text.splitlines() if z.strip()]
    ergebnis["text"] = text
    ergebnis["haendler"] = _haendler(zeilen)
    ergebnis["kaufdatum"] = qr.get("kaufdatum") or _datum(text)
    ergebnis["artikel"] = _artikel(zeilen)
    if qr.get("summe"):
        ergebnis["summe"] = qr["summe"]
    else:
        kandidaten = []
        for i, z in enumerate(zeilen):
            if re.search(r"summe|gesamt|total|zu zahlen|bankomat|karte|bar\b|zahlung", z, re.I):
                for zz in zeilen[i:i + 2]:  # Betrag steht oft in der naechsten Zeile
                    m = PREIS.search(zz)
                    if m and _zahl(m.group(1)):
                        kandidaten.append(_zahl(m.group(1)))
        if kandidaten:
            ergebnis["summe"] = max(kandidaten)
        elif ergebnis["artikel"]:
            ergebnis["summe"] = round(sum(a["preis"] for a in ergebnis["artikel"]), 2)
    ergebnis["quelle_qr"] = bool(qr)
    return ergebnis
