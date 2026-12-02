# -*- coding: utf-8 -*-
"""
fg_tools.py - FakturaGuard ALƏTLƏRİ (agentin əlləri).

Claude Code agenti bu funksiyaları iki yolla çağırır:
  1) MCP vasitəsilə (fakturaguard_mcp.py, .mcp.json)    ← əsas yol
  2) Terminaldan:  py fg_tools.py <əmr> <şəkil> [...]    ← MCP işləməsə ehtiyat yol

Hər faktura üçün vəziyyət work/<ad>.json faylında saxlanılır, ona görə alətlər
ayrı-ayrı çağırışlarda bir-birinin nəticəsini görür. Hər alət JSON qaytarır.

DÜRÜSTLÜK QAYDASI: alətlər heç bir rəqəm uydurmur. Rəqəm ya OCR-dan, ya da agentin
şəkildə gördüyündən gəlir və HƏR İKİ halda rəsmi forma düsturları ilə təsdiqlənməlidir.
"""
import datetime as dt
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)                      # pipeline.py data/catalog.json-u nisbi yolla oxuyur

import cv2                          # noqa: E402

from ocr_eqaime import crop_paper, deskew  # noqa: E402
from orchestrator import classify_document, to_erp_df  # noqa: E402
from pipeline import (CATALOG, KEY2COL, NUM_KEYS, TOL, extract_eqaime, line_ok,  # noqa: E402
                      reread_suspicious, totals_sums)
from validator import build_name_index, check_invoice, match_item  # noqa: E402

WORK, OUT, MEM = "work", "output", "memory"
LEDGER = os.path.join(MEM, "ledger.json")
FIELDS = {"qty": "4 miqdar", "price": "5 vahid qiyməti", "c6": "6 məbləğ", "c9": "9 ƏDV-siz dəyər",
          "c10": "10 ƏDV-yə cəlb olunan", "c11": "11 ƏDV-yə cəlb olunmayan", "c12": "12 ƏDV-dən azad",
          "c13": "13 ƏDV 18%", "c14": "14 yekun"}


# ---------------------------------------------------------------- köməkçilər
def _stem(image):
    return os.path.splitext(os.path.basename(image))[0]


def _state_path(image):
    return os.path.join(WORK, _stem(image) + ".json")


def _plain(x):
    """numpy tiplərini adi Python tiplərinə çevirir (JSON üçün)."""
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if hasattr(x, "item"):
        return x.item()
    return x


def _load(image):
    p = _state_path(image)
    if not os.path.exists(p):
        raise FileNotFoundError(f"{image} hələ oxunmayıb. Əvvəl extract_invoice çağır.")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _save(st):
    os.makedirs(WORK, exist_ok=True)
    with open(_state_path(st["image"]), "w", encoding="utf-8") as f:
        json.dump(_plain(st), f, ensure_ascii=False, indent=1)


def _log(st, tool, result):
    st["log"].append(dict(vaxt=dt.datetime.now().strftime("%H:%M:%S"), alət=tool, nəticə=result))


def _gray(image):
    """read_eqaime ilə eyni ön emal (deterministikdir, ona görə xana koordinatları uyğun gəlir)."""
    g = cv2.imread(image, cv2.IMREAD_GRAYSCALE)
    if g is None:
        raise FileNotFoundError(f"Şəkil tapılmadı: {image}")
    return crop_paper(deskew(g))


def _line_errors(ln):
    """Bir sətirdə hansı rəsmi düstur pozulub?"""
    e = []
    if abs(ln["qty"] * ln["price"] - ln["c6"]) > TOL:
        e.append(f"6 = 4×5 pozulub ({ln['qty']} × {ln['price']} ≠ {ln['c6']})")
    if abs(ln["c10"] + ln["c11"] + ln["c12"] - ln["c9"]) > TOL:
        e.append("9 = 10+11+12 pozulub")
    if abs(ln["c10"] * 0.18 - ln["c13"]) > TOL:
        e.append(f"13 = 10×0,18 pozulub (olmalı: {round(ln['c10'] * 0.18, 2)}, var: {ln['c13']})")
    if abs(ln["c9"] + ln["c13"] - ln["c14"]) > TOL:
        e.append("14 = 9+13 pozulub")
    return e


def _totals_errors(inv):
    sums = totals_sums(inv)
    return [f"Yekun '{k}': sətirlərin cəmi {sums[k]}, sənəddə {inv['totals'][k]}"
            for k in sums if abs(sums[k] - inv["totals"][k]) > 3 * TOL]


def _ledger():
    if not os.path.exists(LEDGER):
        return []
    with open(LEDGER, encoding="utf-8") as f:
        return json.load(f)


def _summary(st):
    inv = st["inv"]
    lines = [dict(no=l["no"], ad=l["name"], vahid=l["unit"], miqdar=l["qty"], qiymət=l["price"],
                  c6=l["c6"], c9=l["c9"], c10=l["c10"], c11=l["c11"], c12=l["c12"], c13=l["c13"], c14=l["c14"], düstur_xətaları=_line_errors(l))
             for l in inv["lines"]]
    return dict(image=st["image"], təchizatçı=inv["supplier"]["name"], seriya=inv["series"],
                nömrə=inv["number"], tarix=inv["date"], sətir_sayı=len(lines), sətirlər=lines,
                yekunlar=inv["totals"], yekun_xətaları=_totals_errors(inv),
                oxunmayan_xanalar=[i["msg"] for i in st["issues"]],
                düzəlişlər=[c["msg"] for c in st["corrections"]])


# ---------------------------------------------------------------- ALƏTLƏR
def classify(image):
    """Sənədin növünü təyin edir: 'eqaime' və ya 'unknown'."""
    kind, why = classify_document(image)
    return dict(image=image, template=kind, səbəb=why)


def extract(image):
    """Şəkli OCR ilə oxuyur, xanaları strukturlaşdırır, vəziyyəti work/-də saxlayır."""
    res, inv, issues = extract_eqaime(image)
    boxes = [[c["box"] for c in row] for row in res["rows"]]
    st = dict(image=image, inv=inv, issues=issues, corrections=[], boxes=boxes,
              xs=res["xs"], ys=res["ys"], log=[])
    _log(st, "extract_invoice", f"{len(inv['lines'])} sətir oxundu")
    _save(st)
    return _summary(st)


def show(image):
    """Cari vəziyyəti göstərir (oxunmuş dəyərlər, düstur xətaları, düzəlişlər). Heç nəyi dəyişmir."""
    st = _load(image)
    out = _summary(st)
    out["log"] = st["log"]
    return out


def reread(image):
    """Öz-düzəltmə: düsturu pozulan xanaları 8 fərqli üsulla yenidən oxuyur.
    Yalnız düsturları ödəyən OXUNMUŞ variantı qəbul edir."""
    st = _load(image)
    res = dict(gray=_gray(image), rows=[[dict(box=b) for b in row] for row in st["boxes"]])
    repairs = reread_suspicious(res, st["inv"])
    fixed = {r["line"] for r in repairs if r["line"] is not None}
    st["issues"] = [x for x in st["issues"] if x["line"] not in fixed]
    st["corrections"] += [dict(r, source="ocr_reread") for r in repairs]
    _log(st, "reread_cells", f"{len(repairs)} düzəliş")
    _save(st)
    return dict(düzəlişlər=[r["msg"] for r in repairs],
                hələ_pozuq_sətirlər=[l["no"] for l in st["inv"]["lines"] if not line_ok(l)],
                yekun_xətaları=_totals_errors(st["inv"]))


def crop_row(image, line):
    """Sətrin (və ya 'total' = yekun sətri) böyüdülmüş şəklini work/crops/-a yazır.
    Agent bu şəkli Read aləti ilə açıb rəqəmləri GÖZLƏ yoxlaya bilər."""
    st = _load(image)
    gray = _gray(image)
    boxes = st["boxes"]
    row = boxes[-1] if str(line).lower() in ("total", "yekun", "0") else boxes[int(line) - 1]
    xs, ys = st["xs"], st["ys"]
    x0, x1, y0, y1 = int(xs[0]), int(xs[-1]), int(row[0][2]), int(row[0][3])
    head = gray[int(ys[0]):int(ys[2]), x0:x1]          # sütun başlıqları + nömrələri
    body = gray[y0 - 2:y1 + 2, x0:x1]
    img = cv2.vconcat([head, body])
    img = cv2.resize(img, None, fx=1.6, fy=1.6, interpolation=cv2.INTER_CUBIC)
    os.makedirs(os.path.join(WORK, "crops"), exist_ok=True)
    p = os.path.join(WORK, "crops", f"{_stem(image)}_row_{line}.png")
    cv2.imwrite(p, img)
    return dict(crop=p.replace("\\", "/"), qeyd="Read aləti ilə aç. Sütunlar: 1 №, 2 ad, 3 vahid, 4 miqdar, "
                "5 qiymət, 6 məbləğ, 7 aksiz %, 8 aksiz, 9 ƏDV-siz, 10 ƏDV-yə cəlb, 11 cəlb olunmayan, "
                "12 azad, 13 ƏDV, 14 yekun")


def crop_header(image):
    """Fakturanın başlıq hissəsini (seriya, nömrə, tarix, təchizatçı, VÖEN) work/crops/-a yazır."""
    st = _load(image)
    gray = _gray(image)
    img = gray[:int(st["ys"][0]), :]
    os.makedirs(os.path.join(WORK, "crops"), exist_ok=True)
    p = os.path.join(WORK, "crops", f"{_stem(image)}_header.png")
    cv2.imwrite(p, img)
    return dict(crop=p.replace("\\", "/"), cari=dict(supplier=st["inv"]["supplier"]["name"],
                voen=st["inv"]["supplier"]["voen"], series=st["inv"]["series"],
                number=st["inv"]["number"], date=st["inv"]["date"]))


def set_header(image, field, value, reason):
    """Başlıq sahəsini agentin şəkildə gördüyü dəyərlə düzəldir.
    field: supplier | voen | series | number | date. Düsturla yoxlanılmır, ona görə hesabatda
    'agent gördü' kimi qeyd olunur və auditor ayrıca yoxlamalıdır."""
    st = _load(image)
    inv = st["inv"]
    if field not in ("supplier", "voen", "series", "number", "date"):
        return dict(qəbul=False, səbəb="field: supplier | voen | series | number | date")
    if field == "voen" and not (value.isdigit() and len(value) == 10):
        return dict(qəbul=False, səbəb="VÖEN 10 rəqəmdən ibarət olmalıdır")
    if field in ("supplier", "voen"):
        old = inv["supplier"]["name" if field == "supplier" else "voen"]
        inv["supplier"]["name" if field == "supplier" else "voen"] = value
    else:
        old, inv[field] = inv[field], value
    msg = f"Başlıq '{field}': '{old}' → '{value}' (agent şəkildə gördü). Səbəb: {reason}"
    st["corrections"].append(dict(sev="info", code="agent_header_fix", line=None, msg=msg, source="agent_vision"))
    _log(st, "set_header", msg)
    _save(st)
    return dict(qəbul=True, mesaj=msg)


def set_cells(image, line, values, reason):
    """Agentin şəkildə GÖRDÜYÜ dəyərləri bir sətirə yazır: values = {"c6": 2.39, "c13": 0.43, ...}.
    YALNIZ bütün rəsmi düsturlar bundan sonra ödənirsə qəbul olunur; əks halda heç nə dəyişmir
    (agent rəqəm uydura bilməz). line: sətir nömrəsi və ya 'total' (yekun sətri)."""
    st = _load(image)
    inv = st["inv"]
    if isinstance(values, str):
        values = json.loads(values)
    is_total = str(line).lower() in ("total", "yekun", "0")
    allowed = ("c9", "c13", "c14") if is_total else NUM_KEYS
    bad = [k for k in values if k not in allowed]
    if bad or not values:
        return dict(qəbul=False, səbəb=f"İcazəli sahələr: {list(allowed)}; səhv: {bad}")
    values = {k: float(v) for k, v in values.items()}
    if is_total:
        old = {k: inv["totals"][k] for k in values}
        ok = not _totals_errors(dict(inv, totals=dict(inv["totals"], **values)))
        target = "Yekun sətri"
    else:
        ln = next((l for l in inv["lines"] if l["no"] == int(line)), None)
        if ln is None:
            return dict(qəbul=False, səbəb=f"{line} nömrəli sətir yoxdur")
        old = {k: ln[k] for k in values}
        trial = dict(ln, **values)
        ok = line_ok(trial)
        target = f"Sətir {line}"
    change = ", ".join(f"{FIELDS[k]}: {old[k]} → {values[k]}" for k in values if abs(old[k] - values[k]) > 1e-9) \
        or "dəyərlər şəkillə eynidir, dəyişiklik yoxdur"
    if not ok:
        left = _totals_errors(dict(inv, totals=dict(inv["totals"], **values))) if is_total else _line_errors(trial)
        _log(st, "set_cells", f"RƏDD: {target}: {change}")
        _save(st)
        return dict(qəbul=False, qalan_xətalar=left,
                    səbəb="Bu dəyərlərlə rəsmi düsturlar ödənmir, heç nə dəyişmədi. Başqa xananı da yoxla; "
                          "şəkildə gördüyün dəyərlər düzdürsə, səhv sənədin özündədir → insana göndər.")
    if is_total:
        inv["totals"].update(values)
    else:
        ln.update(values)
        st["issues"] = [x for x in st["issues"] if x["line"] != int(line)]
    msg = f"{target}: {change} (agent şəkildə gördü, düsturla təsdiqləndi). Səbəb: {reason}"
    st["corrections"].append(dict(sev="info", code="agent_vision_fix", line=None if is_total else int(line),
                                  msg=msg, source="agent_vision"))
    _log(st, "set_cells", msg)
    _save(st)
    return dict(qəbul=True, mesaj=msg, yekun_xətaları=_totals_errors(inv))


def set_text(image, line, field, value, reason):
    """Sətirdə mətn sahəsini (field: name | unit) şəkildə GÖRDÜYÜN dəyərlə düzəldir.
    Yoxlama: ad kataloqdakı məhsulla, vahid həmin məhsulun ölçü vahidi ilə uyğun gəlməlidir.
    Kataloqda yoxdursa, dəyişiklik qəbul olunur, amma 'kataloqda yoxdur' kimi qeyd edilir."""
    st = _load(image)
    if field not in ("name", "unit"):
        return dict(qəbul=False, səbəb="field: name | unit")
    ln = next((l for l in st["inv"]["lines"] if l["no"] == int(line)), None)
    if ln is None:
        return dict(qəbul=False, səbəb=f"{line} nömrəli sətir yoxdur")
    value = value.strip()
    item = match_item(value if field == "name" else ln["name"], build_name_index(CATALOG))
    if field == "name":
        exact = any(value.lower() == n.lower() for it in CATALOG for n in it["names"].values())
        check = (f"kataloqda var ({item['code']})" if exact else
                 f"kataloqda dəqiq yoxdur, ən yaxını: '{item['names']['az']}'" if item else "kataloqda yoxdur")
    else:
        units = [u.lower() for u in item["units"].values()] if item else []
        if units and value.lower() not in units:
            return dict(qəbul=False, səbəb=f"'{ln['name']}' üçün kataloq vahidləri: {list(item['units'].values())}. "
                        "Şəkildə başqa vahid görürsənsə, bu tapıntıdır → hesabatda qeyd et.")
        check = "kataloq vahidi ilə uyğundur" if units else "məhsul kataloqda yoxdur, vahid yoxlanılmadı"
    old = ln[field]
    ln[field] = value
    msg = f"Sətir {line}: '{'ad' if field == 'name' else 'vahid'}' '{old}' → '{value}' (agent şəkildə gördü; {check}). Səbəb: {reason}"
    st["corrections"].append(dict(sev="info", code="agent_text_fix", line=int(line), msg=msg, source="agent_vision"))
    _log(st, "set_text", msg)
    _save(st)
    return dict(qəbul=True, mesaj=msg)


def validate(image):
    """Deterministik yoxlama: düsturlar, ƏDV 18%, kataloq qiyməti, dublikat (memory/ledger.json).
    Heç nəyi dəyişmir (readonly)."""
    st = _load(image)
    seen = {(e["voen"], e["series"], e["number"]): e["image"]
            for e in _ledger() if e["image"] != image}
    status, found = check_invoice(st["inv"], CATALOG, seen)
    issues = st["issues"]
    if issues and status == "green":
        status = "yellow"
    findings = found + issues
    return dict(status=status,
                kritik=[f["msg"] for f in findings if f["sev"] == "red"],
                diqqət=[f["msg"] for f in findings if f["sev"] == "yellow"],
                düzəlişlər=[c["msg"] for c in st["corrections"]])


def export(image, decision, note=""):
    """ERP Excel faylını output/-a yazır və fakturanı memory/ledger.json-a əlavə edir.
    decision: 'auto_green' | 'human_approved' | 'human_rejected' | 'needs_review'."""
    allowed = ("auto_green", "human_approved", "human_rejected", "needs_review")
    if decision not in allowed:
        return dict(ok=False, səbəb=f"decision bunlardan biri olmalıdır: {allowed}")
    v = validate(image)
    if decision == "auto_green" and v["status"] != "green":
        return dict(ok=False, səbəb=f"Status {v['status'].upper()}: avtomatik təsdiq yalnız YAŞIL üçündür. "
                    "İnsan qərarı lazımdır.")
    st = _load(image)
    st_findings = check_invoice(st["inv"], CATALOG, None)[1] + st["issues"]
    path = None
    if decision != "human_rejected":
        os.makedirs(OUT, exist_ok=True)
        path = os.path.join(OUT, f"{_stem(image)}_ERP.xlsx")
        to_erp_df(st["inv"], st_findings).to_excel(path, index=False, sheet_name="ERP")
    led = [e for e in _ledger() if e["image"] != image]
    inv = st["inv"]
    led.append(dict(image=image, supplier=inv["supplier"]["name"], voen=inv["supplier"]["voen"],
                    series=inv["series"], number=inv["number"], date=inv["date"], total=inv["totals"]["c14"],
                    status=v["status"], decision=decision, note=note,
                    vaxt=dt.datetime.now().strftime("%Y-%m-%d %H:%M")))
    os.makedirs(MEM, exist_ok=True)
    with open(LEDGER, "w", encoding="utf-8") as f:
        json.dump(led, f, ensure_ascii=False, indent=1)
    _log(st, "export_erp", f"{decision} → {path}")
    _save(st)
    return dict(ok=True, excel=path.replace("\\", "/") if path else None, ledger=LEDGER, status=v["status"])


def history(supplier=""):
    """memory/ledger.json-dan əvvəlki fakturalar (təchizatçı adına görə süzmək olar)."""
    return [e for e in _ledger() if supplier.lower() in (e.get("supplier") or "").lower()]


# ---------------------------------------------------------------- terminal (ehtiyat yol)
CLI = {"classify": classify, "extract": extract, "show": show, "reread": reread, "crop": crop_row, "header": crop_header, "sethead": set_header, "settext": set_text,
       "set": lambda img, line, *kv: set_cells(img, line, {k: v for k, v in (x.split("=") for x in kv[:-1])}, kv[-1]), "validate": validate, "export": export, "history": history}

if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2 or sys.argv[1] not in CLI:
        print("İstifadə: py fg_tools.py <" + "|".join(CLI) + "> <şəkil> [arqumentlər]")
        print("  set:    py fg_tools.py set <şəkil> <sətir|total> c6=2.39 c13=0.43 \"<səbəb>\"")
        print("  sethead: py fg_tools.py sethead <şəkil> <supplier|voen|series|number|date> <dəyər> \"<səbəb>\"")
        print("  settext: py fg_tools.py settext <şəkil> <sətir> <name|unit> <dəyər> \"<səbəb>\"")
        print("  export: py fg_tools.py export <şəkil> <auto_green|human_approved|human_rejected|needs_review> [qeyd]")
        sys.exit(1)
    print(json.dumps(_plain(CLI[sys.argv[1]](*sys.argv[2:])), ensure_ascii=False, indent=1))
