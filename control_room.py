# -*- coding: utf-8 -*-
"""
control_room.py - FakturaGuard NƏZARƏT OTAĞI (demo paneli).

Agentlər Claude Code-da işləyir; bu panel onların işini CANLI göstərir:
  - növbədəki fakturalar və statusları
  - faktura şəkli üzərində düzəlişlər (rəngli) və qərar möhürü
  - agent komandasının canlı izi (work/activity.jsonl)
  - operatorun qərarı: Təsdiq et / Rədd et (memory/ledger.json-a yazılır)
  - jurnal, hesabatlar, təchizatçıya məktub qaralamaları

İşə sal:  py control_room.py          (brauzerdə http://localhost:8765 açılır)
Əlavə paket lazım deyil (yalnız layihənin öz kitabxanaları: opencv, pandas).
"""
import datetime as dt
import glob
import json
import zipfile
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2

import fg_tools as fg      # os.chdir(layihə qovluğu) burada olur
from orchestrator import to_erp_df
from pipeline import line_ok
from validator import build_name_index, check_invoice, match_item

PORT = int(os.environ.get("FG_PORT", "8765"))
IMG_DIR = os.path.join("data", "images")
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "control_room.html")
EXTS = (".png", ".jpg", ".jpeg")
APPROVED = ("auto_green", "human_approved")
LIFECYCLE = os.path.join("memory", "lifecycle.json")
PAY_TERMS_DAYS = int(os.environ.get("FG_PAY_DAYS", "30"))
FLOW_OK = [("erp", "ERP-yə ixrac edildi"), ("etaxes", "e-taxes.gov.az-da qəbul edildi"),
           ("payment", "Ödəniş reyestrinə əlavə edildi"), ("paid", "Ödənildi"), ("archive", "Arxivləşdirildi")]
FLOW_NO = [("letter", "Təchizatçıya məktub göndərildi"), ("archive", "Arxivləşdirildi")]
_gray_cache, _png_cache, _val_cache = {}, {}, {}
_lock = threading.Lock()


# ------------------------------------------------------------------ köməkçilər
def stem_of(p):
    return os.path.splitext(os.path.basename(p.replace("\\", "/")))[0]


def mtime(p):
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0.0


def read_json(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def images():
    out = {}
    for p in sorted(glob.glob(os.path.join(IMG_DIR, "*"))):
        if p.lower().endswith(EXTS):
            out[stem_of(p)] = p.replace("\\", "/")
    return out


def ledger_by_stem():
    led = {}
    for e in fg._ledger():
        led[stem_of(e["image"])] = e          # sonuncu qalib gəlir
    return led


def state(stem):
    return read_json(os.path.join("work", stem + ".json"), None)


def gray_for(image):
    key = (image, mtime(image))
    with _lock:
        if key not in _gray_cache:
            _gray_cache.clear() if len(_gray_cache) > 12 else None
            _gray_cache[key] = fg._gray(image)
        return _gray_cache[key]


def validation(stem, st):
    key = (stem, mtime(os.path.join("work", stem + ".json")), mtime(fg.LEDGER))
    if key not in _val_cache:
        try:
            _val_cache[key] = fg.validate(st["image"])
        except Exception as e:  # noqa: BLE001
            _val_cache[key] = dict(status="yellow", kritik=[], diqqət=[str(e)], düzəlişlər=[])
    return _val_cache[key]


def activity(limit=400):
    path = os.path.join("work", "activity.jsonl")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()[-limit:]
    except OSError:
        return []
    recs = []
    for ln in lines:
        try:
            recs.append(json.loads(ln))
        except ValueError:
            pass
    events, open_ = [], {}
    for r in recs:
        if "ts" not in r:
            try:
                r["ts"] = time.mktime(time.strptime(r["t"], "%Y-%m-%dT%H:%M:%S"))
            except (KeyError, ValueError):
                r["ts"] = 0.0
        r["hm"] = time.strftime("%H:%M:%S", time.localtime(r["ts"]))
        key = (r["tool"].replace(":start", ""), r.get("image", ""), r.get("agent", ""))
        if r["tool"].endswith(":start"):
            open_[key] = r
        else:
            open_.pop(key, None)
            events.append(dict(r, running=False))
    now = time.time()
    for k, r in open_.items():
        if now - r["ts"] < 600:                                  # 10 dəqiqədən köhnə "başladı" = ilişib
            events.append(dict(r, tool=k[0], running=True, result="işləyir…"))
    events.sort(key=lambda e: e["ts"])
    return events


def drafts():
    out = []
    for p in sorted(glob.glob(os.path.join("drafts", "*.md")), key=mtime, reverse=True):
        out.append(dict(name=os.path.basename(p), stem=os.path.basename(p).split("_mektub")[0].replace(".md", ""),
                        mtime=mtime(p)))
    return out


# ------------------------------------------------------------------ API
def lifecycle():
    return read_json(LIFECYCLE, {})


def flow_for(decision):
    return FLOW_OK if decision in APPROVED else FLOW_NO if decision == "human_rejected" else []


def log_activity(image, agent, tool, result, args=None):
    os.makedirs("work", exist_ok=True)
    rec = dict(t=time.strftime("%Y-%m-%dT%H:%M:%S"), ts=time.time(), tool=tool, image=image, agent=agent,
               args=args or {}, ok=True, result=result)
    with open(os.path.join("work", "activity.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def api_state(scope_stem=None):
    imgs, led = images(), ledger_by_stem()
    acts = activity(2000)
    life = lifecycle()
    now = time.time()
    last_by_stem = {}
    for e in acts:
        if e.get("image"):
            last_by_stem[stem_of(e["image"])] = e["ts"]
    rows = []
    for stem, path in imgs.items():
        st = state(stem)
        e = led.get(stem)
        has_report = os.path.exists(os.path.join("reports", stem + ".md"))
        row = dict(stem=stem, image=path, supplier="", number="", total=None, status="queued", check=None,
                   corrections=0, version=mtime(path) + mtime(os.path.join("work", stem + ".json")) + mtime(fg.LEDGER)
                   + mtime(os.path.join("reports", stem + ".md")) + sum(mtime(p) for p in glob.glob(f"drafts/{stem}_*.md")),
                   last=last_by_stem.get(stem, ""))
        if st:
            inv = st["inv"]
            row.update(supplier=inv["supplier"]["name"], number=f"{inv['series']} {inv['number']}".strip(),
                       total=inv["totals"]["c14"], corrections=len(st["corrections"]),
                       check=validation(stem, st)["status"])
        if e:
            row["status"] = "approved" if e["decision"] in APPROVED else \
                "rejected" if e["decision"] == "human_rejected" else "review"
            row["decision"] = e["decision"]
            short = dict(erp="ERP-də", etaxes="e-taxes: qəbul", payment="Ödəniş gözləyir", paid="Ödənildi",
                         archive="Arxivdə", letter="Məktub göndərildi")
            done = [short[k] for k, _ in flow_for(e["decision"]) if k in life.get(stem, {})]
            row["stage"] = done[-1] if done else ""
        elif st:
            row["status"] = "processing"
        elif has_report:
            row["status"] = "unknown"
        rows.append(row)
    entries = list(led.values())
    kpi = dict(
        processed=len(entries),
        approved=sum(1 for e in entries if e["decision"] in APPROVED),
        approved_sum=round(sum(e.get("total") or 0 for e in entries if e["decision"] in APPROVED), 2),
        waiting=sum(1 for r in rows if r["status"] in ("review", "processing")),
        stopped=sum(1 for e in entries if e["decision"] == "human_rejected"),
        stopped_sum=round(sum(e.get("total") or 0 for e in entries if e["decision"] == "human_rejected"), 2),
        fixes=sum(r["corrections"] for r in rows))
    active = None
    running = [e for e in acts if e.get("running")]
    if running:
        last = running[-1]
        active = dict(stem=stem_of(last.get("image", "")) if last.get("image") else "", agent=last["agent"],
                      tool=last["tool"], running=True, args=last.get("args", {}))
    elif acts:
        last = acts[-1]
        if last.get("running") or now - last["ts"] < 90:
            active = dict(stem=stem_of(last.get("image", "")) if last.get("image") else "", agent=last["agent"],
                          tool=last["tool"], running=last.get("running", False), args=last.get("args", {}))
    scoped = [e for e in acts if stem_of(e.get("image", "")) == scope_stem] if scope_stem else acts
    agents, counts = {}, {}
    for e in scoped:
        counts[e["agent"]] = counts.get(e["agent"], 0) + 1
        agents[e["agent"]] = dict(ts=e["ts"], tool=e["tool"], n=counts[e["agent"]], stem=stem_of(e.get("image", "")) if e.get("image") else "",
                                  running=e.get("running", False), result=e.get("result", ""))
    ds = drafts()
    if scope_stem:
        ds = [d for d in ds if d["stem"] == scope_stem]
    if ds:
        d = ds[0]
        agents.setdefault("mailer", dict(ts=0, tool="draft", stem=d["stem"], running=False, result=d["name"]))
        if now - d["mtime"] < 120:
            agents["mailer"] = dict(ts=d["mtime"], tool="draft",
                                    stem=d["stem"], running=False, result=f"məktub yazdı: {d['name']}")
    summaries = sorted(("reports/" + os.path.basename(p) for p in glob.glob(os.path.join("reports", "xulase_*.md"))),
                       reverse=True)
    if os.path.exists(os.path.join("docs", "deqiqlik.md")):
        summaries.insert(0, "docs/deqiqlik.md")
    return dict(invoices=rows, kpi=kpi, active=active,
                running=sorted({stem_of(e["image"]) for e in running if e.get("image")}), agents=agents, activity=scoped[-80:][::-1], scope=scope_stem or "",
                drafts=ds, summaries=summaries, ledger=entries[::-1], now=time.strftime("%H:%M:%S"))


def read_text(p):
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def api_invoice(stem):
    imgs = images()
    path = imgs.get(stem)
    st = state(stem)
    led = ledger_by_stem().get(stem)
    out = dict(stem=stem, image=path, ledger=led, report=read_text(os.path.join("reports", stem + ".md")),
               draft=None, draft_name=None, excel=None, state=None)
    ds = sorted(glob.glob(os.path.join("drafts", stem + "_*.md")), key=mtime, reverse=True)
    if ds:
        out.update(draft=read_text(ds[0]), draft_name=os.path.basename(ds[0]))
    if led:
        life = lifecycle().get(stem, {})
        out["flow"] = [dict(key=k, label=lbl, done=life.get(k)) for k, lbl in flow_for(led["decision"])]
        z = os.path.join("archive", stem + ".zip")
        out["archive"] = "/files/archive/" + stem + ".zip" if os.path.exists(z) else None
        if os.path.exists(os.path.join("output", "odenis_reyestri.xlsx")):
            out["register"] = "/files/output/odenis_reyestri.xlsx"
    x = os.path.join("output", stem + "_ERP.xlsx")
    if os.path.exists(x):
        out["excel"] = "/files/output/" + os.path.basename(x)
    if st:
        inv = st["inv"]
        out["state"] = dict(
            supplier=inv["supplier"]["name"], voen=inv["supplier"]["voen"], series=inv["series"],
            number=inv["number"], date=inv["date"], totals=inv["totals"],
            lines=[dict(no=l["no"], name=l["name"], unit=l["unit"], qty=l["qty"], price=l["price"], c14=l["c14"],
                        key=product_key(l["name"], match_item(l["name"], build_name_index(fg.CATALOG))),
                        errors=fg._line_errors(l)) for l in inv["lines"]],
            corrections=[dict(line=c.get("line"), source=c.get("source", ""), msg=c["msg"], code=c.get("code"))
                         for c in st["corrections"]],
            issues=[i["msg"] for i in st["issues"]], log=st["log"], validation=validation(stem, st),
            pay=pay_split(inv))
    return out


def overlay_png(stem, hl=None):
    st = state(stem)
    key = (stem, mtime(os.path.join("work", stem + ".json")), hl)
    if key in _png_cache:
        return _png_cache[key]
    img = cv2.cvtColor(gray_for(st["image"]), cv2.COLOR_GRAY2BGR)
    inv, boxes = st["inv"], st["boxes"]
    RED, AMBER, OCR, SEEN = (35, 35, 180), (14, 119, 185), (134, 124, 14), (176, 63, 58)   # BGR
    yellow_lines = {f["line"] for f in check_invoice(inv, fg.CATALOG, None)[1] if f["sev"] == "yellow"}
    yellow_lines |= {i["line"] for i in st["issues"]}
    src = {}
    for c in st["corrections"]:
        if c.get("line") is not None:
            src[c["line"]] = SEEN if c.get("source") == "agent_vision" else src.get(c["line"], OCR)

    def paint(x0, y0, x1, y1, col, alpha=0.16, th=3):
        nonlocal img
        ov = img.copy()
        cv2.rectangle(ov, (int(x0), int(y0)), (int(x1), int(y1)), col, -1)
        img = cv2.addWeighted(ov, alpha, img, 1 - alpha, 0)
        cv2.rectangle(img, (int(x0), int(y0)), (int(x1), int(y1)), col, th)

    if hl:                                          # məhsul görünüşü: yalnız marker xətti
        row = boxes[int(hl) - 1]
        x0, x1, y0, y1 = row[0][0], row[-1][1], row[0][2], row[0][3]
        paint(x0, y0, x1, y1, (40, 200, 250), alpha=0.42, th=0)
        cv2.rectangle(img, (int(x0) - 3, int(y0) - 3), (int(x1) + 3, int(y1) + 3), (16, 96, 180), 4)
        inv = dict(inv, lines=[])
    for ln, row in zip(inv["lines"], boxes[:-1]):
        x0, x1, y0, y1 = row[0][0], row[-1][1], row[0][2], row[0][3]
        col = RED if not line_ok(ln) else src.get(ln["no"]) or (AMBER if ln["no"] in yellow_lines else None)
        if col:
            paint(x0, y0, x1, y1, col)
    tot = boxes[-1]
    tcol = None if hl else RED if fg._totals_errors(inv) else \
        (SEEN if any(c.get("line") is None and "Yekun" in c["msg"] and c.get("source") == "agent_vision"
                     for c in st["corrections"]) else
         OCR if any(c.get("line") is None and "Yekun" in c["msg"] for c in st["corrections"]) else None)
    if tcol:
        paint(tot[0][0], tot[0][2], tot[-1][1], tot[0][3], tcol)
    if not hl and any(c.get("code") == "agent_header_fix" for c in st["corrections"]):
        paint(8, 8, img.shape[1] - 8, st["ys"][0] - 6, SEEN, alpha=0.06, th=2)
    h, w = img.shape[:2]
    if w > 2000:
        img = cv2.resize(img, (2000, int(h * 2000 / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", img)
    _png_cache.clear() if len(_png_cache) > 30 else None
    _png_cache[key] = buf.tobytes()
    return _png_cache[key]


def row_png(stem, line):
    st = state(stem)
    gray = gray_for(st["image"])
    boxes, xs, ys = st["boxes"], st["xs"], st["ys"]
    row = boxes[-1] if line == "total" else boxes[int(line) - 1]
    x0, x1 = int(xs[0]), int(xs[-1])
    img = cv2.vconcat([gray[int(ys[0]):int(ys[2]), x0:x1], gray[int(row[0][2]) - 2:int(row[0][3]) + 2, x0:x1]])
    ok, buf = cv2.imencode(".png", img)
    return buf.tobytes()


def parse_date(s):
    try:
        return dt.datetime.strptime(s, "%d.%m.%Y").date()
    except (TypeError, ValueError):
        return None


def pay_split(inv):
    """Ödəniş bölgüsü: ƏDV-siz məbləğ təchizatçının bank hesabına, ƏDV ƏDV depozit hesabına."""
    d = parse_date(inv["date"])
    due = (d + dt.timedelta(days=PAY_TERMS_DAYS)).strftime("%d.%m.%Y") if d else ""
    return dict(base=inv["totals"]["c9"], vat=inv["totals"]["c13"], total=inv["totals"]["c14"], due=due,
                terms=PAY_TERMS_DAYS)


def write_register():
    """output/odenis_reyestri.xlsx: ödəniş reyestrinə əlavə olunmuş bütün fakturalar."""
    import pandas as pd
    life, led, rows = lifecycle(), ledger_by_stem(), []
    for stem, stages in life.items():
        st = state(stem)
        if "payment" not in stages or not st:
            continue
        inv, p = st["inv"], pay_split(st["inv"])
        rows.append({"Təchizatçı": inv["supplier"]["name"], "VÖEN": inv["supplier"]["voen"],
                     "Faktura": f"{inv['series']} {inv['number']}", "Faktura tarixi": inv["date"],
                     "Son ödəniş tarixi": p["due"], "ƏDV-siz məbləğ (bank hesabına)": p["base"],
                     "ƏDV (ƏDV depozit hesabına)": p["vat"], "Cəmi": p["total"],
                     "Status": "Ödənildi" if "paid" in stages else "Ödənilməyib",
                     "Ödəniş tarixi": stages.get("paid", {}).get("t", "")[:10],
                     "Bank hesabı (IBAN)": "", "Qərar": (led.get(stem) or {}).get("decision", "")})
    os.makedirs("output", exist_ok=True)
    path = os.path.join("output", "odenis_reyestri.xlsx")
    pd.DataFrame(rows).to_excel(path, index=False, sheet_name="Ödəniş reyestri")
    return path


def make_archive(stem):
    st, led = state(stem), ledger_by_stem().get(stem)
    os.makedirs("archive", exist_ok=True)
    z = os.path.join("archive", stem + ".zip")
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        img = images().get(stem)
        for p in filter(None, [img, os.path.join("work", stem + ".json"), os.path.join("reports", stem + ".md"),
                               os.path.join("output", stem + "_ERP.xlsx")] + glob.glob(f"drafts/{stem}_*.md")):
            if os.path.exists(p):
                zf.write(p, os.path.basename(p))
        zf.writestr("qerar.json", json.dumps(dict(ledger=led, lifecycle=lifecycle().get(stem, {}),
                                                  supplier=(st or {}).get("inv", {}).get("supplier")),
                                             ensure_ascii=False, indent=1))
    return z


def advance(body):
    stem, stage, note = body.get("stem"), body.get("stage"), (body.get("note") or "").strip()
    led = ledger_by_stem().get(stem)
    if not led:
        return 400, dict(ok=False, səbəb="Əvvəl qərar verilməlidir (təsdiq və ya rədd).")
    flow = flow_for(led["decision"])
    keys = [k for k, _ in flow]
    if stage not in keys:
        return 400, dict(ok=False, səbəb="Bu addım bu faktura üçün mövcud deyil.")
    life = lifecycle()
    done = life.setdefault(stem, {})
    nxt = next((k for k in keys if k not in done), None)
    if stage != nxt:
        return 400, dict(ok=False, səbəb="Addımlar ardıcıl icra olunur.")
    st = state(stem)
    if stage == "erp" and st and not os.path.exists(os.path.join("output", stem + "_ERP.xlsx")):
        os.makedirs("output", exist_ok=True)
        to_erp_df(st["inv"], []).to_excel(os.path.join("output", stem + "_ERP.xlsx"), index=False, sheet_name="ERP")
    done[stage] = dict(t=time.strftime("%Y-%m-%d %H:%M"), note=note)
    os.makedirs("memory", exist_ok=True)
    with open(LIFECYCLE, "w", encoding="utf-8") as f:
        json.dump(life, f, ensure_ascii=False, indent=1)
    if stage in ("payment", "paid"):
        write_register()
    if stage == "archive":
        make_archive(stem)
    label = dict(flow)[stage]
    log_activity(st["image"] if st else images().get(stem, stem), "operator", "stage", label + (f": {note}" if note else ""),
                 {"stage": stage})
    return 200, dict(ok=True, stage=stage)


def product_key(name, item):
    return item["code"] if item else "x-" + "".join(ch for ch in name.lower() if ch.isalnum())[:40]


def collect_products():
    idx = build_name_index(fg.CATALOG)
    led, out = ledger_by_stem(), {}
    for p in sorted(glob.glob(os.path.join("work", "*.json"))):
        stem = stem_of(p)
        st = read_json(p, None)
        if not st or "inv" not in st:
            continue
        inv = st["inv"]
        e = led.get(stem)
        status = "approved" if e and e["decision"] in APPROVED else "rejected" if e and e["decision"] == "human_rejected" \
            else "review" if e else "processing"
        d = parse_date(inv["date"])
        for l in inv["lines"]:
            item = match_item(l["name"], idx)
            k = product_key(l["name"], item)
            prod = out.setdefault(k, dict(key=k, code=item["code"] if item else "",
                                          name=item["names"]["az"] if item else l["name"],
                                          unit=item["units"]["az"] if item else l["unit"],
                                          catalog=item["price"] if item else None, occ=[]))
            prod["occ"].append(dict(stem=stem, line=l["no"], name=l["name"], unit=l["unit"], qty=l["qty"],
                                    price=l["price"], base=l["c9"], total=l["c14"], date=inv["date"],
                                    iso=d.isoformat() if d else "", supplier=inv["supplier"]["name"],
                                    voen=inv["supplier"]["voen"], status=status,
                                    counted=status != "rejected"))
    for prod in out.values():
        c = [o for o in prod["occ"] if o["counted"]]
        qty = sum(o["qty"] for o in c)
        spend = round(sum(o["base"] for o in c), 2)
        prod.update(invoices=len({o["stem"] for o in c}), suppliers=len({o["supplier"] for o in c}),
                    qty=qty, spend=spend, avg=round(sum(o["qty"] * o["price"] for o in c) / qty, 2) if qty else None,
                    min=min((o["price"] for o in c), default=None), max=max((o["price"] for o in c), default=None),
                    last=sorted(c, key=lambda o: o["iso"])[-1]["price"] if c else None)
        prod["dev"] = round(100 * (prod["avg"] / prod["catalog"] - 1), 1) if prod["avg"] and prod["catalog"] else None
    return out


def api_products():
    items = [{k: v for k, v in p.items() if k != "occ"} for p in collect_products().values()]
    items.sort(key=lambda p: -p["spend"])
    return dict(products=items, invoices=len(glob.glob(os.path.join("work", "*.json"))))


def api_product(key):
    prod = collect_products().get(key)
    if not prod:
        return dict(ok=False, səbəb="Məhsul tapılmadı")
    c = [o for o in prod["occ"] if o["counted"]]
    sup = {}
    for o in c:
        s = sup.setdefault(o["supplier"], dict(supplier=o["supplier"], voen=o["voen"], invoices=set(), qty=0, cost=0.0,
                                               min=o["price"], max=o["price"]))
        s["invoices"].add(o["stem"])
        s["qty"] += o["qty"]
        s["cost"] += o["qty"] * o["price"]
        s["min"], s["max"] = min(s["min"], o["price"]), max(s["max"], o["price"])
    suppliers = []
    for s in sup.values():
        suppliers.append(dict(s, invoices=len(s["invoices"]), avg=round(s["cost"] / s["qty"], 2) if s["qty"] else None,
                              cost=round(s["cost"], 2)))
    suppliers.sort(key=lambda s: (s["avg"] is None, s["avg"]))
    saving = None
    if c and prod["min"] is not None:
        best = suppliers[0] if suppliers else None
        ref = best["avg"] if best and len(suppliers) > 1 else prod["min"]
        amount = round(sum(o["qty"] * max(0.0, o["price"] - ref) for o in c), 2)
        if amount > 0.009:
            saving = dict(amount=amount, ref=ref, supplier=best["supplier"] if best and len(suppliers) > 1 else None)
    flags = []
    for o in prod["occ"]:
        if prod["catalog"] and o["price"] and abs(o["price"] / prod["catalog"] - 1) > 0.25:
            flags.append(dict(stem=o["stem"], line=o["line"], price=o["price"],
                              pct=round(100 * (o["price"] / prod["catalog"] - 1), 1)))
        if o["unit"] and prod["unit"] and o["unit"].strip().lower() != prod["unit"].lower() and prod["code"]:
            flags.append(dict(stem=o["stem"], line=o["line"], unit=o["unit"]))
    occ = sorted(prod["occ"], key=lambda o: (o["iso"], o["stem"]))
    return dict(ok=True, **{k: v for k, v in prod.items() if k != "occ"}, occ=occ, by_supplier=suppliers,
                saving=saving, flags=flags)


def _n(t):
    t = (t or "").lower()
    for a, b in (("ə", "e"), ("ı", "i"), ("ö", "o"), ("ü", "u"), ("ş", "s"), ("ç", "c"), ("ğ", "g"), ("i̇", "i")):
        t = t.replace(a, b)
    return t


def _m(v):
    return f"{v:,.2f}".replace(",", " ").replace(".", ",")


def ask(q, sel=None):
    """Hesabat köməkçisi: suala sistemin öz datasından cavab verir (qaydalarla, model yoxdur)."""
    n = _n(q)
    st = api_state()
    inv = {r["stem"]: r for r in st["invoices"]}
    led = st["ledger"]
    life = lifecycle()
    has = lambda *ws: any(w in n for w in ws)
    # məhsul adı sualda varsa
    prods = collect_products()
    for k, pr in prods.items():
        nm = _n(pr["name"])
        if nm and (nm in n or (len(nm.split()) > 1 and nm.split()[0] in n and nm.split()[1] in n)):
            d = api_product(k)
            sup = d["by_supplier"]
            lines = [f"**{pr['name']}** ({pr['code'] or 'kataloqda yox'}): {d['invoices']} faktura, {d['suppliers']} təchizatçı, "
                     f"cəmi {d['qty']:g} {pr['unit']}, xərc {_m(d['spend'])} AZN (ƏDV-siz)."]
            if d["avg"] is not None:
                lines.append(f"Orta qiymət {_m(d['avg'])} AZN" + (f", kataloq {_m(d['catalog'])} AZN ({'+' if d['dev'] > 0 else ''}{d['dev']}%)." if d["dev"] is not None else "."))
            if len(sup) > 1:
                lines.append(f"Ən sərfəli: **{sup[0]['supplier']}** (orta {_m(sup[0]['avg'])} AZN); ən baha: {sup[-1]['supplier']} ({_m(sup[-1]['avg'])} AZN).")
            if d["saving"]:
                lines.append(f"Hamısı ən sərfəli qiymətə alınsaydı: **{_m(d['saving']['amount'])} AZN** qənaət.")
            return dict(answer="\n".join(lines), action=dict(kind="product", key=k, label="Məhsulu aç"))
    if has("bu faktura", "secilmis", "niye", "bu qaime") and sel and sel in inv:
        r, s_ = inv[sel], state(sel)
        if not s_:
            return dict(answer=f"**{sel}** hələ agent tərəfindən oxunmayıb. Claude Code-da: /process-invoice {inv[sel]['image']}")
        v = validation(sel, s_)
        word = {"green": "YAŞIL: bütün yoxlamalar keçdi", "yellow": "SARI: diqqət lazımdır", "red": "QIRMIZI: səhv tapıldı"}[v["status"]]
        lines = [f"**{sel}** · {s_['inv']['supplier']['name']} · {_m(s_['inv']['totals']['c14'])} AZN", f"Status: {word}."]
        lines += [f"• {m}" for m in v["kritik"][:4] + v["diqqət"][:3]]
        lines.append(f"Agent {len(s_['corrections'])} düzəliş edib" + (f", {sum(1 for c in s_['corrections'] if c.get('source') == 'agent_vision')}-i şəkilə baxaraq." if s_["corrections"] else "."))
        return dict(answer="\n".join(lines))
    if has("dayan", "redd", "dublikat", "saxla"):
        rej = [e for e in led if e["decision"] == "human_rejected"]
        if not rej:
            return dict(answer="Hələ rədd edilmiş və ya dayandırılmış faktura yoxdur.")
        tot = sum(e.get("total") or 0 for e in rej)
        lines = [f"**{len(rej)} faktura dayandırılıb**, cəmi **{_m(tot)} AZN**:"]
        lines += [f"• {stem_of(e['image'])} · {e['supplier']} · {_m(e['total'])} AZN · {(e.get('note') or '')[:80]}" for e in rej]
        return dict(answer="\n".join(lines))
    if has("odenis", "reyestr", "son tarix", "borc", "odenilecek"):
        rows = []
        for e in led:
            if e["decision"] not in APPROVED:
                continue
            s_ = state(stem_of(e["image"]))
            if not s_:
                continue
            p_ = pay_split(s_["inv"])
            stg = life.get(stem_of(e["image"]), {})
            rows.append((p_["due"], stem_of(e["image"]), e["supplier"], p_, "ödənilib" if "paid" in stg else "ödənilməyib"))
        if not rows:
            return dict(answer="Təsdiqlənmiş faktura yoxdur.")
        unpaid = [r for r in rows if r[4] == "ödənilməyib"]
        lines = [f"Ödəniləcək: **{len(unpaid)} faktura**, cəmi **{_m(sum(r[3]['total'] for r in unpaid))} AZN** "
                 f"(ƏDV-siz {_m(sum(r[3]['base'] for r in unpaid))} + ƏDV {_m(sum(r[3]['vat'] for r in unpaid))})."]
        lines += [f"• {r[1]} · {r[2]} · {_m(r[3]['total'])} AZN · son tarix {r[0]} · {r[4]}" for r in sorted(rows, key=lambda r: parse_date(r[0]) or dt.date.max)]
        return dict(answer="\n".join(lines))
    if has("techizatci", "xerc", "kime", "kimden", "supplier"):
        agg = {}
        for e in led:
            if e["decision"] in APPROVED:
                a = agg.setdefault(e["supplier"], [0, 0.0])
                a[0] += 1
                a[1] += e.get("total") or 0
        if not agg:
            return dict(answer="Təsdiqlənmiş faktura yoxdur.")
        lines = ["Təchizatçılar üzrə təsdiqlənmiş xərc (ƏDV daxil):"]
        lines += [f"• **{k}**: {v[0]} faktura, {_m(v[1])} AZN" for k, v in sorted(agg.items(), key=lambda x: -x[1][1])]
        return dict(answer="\n".join(lines))
    if has("edv", "vergi"):
        vat = sum(state(stem_of(e["image"]))["inv"]["totals"]["c13"] for e in led if e["decision"] in APPROVED and state(stem_of(e["image"])))
        return dict(answer=f"Təsdiqlənmiş fakturalarda ƏDV cəmi: **{_m(vat)} AZN** (18%). ƏDV səhvi olan faktura avtomatik keçmir: QIRMIZI olur və insana gedir.")
    if has("duzelis", "agent ne", "ocr", "sehv oxu"):
        rows = [(r["stem"], r["corrections"]) for r in st["invoices"] if r["corrections"]]
        tot = sum(c for _, c in rows)
        lines = [f"Agent **{tot} xana** düzəldib ({len(rows)} faktura):"]
        lines += [f"• {s_}: {c} düzəliş" for s_, c in sorted(rows, key=lambda x: -x[1])]
        lines.append("Hər düzəlişin köhnə → yeni dəyəri fakturanın \"Agentin düzəlişləri\" cədvəlindədir.")
        return dict(answer="\n".join(lines))
    if has("gozle", "qerar", "baxilmali", "insan"):
        w = [r for r in st["invoices"] if r["status"] in ("review", "processing")]
        if not w:
            return dict(answer="Qərar gözləyən faktura yoxdur. Hər şey işlənib.")
        return dict(answer="\n".join([f"**{len(w)} faktura** qərar gözləyir:"] + [f"• {r['stem']} · {r['supplier']} · {_m(r['total'] or 0)} AZN · {r['check'] or ''}" for r in w]))
    if has("deqiq", "faiz", "accuracy"):
        return dict(answer="21 test fakturası, 819 rəqəm xanası: yalnız OCR **94,3%**, AI agentlə **100%** (4 faktura). Telefon fotolarında 83% → 100%. **Səssiz səhv: 0**. Tam hesabat: Jurnal → Hesabatlar → Dəqiqlik ölçümü.")
    if has("tesdiq", "nece faktura", "umumi", "xulase", "bu gun", "statistika"):
        k = st["kpi"]
        return dict(answer=f"Emal olunub: **{k['processed']}** faktura.\nTəsdiq: **{k['approved']}** ({_m(k['approved_sum'])} AZN).\n"
                           f"Dayandırılıb: **{k['stopped']}** ({_m(k['stopped_sum'])} AZN).\nQərar gözləyir: {k['waiting']}. Agent düzəlişi: {k['fixes']} xana.")
    return dict(answer="Bu suallara cavab verə bilərəm: ümumi xülasə, ödənişlər və son tarixlər, dayandırılan fakturalar, təchizatçılar üzrə xərc, ƏDV, "
                       "agentin düzəlişləri, seçilmiş faktura niyə bu statusdadır, və istənilən məhsul (məs. \"Klapan DN50\").")


CONTACTS = os.path.join("data", "contacts.json")
DEFAULT_CONTACTS = [
    dict(id="accounting", role="Mühasibatlıq", why="ERP-yə daxil etmə və uçot", email="muhasibat@example.com"),
    dict(id="cfo", role="Maliyyə direktoru", why="Ödənişin təsdiqi", email="maliyye.direktor@example.com"),
    dict(id="treasury", role="Xəzinə / bank əməliyyatları", why="Ödənişin icrası", email="xezine@example.com"),
    dict(id="warehouse", role="Anbar", why="Malın qəbulu ilə uzlaşdırma", email="anbar@example.com"),
    dict(id="procurement", role="Satınalma şöbəsi", why="Qiymət və müqavilə uyğunluğu", email="satinalma@example.com"),
    dict(id="supplier", role="Təchizatçı", why="Düzəliş və ya ləğv tələbi", email=""),
]


def contacts():
    """data/contacts.json varsa ondan, yoxsa nümunə siyahı (ünvanları faylda dəyişin)."""
    c = read_json(CONTACTS, None)
    if not c:
        os.makedirs("data", exist_ok=True)
        with open(CONTACTS, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_CONTACTS, f, ensure_ascii=False, indent=1)
        c = DEFAULT_CONTACTS
    return c


def send_package(body):
    """Seçilmiş qoşmaları bir zip-ə yığır və göndərişi jurnala yazır (e-poçtu istifadəçinin proqramı göndərir)."""
    stem, to, att = body.get("stem"), body.get("to") or [], body.get("attach") or []
    if not to:
        return 400, dict(ok=False, səbəb="Ən azı bir alıcı seçin.")
    st = state(stem)
    files = {"image": images().get(stem), "excel": os.path.join("output", stem + "_ERP.xlsx"),
             "report": os.path.join("reports", stem + ".md")}
    ds = sorted(glob.glob(os.path.join("drafts", stem + "_*.md")), key=mtime, reverse=True)
    if ds:
        files["letter"] = ds[0]
    os.makedirs("archive", exist_ok=True)
    z = os.path.join("archive", f"{stem}_gonderis.zip")
    n = 0
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for k in att:
            pth = files.get(k)
            if pth and os.path.exists(pth):
                zf.write(pth, os.path.basename(pth))
                n += 1
    roles = {c["id"]: c["role"] for c in contacts()}
    names = ", ".join(roles.get(t, t) for t in to)
    log_activity(st["image"] if st else images().get(stem, stem), "operator", "send", f"Göndərildi: {names}", {"to": to})
    sent = read_json(os.path.join("memory", "sent.json"), [])
    sent.append(dict(stem=stem, to=to, attach=att, t=time.strftime("%Y-%m-%d %H:%M")))
    os.makedirs("memory", exist_ok=True)
    with open(os.path.join("memory", "sent.json"), "w", encoding="utf-8") as f:
        json.dump(sent, f, ensure_ascii=False, indent=1)
    return 200, dict(ok=True, zip="/files/archive/" + os.path.basename(z) if n else None, files=n, names=names)


def decide(body):
    stem, decision, note = body.get("stem"), body.get("decision"), body.get("note", "")
    if decision not in ("human_approved", "human_rejected"):
        return 400, dict(ok=False, səbəb="decision: human_approved | human_rejected")
    st = state(stem)
    if not st:
        return 400, dict(ok=False, səbəb="Bu faktura hələ oxunmayıb.")
    note = (note or "").strip() or ("Operator nəzarət panelindən təsdiq etdi" if decision == "human_approved"
                                    else "Operator nəzarət panelindən rədd etdi")
    res = fg.export(st["image"], decision, note)
    fg._log(st, "operator", f"{decision}: {note}")
    log_activity(st["image"], "operator", "operator_decision", note, {"decision": decision})
    return 200, res


def upload(name, data):
    base = re.sub(r"[^\w.\-]+", "_", os.path.basename(name or "faktura.png"))
    if not base.lower().endswith(EXTS):
        return 400, dict(ok=False, səbəb="Yalnız .png, .jpg, .jpeg şəkillər qəbul olunur.")
    os.makedirs(IMG_DIR, exist_ok=True)
    stem, ext = os.path.splitext(base)
    path, i = os.path.join(IMG_DIR, base), 2
    while os.path.exists(path):
        path, i = os.path.join(IMG_DIR, f"{stem}_{i}{ext}"), i + 1
    with open(path, "wb") as f:
        f.write(data)
    return 200, dict(ok=True, image=path.replace("\\", "/"), stem=stem_of(path))


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def file(self, path, ctype, extra=None):
        try:
            with open(path, "rb") as f:
                self.send(200, f.read(), ctype, extra)
        except OSError:
            self.send(404, dict(ok=False, səbəb="Fayl tapılmadı"))

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = urllib.parse.unquote(u.path)
        try:
            if p in ("/", "/index.html"):
                return self.file(STATIC, "text/html; charset=utf-8")
            if p == "/api/state":
                q = urllib.parse.parse_qs(u.query).get("stem", [""])[0]
                return self.send(200, api_state(q or None))
            if p == "/api/ask":
                qs = urllib.parse.parse_qs(u.query)
                return self.send(200, ask(qs.get("q", [""])[0], qs.get("sel", [""])[0] or None))
            if p == "/api/contacts":
                return self.send(200, contacts())
            if p == "/api/products":
                return self.send(200, api_products())
            if p.startswith("/api/product/"):
                return self.send(200, api_product(p.rsplit("/", 1)[1]))
            if p.startswith("/api/invoice/"):
                return self.send(200, api_invoice(p.rsplit("/", 1)[1]))
            if p.startswith("/api/overlay/"):
                hl = urllib.parse.parse_qs(u.query).get("hl", [None])[0]
                return self.send(200, overlay_png(p.rsplit("/", 1)[1].replace(".png", ""), hl), "image/png")
            if p.startswith("/api/row/"):
                _, _, _, stem, line = p.split("/")
                return self.send(200, row_png(stem, line.replace(".png", "")), "image/png")
            if p.startswith("/img/"):
                path = images().get(p.rsplit("/", 1)[1])
                if path:
                    ctype = "image/png" if path.lower().endswith(".png") else "image/jpeg"
                    return self.file(path, ctype)
            if p.startswith("/files/"):
                folder, name = p.split("/")[2], os.path.basename(p)
                if folder in ("output", "drafts", "reports", "archive"):
                    ctype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" \
                        if name.endswith(".xlsx") else "application/zip" if name.endswith(".zip") \
                        else "text/markdown; charset=utf-8"
                    return self.file(os.path.join(folder, name), ctype,
                                     {"Content-Disposition": f'attachment; filename="{name}"'})
            if p.startswith("/api/text/"):
                folder, name = p.split("/")[3], os.path.basename(p)
                if folder in ("drafts", "reports", "docs"):
                    return self.send(200, dict(name=name, text=read_text(os.path.join(folder, name))))
            self.send(404, dict(ok=False, səbəb="Tapılmadı"))
        except Exception as e:  # noqa: BLE001
            self.send(500, dict(ok=False, səbəb=str(e)))

    def do_POST(self):
        p = urllib.parse.urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n) if n else b""
        try:
            if p.path == "/api/decide":
                code, res = decide(json.loads(data or b"{}"))
                return self.send(code, res)
            if p.path == "/api/send":
                code, res = send_package(json.loads(data or b"{}"))
                return self.send(code, res)
            if p.path == "/api/stage":
                code, res = advance(json.loads(data or b"{}"))
                return self.send(code, res)
            if p.path == "/api/upload":
                name = urllib.parse.parse_qs(p.query).get("name", ["faktura.png"])[0]
                code, res = upload(name, data)
                return self.send(code, res)
            self.send(404, dict(ok=False, səbəb="Tapılmadı"))
        except Exception as e:  # noqa: BLE001
            self.send(500, dict(ok=False, səbəb=str(e)))


def open_window(url):
    """Chrome/Edge-i ünvan çubuğu olmayan 'proqram pəncərəsi' kimi açır; tapılmasa adi brauzer."""
    if sys.platform.startswith("win"):
        env = os.environ
        for exe in (os.path.join(env.get("ProgramFiles", r"C:\Program Files"), r"Google\Chrome\Application\chrome.exe"),
                    os.path.join(env.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), r"Google\Chrome\Application\chrome.exe"),
                    os.path.join(env.get("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe"),
                    os.path.join(env.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), r"Microsoft\Edge\Application\msedge.exe"),
                    os.path.join(env.get("ProgramFiles", r"C:\Program Files"), r"Microsoft\Edge\Application\msedge.exe")):
            if os.path.isfile(exe):
                subprocess.Popen([exe, f"--app={url}", "--window-size=1600,960"])
                return
    webbrowser.open(url)


if __name__ == "__main__":
    for d in ("work", "drafts", "reports", "output"):
        os.makedirs(d, exist_ok=True)
    url = f"http://localhost:{PORT}"
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"FakturaGuard nəzarət otağı: {url}  (dayandırmaq üçün Ctrl+C)")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, open_window, [url]).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
