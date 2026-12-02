# -*- coding: utf-8 -*-
"""
pipeline.py - agent axını: ŞƏKİL → (oxu) → (çıxar) → (yoxla) → STATUS.
Hər addım ayrı "alətdir"; agent onları ardıcıl çağırır və izini (trace) saxlayır.
"""
import itertools     # product: bütün mümkün variant kombinasiyalarını sınamaq üçün
import json
import re

import cv2
import pytesseract

from ocr_eqaime import read_eqaime, to_num
from validator import check_invoice

CATALOG = json.load(open("data/catalog.json", encoding="utf-8"))

# e-qaimə sütun nömrəsi (0-dan) → sahə adı
COLS = {0: "no", 1: "name", 2: "unit", 3: "qty", 4: "price", 5: "c6", 8: "c9",
        9: "c10", 10: "c11", 11: "c12", 12: "c13", 13: "c14"}
ZERO_OK = {"c10", "c11", "c12", "c13"}       # bu xanalar boş ola bilər (= 0)
NUM_KEYS = ["qty", "price", "c6", "c9", "c10", "c11", "c12", "c13", "c14"]
KEY2COL = {v: k for k, v in COLS.items()}
TOL = 0.011


# ---------- ÖZ-DÜZƏLTMƏ: şübhəli xananı bir neçə üsulla yenidən oxu ----------
def alt_reads(gray, box, initial):
    """Xananı 4 fərqli ön emalla yenidən oxuyur və NAMİZƏD dəyərlər siyahısı qaytarır.
    Yalnız OXUNMUŞ dəyərlər namizəd olur, heç nə uydurulmur."""
    x0, x1, y0, y1 = box
    crop = gray[int(y0) + 5:int(y1) - 5, int(x0) + 5:int(x1) - 5]
    if crop.size == 0:
        return [initial]
    up = lambda im, f: cv2.resize(im, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    _, ink = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ys_, xs_ = (ink > 0).nonzero()
    tight = crop[max(ys_.min() - 4, 0):ys_.max() + 5, max(xs_.min() - 4, 0):xs_.max() + 5] if len(xs_) else crop
    sharp = cv2.addWeighted(up(crop, 3), 1.8, cv2.GaussianBlur(up(crop, 3), (0, 0), 3), -0.8, 0)
    views = [(up(crop, 1.5), 7), (cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1], 7),
             (up(crop, 2.5), 7), (up(crop, 4), 7), (up(tight, 3), 8), (up(tight, 3), 7), (sharp, 7),
             (cv2.adaptiveThreshold(up(crop, 2), 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 10), 7)]
    cands = [initial]
    for im, psm in views:
        im = cv2.copyMakeBorder(im, 15, 15, 15, 15, cv2.BORDER_CONSTANT, value=255)
        t = pytesseract.image_to_string(
            im, lang="eng", config=f"--psm {psm} -c tessedit_char_whitelist=0123456789.,").strip()
        v = to_num(t)
        if v is not None and v not in cands:
            cands.append(v)
    return cands


def line_ok(l):
    """Rəsmi forma düsturları: 6=4×5; 10+11+12=9; 13=10×0,18; 14=9+13."""
    return (abs(l["qty"] * l["price"] - l["c6"]) <= TOL and abs(l["c10"] + l["c11"] + l["c12"] - l["c9"]) <= TOL
            and abs(l["c10"] * 0.18 - l["c13"]) <= TOL and abs(l["c9"] + l["c13"] - l["c14"]) <= TOL)


def try_repair(base, cands, ok_fn, max_amb=7):
    """Namizədlərin kombinasiyalarından düsturları ödəyən və ƏN AZ dəyişiklik edəni seçir."""
    amb = [k for k in cands if len(cands[k]) > 1]
    if not amb or len(amb) > max_amb:
        return None
    best = None
    for combo in itertools.product(*[cands[k] for k in amb]):
        trial = dict(base)
        trial.update(dict(zip(amb, combo)))
        if ok_fn(trial):
            changes = sum(1 for k, v in zip(amb, combo) if v != base[k])
            if best is None or changes < best[0]:
                best = (changes, trial)
    return best[1] if best and best[0] > 0 else None


def parse_header(text):
    """Başlıq mətnindən seriya, nömrə, tarix, təchizatçı adını regex ilə çıxarır."""
    series = re.search(r"Seriya\s+([A-Z]{1,4}\d{3,6})", text)
    number = re.search(r"(?:No|N[oº°]|№)\s*[:.]?\s*(\d{6,8})", text) or re.search(r"\b(\d{8})\b", text)
    date = re.search(r"\d{2}\.\d{2}\.\d{4}", text)
    names = re.findall(r"([^\W\d_][^\n\[\]|]*?MMC)", text)
    return dict(series=series.group(1) if series else "", number=number.group(1) if number else "",
                date=date.group(0) if date else "", supplier=names[0].strip() if names else "")


def to_row(cells):
    """OCR xanalarını bir sətir lüğətinə çevirir; oxunmayan xanaları qeyd edir."""
    ln, bad = {}, []
    for c, key in COLS.items():
        txt = cells[c]["text"]
        if key in ("name", "unit"):
            ln[key] = txt
        elif key == "no":
            ln[key] = int(re.sub(r"\D", "", txt) or 0)
        else:
            v = to_num(txt)
            if v is None:
                if key not in ZERO_OK:
                    bad.append(key)
                v = 0.0
            ln[key] = v
    return ln, bad


def extract_eqaime(path):
    """ALƏT: Extraction. Şəkli oxuyur və sahələri strukturlaşdırır (hələ yoxlama/düzəltmə yoxdur)."""
    res = read_eqaime(path)
    hdr = parse_header(res["header"])
    lines, issues = [], []
    for i, cells in enumerate(res["rows"][:-1], start=1):
        ln, bad = to_row(cells)
        ln["no"] = i                          # sətir nömrəsi OCR-dan yox, mövqeyindən (səhv oxuna bilməz)
        lines.append(ln)
        for b in bad:
            issues.append(dict(sev="yellow", code="unreadable", line=i, msg=f"Sətir {i}: '{b}' xanası oxunmadı"))
    tc = res["rows"][-1]
    totals = dict(c9=to_num(tc[8]["text"]) or 0.0, c13=to_num(tc[12]["text"]) or 0.0,
                  c14=to_num(tc[13]["text"]) or 0.0)
    inv = dict(id=path, template="eqaime", series=hdr["series"], number=hdr["number"], date=hdr["date"],
               supplier=dict(name=hdr["supplier"], voen=""), lines=lines, totals=totals)
    return res, inv, issues


def totals_sums(inv):
    return {k: round(sum(l[k] for l in inv["lines"]) , 2) for k in ("c9", "c13", "c14")}


def needs_reread(inv):
    """Düsturlar pozulubsa (sətir və ya yekun), yenidən oxumaq lazımdır."""
    sums = totals_sums(inv)
    return (any(not line_ok(l) for l in inv["lines"])
            or any(abs(sums[k] - inv["totals"][k]) > 3 * TOL for k in sums))


def reread_suspicious(res, inv):
    """ALƏT: öz-düzəltmə. Şübhəli xanaları 8 üsulla yenidən oxuyur; düsturla təsdiqlənən OXUNMUŞ
    variantı seçir. Heç nə uydurmur: uyğun variant yoxdursa, olduğu kimi qalır (insana gedəcək)."""
    repairs = []
    for ln, cells in zip(inv["lines"], res["rows"][:-1]):
        if line_ok(ln):
            continue
        cands = {k: alt_reads(res["gray"], cells[KEY2COL[k]]["box"], ln[k]) for k in NUM_KEYS}
        fixed = try_repair(ln, cands, line_ok)
        if fixed:
            diff = {k: (ln[k], fixed[k]) for k in NUM_KEYS if fixed[k] != ln[k]}
            ln.update(fixed)
            repairs.append(dict(sev="info", code="ocr_repaired", line=ln["no"],
                                msg=f"Sətir {ln['no']}: OCR səhvi düzəldildi {diff} (digər oxunuşlar düsturla təsdiqləndi)"))
    sums, totals = totals_sums(inv), inv["totals"]
    if any(abs(sums[k] - totals[k]) > 3 * TOL for k in sums):
        tc = res["rows"][-1]
        cands = {k: alt_reads(res["gray"], tc[KEY2COL[k]]["box"], totals[k]) for k in sums}
        fixed = try_repair(totals, cands, lambda t: all(abs(sums[k] - t[k]) <= 3 * TOL for k in sums), max_amb=3)
        if fixed:
            repairs.append(dict(sev="info", code="ocr_repaired", line=None,
                                msg=f"Yekun sətri: OCR səhvi düzəldildi {totals} → {fixed}"))
            totals.update(fixed)
    return repairs


def process_eqaime(path, seen=None):
    """Köhnə uyğunluq üçün: alətləri sabit ardıcıllıqla çağırır (testlər bunu istifadə edir).
    Real agent axını orchestrator.py-dadır: orada ardıcıllığı qərar seçir."""
    trace = ["Şəkil oxunur, əyrilik düzəldilir, cədvəl xətləri tapılır"]
    res, inv, issues = extract_eqaime(path)
    trace.append(f"Cədvəl tapıldı: {len(inv['lines'])} sətir, 14 sütun")
    repairs = reread_suspicious(res, inv)
    status, found = check_invoice(inv, CATALOG, seen)
    fixed_lines = {r["line"] for r in repairs if r["line"] is not None}
    issues = [x for x in issues if x["line"] not in fixed_lines]
    if issues and status == "green":
        status = "yellow"
    trace.append(f"Nəticə: {status.upper()}")
    return dict(status=status, findings=found + issues + repairs, invoice=inv, trace=trace, ocr=res)
