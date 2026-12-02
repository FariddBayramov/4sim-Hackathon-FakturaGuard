# -*- coding: utf-8 -*-
"""
validator.py - yoxlayıcı agent. OCR-dan asılı DEYİL: yalnız çıxarılmış rəqəmlərə baxır.
LLM yox, adi kod! Bu, "AI səhv etsə nə olar?" sualının cavabıdır: yoxlama deterministikdir.
Qaydalar rəsmi e-qaimə formasının düsturlarından götürülüb.
"""
import difflib                       # standart kitabxana: oxşar sətirləri tapmaq (məhsul adını kataloqla uyğunlaşdırmaq)

TOL = 0.011                          # 1 qəpik yuvarlaqlaşdırma tolerantlığı
VAT = 0.18                           # ƏDV dərəcəsi
SPIKE = 3.0                          # kataloq qiymətindən neçə dəfə baha/ucuz şübhəlidir


def build_name_index(catalog):
    """Hər 3 dildəki ad → kataloq maddəsi (axtarış üçün lüğət)."""
    idx = {}
    for item in catalog:
        for nm in item["names"].values():
            idx[nm.lower()] = item
    return idx


def match_item(name, idx):
    """Adı kataloqda tapır (dəqiq və ya oxşar). OCR bir hərfi səhv oxuya bilər, ona görə oxşarlıq."""
    hit = difflib.get_close_matches(name.lower(), list(idx), n=1, cutoff=0.8)
    return idx[hit[0]] if hit else None


def check_invoice(inv, catalog, seen=None):
    """Bir fakturanı yoxlayır. Qaytarır: (status, tapıntılar). status: 'green' | 'yellow' | 'red'."""
    f = []                           # tapıntılar: (şiddət, kod, sətir, mesaj)
    add = lambda sev, code, line, msg: f.append(dict(sev=sev, code=code, line=line, msg=msg))
    idx = build_name_index(catalog)
    eq = inv["template"] == "eqaime"

    for ln in inv["lines"]:
        n = ln["no"]
        exp6 = round(ln["qty"] * ln["price"], 2)
        if abs(exp6 - ln["c6"]) > TOL:
            add("red", "line_total", n, f"Sətir {n}: {ln['qty']} × {ln['price']} = {exp6}, fakturada {ln['c6']}")
        if eq:
            if abs(ln["c10"] + ln["c11"] + ln["c12"] - ln["c9"]) > TOL:
                add("red", "base_split", n, f"Sətir {n}: ƏDV bazası (10+11+12) ümumi dəyərə (9) bərabər deyil")
            exp13 = round(ln["c10"] * VAT, 2)
            if abs(exp13 - ln["c13"]) > TOL:
                add("red", "vat", n, f"Sətir {n}: ƏDV {ln['c13']}, olmalı idi {exp13} (18%)")
            if abs(ln["c9"] + ln["c13"] - ln["c14"]) > TOL:
                add("red", "line_sum", n, f"Sətir {n}: yekun (14) = 9 + 13 deyil")
        item = match_item(ln["name"], idx)
        if item is None:
            add("yellow", "unknown_item", n, f"Sətir {n}: '{ln['name']}' kataloqda tapılmadı")
        else:
            ratio = ln["price"] / item["price"]
            if ratio > SPIKE or ratio < 1 / SPIKE:
                add("yellow", "price_spike", n, f"Sətir {n}: qiymət {ln['price']}, kataloqda təxminən {item['price']}")

    T = inv["totals"]
    if eq:
        for key, label in (("c9", "ƏDV-siz dəyər"), ("c13", "ƏDV"), ("c14", "yekun")):
            s = round(sum(l[key] for l in inv["lines"]), 2)
            if abs(s - T[key]) > TOL * 3:
                add("red", "grand_total" if key == "c14" else "total_" + key, None,
                    f"Sətirlərin cəmi ({label}) {s}, sənəddə {T[key]}")
    else:
        sub = round(sum(l["c6"] for l in inv["lines"]), 2)
        if abs(sub - T["c9"]) > TOL * 3:
            add("red", "line_total", None, f"Sətirlərin cəmi {sub}, sənəddə {T['c9']}")
        if abs(round(T["c9"] * VAT, 2) - T["c13"]) > TOL * 3:
            add("red", "vat", None, f"ƏDV {T['c13']}, olmalı idi {round(T['c9'] * VAT, 2)} (18%)")
        if abs(T["c9"] + T["c13"] - T["c14"]) > TOL * 3:
            add("red", "grand_total", None, f"Yekun {T['c14']}, olmalı idi {round(T['c9'] + T['c13'], 2)}")

    if seen is not None:             # dublikat: eyni təchizatçı + seriya + nömrə daha əvvəl gəlibmi?
        key = (inv["supplier"]["voen"], inv["series"], inv["number"])
        if key in seen:
            add("red", "duplicate", None, f"Dublikat: bu faktura artıq {seen[key]} kimi qəbul olunub")
        else:
            seen[key] = inv["id"]

    sev = {x["sev"] for x in f}
    return ("red" if "red" in sev else "yellow" if "yellow" in sev else "green"), f
