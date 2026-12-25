"""Foto einer Rechnung wie einen Scan aufbereiten: Blatt finden, entzerren, Papier weiss machen."""
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

DPI = 250
A4 = (2067, 2923)      # 210 x 297 mm


def _otsu(a):
    h = np.bincount(a.ravel(), minlength=256).astype(float)
    p = h / h.sum()
    w = np.cumsum(p)
    m = np.cumsum(p * np.arange(256))
    with np.errstate(divide="ignore", invalid="ignore"):
        s = (m[-1] * w - m) ** 2 / (w * (1 - w))
    return int(np.nanargmax(np.where(np.isfinite(s), s, -1)))


def _gerade(p, abstand):
    """Robuste Gerade a*x+b*y=c durch die Randpunkte (Ausreisser wie Finger fliegen raus)."""
    rng = np.random.default_rng(1)
    beste, treffer = None, -1
    for _ in range(300):
        q, r = p[rng.choice(len(p), 2, replace=False)]
        n = np.array([r[1] - q[1], q[0] - r[0]], float)
        l = np.hypot(*n)
        if l < 20:
            continue
        ok = np.abs((p - q) @ (n / l)) < abstand
        if ok.sum() > treffer:
            beste, treffer = ok, ok.sum()
    if beste is None or treffer < 0.45 * len(p):
        return None
    g = p[beste]
    mitte = g.mean(0)
    n = np.linalg.svd(g - mitte, full_matrices=False)[2][1]
    return n[0], n[1], n @ mitte


def _schnitt(g, h):
    m = np.array([g[:2], h[:2]])
    if abs(np.linalg.det(m)) < 0.2:
        return None
    return np.linalg.solve(m, [g[2], h[2]])


def blatt_finden(img):
    """Ecken (lo, ro, ru, lu) des Blattes in Bildkoordinaten oder None."""
    klein = img.copy()
    klein.thumbnail((600, 600))
    f = img.width / klein.width
    a = np.asarray(klein.filter(ImageFilter.GaussianBlur(1.5)))
    hell = a.min(axis=2)                      # Papier: hell und farblos
    maske = Image.fromarray(((hell > _otsu(hell)) * 255).astype("uint8"))
    maske = maske.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(9))   # Text schliessen
    maske = maske.filter(ImageFilter.MinFilter(9)).filter(ImageFilter.MaxFilter(9))   # Stoerungen weg
    bw, bh = maske.size
    # groesste helle Flaeche suchen
    beste, flaeche = None, 0
    arbeit = maske.copy()
    for y in range(bh // 12, bh, bh // 12):
        for x in range(bw // 12, bw, bw // 12):
            if arbeit.getpixel((x, y)) == 255:
                ImageDraw.floodfill(arbeit, (x, y), 128)
                teil = np.asarray(arbeit) == 128
                if teil.sum() > flaeche:
                    beste, flaeche = teil.copy(), teil.sum()
                arbeit = Image.fromarray(np.where(teil, 0, np.asarray(arbeit)).astype("uint8"))
    if beste is None or flaeche < 0.12 * bw * bh:
        return None
    # Randpunkte je Seite; mittlere 80 % verwenden
    ys = np.where(beste.any(1))[0]
    xs = np.where(beste.any(0))[0]
    ys = ys[int(len(ys) * .1):int(len(ys) * .9)]
    xs = xs[int(len(xs) * .1):int(len(xs) * .9)]
    if len(ys) < 40 or len(xs) < 40:
        return None
    li = np.stack([beste[ys].argmax(1), ys], 1).astype(float)
    re = np.stack([bw - 1 - beste[ys][:, ::-1].argmax(1), ys], 1).astype(float)
    ob = np.stack([xs, beste[:, xs].argmax(0)], 1).astype(float)
    un = np.stack([xs, bh - 1 - beste[:, xs][::-1].argmax(0)], 1).astype(float)
    g = [_gerade(p, 2.5) for p in (li, ob, re, un)]
    if any(k is None for k in g):
        return None
    li, ob, re, un = g
    e = [_schnitt(li, ob), _schnitt(ob, re), _schnitt(re, un), _schnitt(un, li)]
    if any(k is None for k in e):
        return None
    e = np.array(e)
    if (e < -0.06 * max(bw, bh)).any() or (e[:, 0] > bw * 1.06).any() or (e[:, 1] > bh * 1.06).any():
        return None
    # Gegenprobe: Viereck und helle Flaeche muessen zusammenpassen
    probe = Image.new("L", (bw, bh))
    ImageDraw.Draw(probe).polygon([tuple(p) for p in e], fill=1)
    probe = np.asarray(probe) > 0
    if (probe & beste).sum() < 0.88 * (probe | beste).sum():
        return None
    return e * f


def _entzerren(img, e):
    """Perspektive ausgleichen, Ergebnis im echten Seitenverhaeltnis (A4 wird erkannt)."""
    d = lambda i, j: float(np.hypot(*(e[i] - e[j])))
    b, h = (d(0, 1) + d(3, 2)) / 2, (d(0, 3) + d(1, 2)) / 2
    v = max(b, h) / min(b, h)
    if 1.15 < v < 1.75:                       # A4, Verkuerzung durch schraeges Foto toleriert
        ziel = A4 if h >= b else A4[::-1]
    else:
        s = A4[1] / max(b, h)
        ziel = (max(1, round(b * s)), max(1, round(h * s)))
    zw, zh = ziel
    zp = [(0, 0), (zw, 0), (zw, zh), (0, zh)]
    m, r = [], []
    for (x, y), (u, w) in zip(zp, e):
        m += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -w * x, -w * y]]
        r += [u, w]
    k = np.linalg.solve(np.array(m, float), np.array(r, float))
    return img.transform(ziel, Image.Transform.PERSPECTIVE, tuple(k), Image.Resampling.BICUBIC, fillcolor="white")


def _weiss(img):
    """Schatten und Papierton herausrechnen, Schrift kraeftigen, Farben behalten."""
    k = img.resize((max(1, img.width // 12), max(1, img.height // 12)), Image.Resampling.BOX)
    grund = k.filter(ImageFilter.MaxFilter(11)).filter(ImageFilter.GaussianBlur(7)).resize(img.size, Image.Resampling.BICUBIC)
    a = np.asarray(img, dtype=np.uint16)
    g = np.maximum(np.asarray(grund, dtype=np.uint16), 40)
    out = Image.fromarray(np.minimum(a * 255 // g, 255).astype("uint8"))
    tab = [0 if i < 60 else 255 if i > 215 else round((i - 60) * 255 / 155) for i in range(256)]
    return out.point(tab * 3).filter(ImageFilter.UnsharpMask(1.5, 80, 3))


def aufbereiten(img):
    """-> (Bild, gefunden). Ohne erkanntes Blatt wird nur aufgehellt."""
    img = ImageOps.exif_transpose(img).convert("RGB")
    e = blatt_finden(img)
    if e is not None:
        img = _entzerren(img, e)
    img = _weiss(img)
    if e is not None:                          # schmale Kante ausblenden (Tischreste)
        r = max(4, round(min(img.size) * 0.006))
        d = ImageDraw.Draw(img)
        w, h = img.size
        for box in ((0, 0, w, r), (0, h - r, w, h), (0, 0, r, h), (w - r, 0, w, h)):
            d.rectangle(box, fill="white")
    return img, e is not None


def auf_a4(img, voll=False):
    """Auf eine weisse A4-Seite setzen; erkannte A4-Blaetter randlos in Originalgroesse."""
    if img.width > img.height:
        img = img.rotate(90, expand=True)
    if voll and img.size == A4:
        return img
    rand = 98
    ziel_b = A4[0] - 2 * rand
    if img.height > 2.0 * img.width:           # Kassenbon: hoechstens ca. 100 mm breit
        ziel_b = 984
    img = ImageOps.contain(img, (ziel_b, A4[1] - 2 * rand), Image.Resampling.LANCZOS)
    s = Image.new("RGB", A4, "white")
    s.paste(img, ((A4[0] - img.width) // 2, rand))
    return s
