# -*- coding: utf-8 -*-
"""
ocr_eqaime.py - e-qaimə-faktura cədvəlini XANA-XANA oxuyur.

Niyə xana-xana? Bütöv səhifəni oxuyanda Tesseract cədvəl xətlərindən çaşıb sətirləri itirdi.
E-qaimə SABİT formadır: xətləri tapırıq, xanalara bölürük, hər xananı ayrıca oxuyuruq.
Bonus: hər xananın koordinatı bilinir → "klik edəndə fakturada mənbə işıqlansın" funksiyası pulsuz gəlir.
"""
import cv2                  # OpenCV: şəkil emalı (xətləri tapmaq, fırlatmaq, kəsmək)
import numpy as np          # massiv hesabı (piksellərin cəmi, medianlar)
import pytesseract          # Tesseract OCR-a Python körpüsü
import os
import shutil

if not shutil.which("tesseract"):
    for p in (r"C:\Program Files\Tesseract-OCR\tesseract.exe",
              r"C:\Users\Dell\AppData\Local\Programs\Tesseract-OCR\tesseract.exe"):
        if os.path.exists(p):
            pytesseract.pytesseract.tesseract_cmd = p
            break

# Layihə qovluğunda "tessdata" varsa (eng/aze/rus.traineddata), Tesseract dil fayllarını oradan götürsün.
_LOCAL_TESSDATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tessdata")
if os.path.isfile(os.path.join(_LOCAL_TESSDATA, "eng.traineddata")):
    os.environ["TESSDATA_PREFIX"] = _LOCAL_TESSDATA

# pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"  # PATH-da yoxdursa aç

NUM_COLS = {3, 4, 5, 8, 9, 10, 11, 12, 13}     # rəqəm sütunları (0-dan saymaqla): miqdar, qiymət, məbləğlər
LANGS = "aze+rus+eng"                           # yalnız Azərbaycan dil paketi quraşdırılıbsa işləyir


def deskew(gray):
    """Əyri çəkilmiş şəkli düzəldir: 'xətlər ən qəti görünən' bucağı axtarır."""
    small = cv2.resize(gray, None, fx=0.4, fy=0.4)
    bw = cv2.adaptiveThreshold(small, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 12)
    h, w = bw.shape

    def score(angle):
        m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
        r = cv2.warpAffine(bw, m, (w, h))
        return float(np.var(r.sum(axis=1)))     # düz xətlərdə sətir-cəmləri çox dəyişkən olur

    coarse = max(np.arange(-6, 6.01, 0.5), key=score)
    best = max(np.arange(coarse - 0.5, coarse + 0.51, 0.05), key=score)
    H, W = gray.shape
    m = cv2.getRotationMatrix2D((W / 2, H / 2), best, 1.0)
    return cv2.warpAffine(gray, m, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=0)


def crop_paper(gray):
    """Telefon şəklində ətrafdakı tutqun fonu atır, yalnız kağızı saxlayır."""
    blur = cv2.GaussianBlur(gray, (0, 0), 5)
    _, paper = cv2.threshold(blur, 105, 255, cv2.THRESH_BINARY)
    cnts, _ = cv2.findContours(paper, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    x, y, w, h = cv2.boundingRect(max(cnts, key=cv2.contourArea))
    m = 10
    return gray[y + m:y + h - m, x + m:x + w - m]


def _groups(profile, thr, gap=6):
    """Profil massivində həddi keçən mövqeləri qruplaşdırıb hər qrupun ortasını qaytarır."""
    idx = np.where(profile > thr)[0]
    out, start, prev = [], None, None
    for i in idx:
        if start is None:
            start = prev = i
        elif i - prev <= gap:
            prev = i
        else:
            out.append((start + prev) / 2)
            start = prev = i
    if start is not None:
        out.append((start + prev) / 2)
    return out


def find_grid(gray):
    """Cədvəlin şaquli (xs) və üfüqi (ys) xətlərinin mövqelərini tapır."""
    bw = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 35, 15)
    h, w = bw.shape
    horiz = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (w // 25, 1)))
    vert = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, h // 40)))
    xs_p, ys_p = vert.sum(axis=0) / 255, horiz.sum(axis=1) / 255
    xs, ys = _groups(xs_p, 0.5 * xs_p.max()), _groups(ys_p, 0.5 * ys_p.max())
    return xs, trim_to_table(vert, xs, ys)


def trim_to_table(vert, xs, ys):
    """Cədvəldən aşağıdakı xətləri (imza qutuları və s.) atır: hər aralıqda şaquli xətlərin
    ən azı 80%-i davam edirsə, hələ cədvəl daxilindəyik; kəsilən yerdə cədvəl bitir."""
    keep = [ys[0]]
    for a, b in zip(ys, ys[1:]):
        strip = [vert[int(a) + 4:int(b) - 3, int(x) - 3:int(x) + 4] for x in xs]
        alive = sum(1 for sct in strip if sct.size and (sct.max(axis=1) > 0).mean() > 0.7)
        if alive < 0.8 * len(xs):
            break
        keep.append(b)
    return keep


def read_cell(gray, x0, x1, y0, y1, numeric):
    """Bir xananı oxuyur: kəs → böyüt → Tesseract (tək sətir rejimi)."""
    pad = 5
    crop = gray[int(y0) + pad:int(y1) - pad, int(x0) + pad:int(x1) - pad]
    if crop.size == 0:
        return ""
    crop = cv2.resize(crop, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC)
    _, crop = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    crop = cv2.copyMakeBorder(crop, 15, 15, 15, 15, cv2.BORDER_CONSTANT, value=255)
    if numeric:
        cfg, lang = "--psm 7 -c tessedit_char_whitelist=0123456789.,", "eng"
    else:
        cfg, lang = "--psm 7", LANGS
    return pytesseract.image_to_string(crop, lang=lang, config=cfg).strip()


def ocr_text(img, config="--psm 6", lang=None):
    """Bütöv şəkil parçasını (məs. başlıq zolağı) mətnə çevirir.
    Dil paketi (aze/rus) quraşdırılmayıbsa, avtomatik 'eng'-ə keçir."""
    if img is None or img.size == 0:
        return ""
    try:
        return pytesseract.image_to_string(img, lang=lang or LANGS, config=config).strip()
    except pytesseract.TesseractError:
        return pytesseract.image_to_string(img, lang="eng", config=config).strip()


def to_num(s):
    s = s.replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def read_eqaime(path, langs=None):
    """Faktura şəklini → başlıq + sətirlər + koordinatlar."""

    gray = cv2.imread(path, cv2.IMREAD_GRAYSCALE)

    if gray is None:
        raise FileNotFoundError(f"Şəkil tapılmadı: {path}")

    gray = crop_paper(deskew(gray))
    xs, ys = find_grid(gray)

    if len(xs) != 15:
        raise ValueError(
            f"15 şaquli xətt gözlənilirdi, {len(xs)} tapıldı"
        )

    # 1. Qaimənin başlıq hissəsini oxu
    header_bottom = int(ys[0])
    header_img = gray[:header_bottom, :]

    if header_img.size > 0:
        header = pytesseract.image_to_string(
            header_img,
            lang=langs or LANGS,
            config="--psm 6"
        ).strip()
    else:
        header = ""

    # 2. Cədvəlin xanalarını oxu
    rows = []

    for r in range(2, len(ys) - 1):
        row = []

        for c in range(14):
            box = (xs[c], xs[c + 1], ys[r], ys[r + 1])

            row.append(dict(
                text=read_cell(
                    gray, *box,
                    numeric=c in NUM_COLS
                ),
                box=box
            ))

        rows.append(row)

    # 3. Bütün lazımi məlumatları qaytar
    return dict(
        header=header,
        rows=rows,
        xs=xs,
        ys=ys,
        gray=gray
    )
