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

from PIL import Image, ImageChops, ImageFilter, ImageOps

HAENDLER = [
    "Zgonc", "Eisenstark", "MediaMarkt", "Media Markt", "Saturn", "Hornbach", "OBI", "Bauhaus",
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
def _zuschneiden(img):
    """Schneidet den hellen, farblosen Beleg aus dem Hintergrund (Holztisch usw.)."""
    k = img.convert("RGB")
    k.thumbnail((400, 400))
    w, h = k.size
    px = k.convert("HSV").load()
    maske = [[1 if px[x, y][1] < 50 and px[x, y][2] > 140 else 0 for x in range(w)] for y in range(h)]
    spalten = [sum(maske[y][x] for y in range(h)) / h for x in range(w)]
    xs = [x for x in range(w) if spalten[x] > 0.25]
    if not xs:
        return img
    x0, x1 = min(xs), max(xs)
    zeilen = [sum(maske[y][x] for x in range(x0, x1 + 1)) / (x1 - x0 + 1) for y in range(h)]
    ys = [y for y in range(h) if zeilen[y] > 0.4]
    if not ys:
        return img
    y0, y1 = min(ys), max(ys)
    if (x1 - x0) * (y1 - y0) > 0.85 * w * h:  # Beleg fuellt das Bild ohnehin
        return img
    f = img.width / w
    pad_x, pad_y = (x1 - x0) * 0.03, (y1 - y0) * 0.02
    box = (max(0, int((x0 - pad_x) * f)), max(0, int((y0 - pad_y) * f)),
           min(img.width, int((x1 + pad_x) * f)), min(img.height, int((y1 + pad_y) * f)))
    return img.crop(box)


def _vorbereiten(img):
    img = _zuschneiden(ImageOps.exif_transpose(img)).convert("L")
    if max(img.size) < 2600:
        f = 2600 / max(img.size)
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


def _binaer(img):
    """Hintergrund abziehen und schwarz/weiss machen - hilft bei blassem Thermopapier."""
    bg = img.filter(ImageFilter.GaussianBlur(max(10, img.width // 60)))
    return ImageChops.subtract(bg, img).point(lambda p: 0 if p > 18 else 255)


def ocr_varianten(pfad):
    """Probiert 0/90/270/180 Grad, dann zwei Bildaufbereitungen. Liefert Liste von Texten."""
    if not shutil.which("tesseract"):
        return []
    img = _vorbereiten(Image.open(pfad))
    klein = img.copy()
    klein.thumbnail((1200, 1200))
    beste, punkte = 0, -1
    for winkel in (0, 90, 270, 180):
        _, p = _tesseract(klein.rotate(winkel, expand=True))
        if p > punkte:
            beste, punkte = winkel, p
    img = img.rotate(beste, expand=True)
    return [_tesseract(img)[0], _tesseract(_binaer(img))[0]]


def ocr(pfad):
    v = ocr_varianten(pfad)
    return v[0] if v else ""


def _guete(artikel):
    """Wie 'echt' sehen die erkannten Artikelnamen aus? (Woerter mit Vokalen, wenig Muell)"""
    p = 0
    for a in artikel:
        for w in a["name"].split():
            buchst = re.sub(r"[^A-Za-zÄÖÜäöüß]", "", w)
            if len(buchst) >= 3 and re.search(r"[aeiouäöüAEIOUÄÖÜ]", buchst) and buchst[1:].islower() | buchst.isupper():
                p += 2
            elif re.search(r"[^\w\-.,/]", w):
                p -= 2
    return p


# ------------------------------------------------------------ Auswerten
def _haendler(zeilen):
    gesamt = " ".join(zeilen).lower()
    kompakt = re.sub(r"[^a-zäöüß0-9&]", "", gesamt)
    for h in HAENDLER:
        hk = re.sub(r"[^a-zäöüß0-9&]", "", h.lower())
        if len(hk) >= 6 and hk in kompakt:
            return h
        if re.search(r"(?<![a-zäöü])" + re.escape(h.lower()) + r"(?![a-zäöü])", " ".join(zeilen[:15]).lower()):
            return h
    for z in zeilen:  # Firmenname mit GmbH/KG/AG am Belegende
        m = re.search(r"([A-ZÄÖÜ][\wÄÖÜäöü&.\- ]{2,40}?)\s+(GmbH|Ges\.?m\.?b\.?H|KG|AG|OG|e\.U\.)", z)
        if m:
            return _saeubern(m.group(1)).title()[:40]
    for z in zeilen[:6]:
        z2 = _saeubern(re.sub(r"[^A-Za-zÄÖÜäöüß&\-\s]", "", z))
        if len(z2) >= 4 and not UNWICHTIG.search(z2):
            return z2.title()[:40]
    return ""


def _saeubern(t):
    """Entfernt OCR-Muell (kurze Fetzen, Sonderzeichen) am Anfang und Ende."""
    w = t.split()
    def muell(x):
        return not re.search(r"\d", x) and (len(re.sub(r"[^A-Za-zÄÖÜäöüß]", "", x)) <= 2)
    while w and muell(w[0]):
        w.pop(0)
    while w and muell(w[-1]):
        w.pop()
    return " ".join(w).strip(" .:-*=|")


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


PREISE = re.compile(r"(?<![\d,.])(\d{1,5}(?:\.\d{3})*,\d{2})(?![\d])")
KOPF = re.compile(r"menge|preis|betrag|artikel|ware|bezeichnung", re.I)
ENDE = re.compile(r"summe|gesamt|total|zwischensumme|zu zahlen", re.I)


def _artikel(zeilen):
    # Bereich zwischen Spaltenkopf (Menge/Preis/Betrag) und "Summe" bevorzugen
    start, ende = 0, len(zeilen)
    for i, z in enumerate(zeilen):
        if len(KOPF.findall(z)) >= 2:
            start = i + 1
            break
    for i in range(start, len(zeilen)):
        if ENDE.search(zeilen[i]):
            ende = i
            break
    bereich = zeilen[start:ende] if ende > start else zeilen
    gefunden, puffer = [], []
    for z in bereich:
        z = z.strip()
        if re.fullmatch(r"[-=_*~. ]{3,}", z) or len(re.sub(r"[-=_*~. ]", "", z)) < 2:
            continue
        preise = [_zahl(p) for p in PREISE.findall(z)]
        preise = [p for p in preise if p]
        text = PREISE.sub(" ", z)
        text = re.sub(r"^\s*\d+(?:[,.]\d+)?\s*(?:x|stk\.?|st\.?|pkg\.?|pck\.?|m|kg|l)?\s+", "", text, flags=re.I)
        text = re.sub(r"\*+\s*aktion\s*\*+|\baktion\b", "", text, flags=re.I)
        text = _saeubern(re.sub(r"\s{2,}", " ", text))
        if not preise:
            if sum(c.isalpha() for c in text) >= 3 and not UNWICHTIG.search(text):
                puffer.append(text)
            continue
        name = text if sum(c.isalpha() for c in text) >= 3 else ""
        if puffer:
            name = " ".join(puffer + ([name] if name else []))
        puffer = []
        name = re.sub(r"\s{2,}", " ", name).strip(" .:-*")
        if sum(c.isalpha() for c in name) < 3 or UNWICHTIG.search(name):
            continue
        gefunden.append({"name": name[:80], "preis": max(preise)})
    return gefunden


def _summe(zeilen):
    kandidaten = []
    for i, z in enumerate(zeilen):
        if re.search(r"summe|gesamt|total|zu zahlen|bankomat|karte|bar\b|zahlung|betrag", z, re.I):
            for zz in zeilen[i:i + 2]:  # Betrag steht oft in der naechsten Zeile
                for p in PREISE.findall(zz):
                    if _zahl(p):
                        kandidaten.append(_zahl(p))
    return kandidaten


def lies_beleg(pfad):
    ergebnis = {"haendler": "", "kaufdatum": "", "summe": None, "artikel": [], "text": ""}
    qr = lies_qr(pfad)
    texte = ocr_varianten(pfad)
    alle = [[z for z in t.splitlines() if z.strip()] for t in texte]
    gesamt = "\n".join(texte)
    ergebnis["text"] = texte[0] if texte else ""
    for zeilen in alle:
        if not ergebnis["haendler"]:
            ergebnis["haendler"] = _haendler(zeilen)
    ergebnis["kaufdatum"] = qr.get("kaufdatum") or _datum(gesamt)
    varianten = [_artikel(z) for z in alle]
    if varianten:
        ergebnis["artikel"] = max(varianten, key=_guete)
    if qr.get("summe"):
        ergebnis["summe"] = qr["summe"]
    else:
        kand = [k for z in alle for k in _summe(z)]
        if kand:
            # der Betrag, der am oeftesten vorkommt (Summe/Karte/Betrag), sonst der groesste
            ergebnis["summe"] = max(set(kand), key=lambda k: (kand.count(k), k))
        elif ergebnis["artikel"]:
            ergebnis["summe"] = round(sum(a["preis"] for a in ergebnis["artikel"]), 2)
    # Artikelpreis plausibel machen: einzelner Artikel = Summe
    if len(ergebnis["artikel"]) == 1 and ergebnis["summe"]:
        ergebnis["artikel"][0]["preis"] = ergebnis["summe"]
    ergebnis["quelle_qr"] = bool(qr)
    return ergebnis
