# -*- coding: utf-8 -*-
"""
orchestrator.py - AGENT ORKESTRATORU.

Fikir (bir LLM-ə hər şeyi etdirmək əvəzinə): bir orkestrator + konkret funksiyalı ALƏTLƏR.
Orkestrator hər addımda vəziyyətə (case) baxır və NÖVBƏTİ ADDIMI SEÇİR. Sabit ardıcıllıq yoxdur:
  - sənəd tanınmırsa            → birbaşa insana göndərir
  - düsturlar pozulubsa         → əvvəl xananı yenidən oxuyur (öz-düzəltmə), sonra yoxlayır
  - hər şey yaşıldırsa          → ERP cədvəlini hazırlayır
  - şübhə qalırsa               → insan yoxlamasına yönəldir və qərarı qeydə alır

DÜRÜSTLÜK: qərarları QAYDALAR verir (state machine), LLM yox. Bu, yoxlanıla bilən və deterministikdir.
Alətlərin içində LLM yoxdur, ona görə internet/API lazım deyil.
"""
import datetime as dt
import io

import cv2
import pandas as pd

from ocr_eqaime import crop_paper, deskew, find_grid, ocr_text
from pipeline import (CATALOG, extract_eqaime, needs_reread, reread_suspicious)
from validator import build_name_index, check_invoice, match_item

AGENTS = {
    "classify": "Document Agent",
    "extract": "Extraction Agent",
    "reread": "Extraction Agent · öz-düzəltmə",
    "validate": "Validation Agent",
    "map_erp": "ERP Mapping Agent",
    "route_human": "Human Review",
}
MAX_STEPS = 8


# ---------------------------------------------------------------- ALƏTLƏR
def classify_document(path):
    """Document Agent aləti: sənədin növünü təyin edir."""
    gray = crop_paper(deskew(cv2.imread(path, cv2.IMREAD_GRAYSCALE)))
    top = gray[: int(gray.shape[0] * 0.14)]
    text = ocr_text(top, "--psm 6").upper()
    if "QAIM" in text or "QAİM" in text or "ELEKTRON" in text:
        return "eqaime", "başlıqda 'ELEKTRON QAİMƏ-FAKTURA' tapıldı"
    try:
        xs, _ = find_grid(gray)
        if len(xs) == 15:
            return "eqaime", "14 sütunlu rəsmi e-qaimə cədvəl quruluşu tapıldı"
    except Exception:
        pass
    return "unknown", "tanınan şablon deyil (bu versiya yalnız e-qaimə-faktura oxuyur)"


def to_erp_df(inv, findings):
    """ERP Mapping aləti: çıxarılmış datanı ERP-yə hazır cədvələ çevirir."""
    idx = build_name_index(CATALOG)
    red = {f["line"] for f in findings if f["sev"] == "red" and f["line"] is not None}
    yel = {f["line"] for f in findings if f["sev"] == "yellow" and f["line"] is not None}
    rows = []
    for l in inv["lines"]:
        item = match_item(l["name"], idx)
        rows.append({
            "Təchizatçı": inv["supplier"]["name"], "Faktura №": f"{inv['series']} {inv['number']}".strip(),
            "Tarix": inv["date"], "Sətir №": l["no"], "Məhsul kodu": item["code"] if item else "",
            "Məhsul adı": item["names"]["az"] if item else l["name"], "Ölçü vahidi": l["unit"],
            "Miqdar": l["qty"], "Vahid qiyməti": l["price"], "ƏDV-siz məbləğ": l["c9"],
            "ƏDV": l["c13"], "Yekun": l["c14"],
            "Status": "YOXLA" if l["no"] in red else "DİQQƏT" if l["no"] in yel else "OK"})
    return pd.DataFrame(rows)


def to_excel_bytes(df):
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name="ERP")
    return buf.getvalue()


# ---------------------------------------------------------------- ORKESTRATOR
def log(case, action, why, result):
    case["trace"].append(dict(step=len(case["trace"]) + 1, agent=AGENTS[action], action=action,
                              why=why, result=result))


def next_action(case):
    """QƏRAR: vəziyyətə baxıb növbəti addımı seçir."""
    if case["template"] is None:
        return "classify"
    if case["template"] == "unknown":
        return "route_human" if not case["routed"] else "done"
    if case["invoice"] is None:
        return "extract"
    if not case["rechecked"] and needs_reread(case["invoice"]):
        return "reread"
    if case["status"] is None:
        return "validate"
    if case["status"] == "green":
        return "map_erp" if case["erp"] is None else "done"
    return "route_human" if not case["routed"] else "done"


def run(path, seen=None):
    """Bir faktura üçün agent axınını işlədir. seen: dublikat aşkarı üçün ümumi lüğət (session boyu saxla)."""
    case = dict(path=path, seen=seen, template=None, invoice=None, ocr=None, issues=[], findings=[], status=None,
                rechecked=False, erp=None, routed=False, review=None, decisions=[], trace=[], approved=False)
    for _ in range(MAX_STEPS):
        action = next_action(case)
        if action == "done":
            break
        if action == "classify":
            kind, why = classify_document(path)
            case["template"] = kind
            log(case, action, "sənədin növünü bilmək lazımdır", f"{kind}: {why}")
        elif action == "extract":
            case["ocr"], case["invoice"], case["issues"] = extract_eqaime(path)
            inv = case["invoice"]
            log(case, action, "e-qaimə tanındı, sahələri çıxarmaq lazımdır",
                f"{len(inv['lines'])} sətir, seriya {inv['series'] or '?'} № {inv['number'] or '?'}")
        elif action == "reread":
            bad = [l["no"] for l in case["invoice"]["lines"]]
            repairs = reread_suspicious(case["ocr"], case["invoice"])
            case["rechecked"] = True
            case["findings"] += repairs
            fixed = {r["line"] for r in repairs if r["line"] is not None}
            case["issues"] = [x for x in case["issues"] if x["line"] not in fixed]
            log(case, action, "rəsmi forma düsturları pozulub: ya OCR səhvi, ya sənəd səhvidir",
                f"{len(repairs)} xana düsturla təsdiqlənən variantla düzəldildi" if repairs
                else "uyğun alternativ oxunuş tapılmadı, olduğu kimi saxlanıldı")
        elif action == "validate":
            status, found = check_invoice(case["invoice"], CATALOG, case["seen"])
            if case["issues"] and status == "green":
                status = "yellow"
            case["status"] = status
            case["findings"] = found + case["issues"] + [f for f in case["findings"] if f["sev"] == "info"]
            n_red = sum(f["sev"] == "red" for f in case["findings"])
            log(case, action, "düsturlar, ƏDV, kataloq qiyməti və dublikat yoxlanılır",
                f"status {status.upper()}, {n_red} kritik tapıntı")
        elif action == "map_erp":
            case["erp"] = to_erp_df(case["invoice"], case["findings"])
            log(case, action, "hər şey yaşıldır, ERP-yə hazır cədvəl çıxarılır", f"{len(case['erp'])} sətir")
        elif action == "route_human":
            case["routed"] = True
            if case["template"] == "unknown":
                case["status"] = "yellow"
                case["review"] = ["Sənəd tanınmadı, əl ilə baxılmalıdır"]
            else:
                case["review"] = [f["msg"] for f in case["findings"] if f["sev"] in ("red", "yellow")]
                case["erp"] = to_erp_df(case["invoice"], case["findings"])
            log(case, action, "agent özü həll edə bilməyən şübhə var",
                f"{len(case['review'])} məsələ insana göndərildi")
    return case


def record_decision(case, decision, note="", who="operator"):
    """Human Review aləti: insanın qərarını vaxt möhrü ilə qeydə alır."""
    case["decisions"].append(dict(vaxt=dt.datetime.now().strftime("%H:%M:%S"), qərar=decision, qeyd=note, kim=who))
    case["approved"] = decision == "Təsdiq edildi"
    return case


# ---------------------------------------------------------------- GÖRÜNTÜ
def overlay(case, selected=None):
    """Şəkil üzərində: qırmızı = kritik, sarı = diqqət, mavi = agent düzəltdi, bənövşəyi qalın = seçilmiş sətir."""
    if case.get("ocr") is None:
        return None
    img = cv2.cvtColor(case["ocr"]["gray"], cv2.COLOR_GRAY2BGR)
    rows = case["ocr"]["rows"][:-1]
    color = {}
    for f in case["findings"]:
        if f["line"] is None:
            continue
        c = {"red": (0, 0, 220), "yellow": (0, 170, 255), "info": (200, 120, 0)}[f["sev"]]
        if color.get(f["line"]) != (0, 0, 220):
            color[f["line"]] = c
    for i, cells in enumerate(rows, start=1):
        x0, y0, x1, y1 = cells[0]["box"][0], cells[0]["box"][2], cells[-1]["box"][1], cells[0]["box"][3]
        if i in color:
            ov = img.copy()
            cv2.rectangle(ov, (int(x0), int(y0)), (int(x1), int(y1)), color[i], -1)
            img = cv2.addWeighted(ov, 0.18, img, 0.82, 0)
            cv2.rectangle(img, (int(x0), int(y0)), (int(x1), int(y1)), color[i], 3)
        if selected == i:
            cv2.rectangle(img, (int(x0) - 3, int(y0) - 3), (int(x1) + 3, int(y1) + 3), (200, 0, 160), 6)
    return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
