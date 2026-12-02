# -*- coding: utf-8 -*-
"""
evaluate.py - FakturaGuard DƏQİQLİK ÖLÇÜMÜ (data/truth/ ilə müqayisə).

Üç mərhələni ölçür:
  A) Yalnız OCR                 : extract_eqaime nəticəsi
  B) OCR + öz-düzəltmə          : reread_cells (düsturla təsdiqlənən yenidən oxuma)
  C) OCR + agent                : work/<ad>.json - agent (Claude Code) emal edibsə, onun son vəziyyəti
Əlavə olaraq:
  - Sənəd növünün tanınması (e-qaimə / tanınmır)
  - "Səssiz səhv": B mərhələsindən sonra SƏHV olub, amma düsturların TUTMADIĞI xana
    (0 olmalıdır: qalan hər OCR səhvi agentə və ya insana yönləndirilir)
  - Fakturalara qəsdən qoyulmuş sənəd səhvlərinin (ƏDV, məbləğ, dublikat) aşkarlanması

İşə sal:  py evaluate.py            → nəticə ekranda və docs/deqiqlik.md
Qeyd: work/, memory/ fayllarına YAZMIR (agentin işinə toxunmur). ~1-2 dəqiqə / faktura.
"""
import copy
import glob
import json
import multiprocessing as mp
import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)

NUM = ["qty", "price", "c6", "c9", "c10", "c11", "c12", "c13", "c14"]
TOT = ["c9", "c13", "c14"]
EPS = 0.005


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def score(inv, truth, issues=None):
    """Xana-xana müqayisə. Qaytarır: düz/cəmi rəqəm, mətn, başlıq və səhv xanaların siyahısı."""
    from pipeline import line_ok, totals_sums
    ok = tot = tok = ttot = 0
    wrong = []                                          # (sətir, sahə, səssizdirmi)
    bad_lines = {i["line"] for i in (issues or []) if i.get("line") is not None}
    got = {l["no"]: l for l in inv["lines"]}
    for t in truth["lines"]:
        g = got.get(t["no"])
        for k in NUM:
            tot += 1
            if g is not None and abs(g[k] - t[k]) < EPS:
                ok += 1
            else:
                silent = g is not None and line_ok(g) and t["no"] not in bad_lines
                wrong.append((t["no"], k, silent))
        for k in ("name", "unit"):
            ttot += 1
            tok += int(g is not None and g[k].strip() == t[k].strip())
    sums = totals_sums(inv)
    totals_consistent = all(abs(sums[k] - inv["totals"][k]) <= 0.033 for k in TOT)
    for k in TOT:
        tot += 1
        if abs(inv["totals"][k] - truth["totals"][k]) < EPS:
            ok += 1
        else:
            wrong.append(("yekun", k, totals_consistent))
    hdr = dict(series=inv["series"] == truth["series"], number=inv["number"] == truth["number"],
               date=inv["date"] == truth["date"], voen=inv["supplier"].get("voen", "") == truth["supplier"]["voen"],
               supplier=inv["supplier"]["name"].strip() == truth["supplier"]["name"])
    return dict(ok=ok, tot=tot, tok=tok, ttot=ttot, wrong=wrong, hdr=hdr)


def run_one(tp):
    """Bir faktura: tanı → (e-qaimədirsə) OCR → öz-düzəltmə. Hər mərhələnin nəticəsini qaytarır."""
    import fg_tools  # noqa: F401  (os.chdir + tessdata)
    from orchestrator import classify_document
    from pipeline import extract_eqaime, reread_suspicious
    truth = load(tp)
    img = os.path.join("data", truth["image"]).replace("\\", "/")
    t0 = time.time()
    kind, _ = classify_document(img)
    out = dict(id=truth["id"], image=img, phone=img.lower().endswith((".jpg", ".jpeg")), truth_kind=truth["template"],
               kind=kind, errors=truth["errors"])
    if kind != "eqaime" or truth["template"] != "eqaime":
        out["secs"] = round(time.time() - t0, 1)
        return out
    try:
        res, inv, issues = extract_eqaime(img)
    except Exception as e:  # noqa: BLE001
        out.update(fail=str(e), secs=round(time.time() - t0, 1))
        return out
    out["A"] = score(inv, truth, issues)
    inv_a = copy.deepcopy(inv)
    repairs = reread_suspicious(res, inv)
    fixed = {r["line"] for r in repairs if r["line"] is not None}
    issues_b = [x for x in issues if x["line"] not in fixed]
    out["B"] = score(inv, truth, issues_b)
    out["inv_b"] = inv
    out["inv_a_lines"] = len(inv_a["lines"])
    out["secs"] = round(time.time() - t0, 1)
    return out


def detect(results):
    """Qəsdən qoyulmuş sənəd səhvləri B mərhələsindən sonra tutulurmu? (dublikat: fakturalar sıra ilə)"""
    from pipeline import CATALOG
    from validator import check_invoice
    seen, rows = {}, []
    for r in results:
        if "inv_b" not in r:
            for e in r["errors"]:
                rows.append((r["id"], e["type"], False, "e-qaimə deyil: insana göndərilir, avtomatik yoxlanmır"))
            continue
        _, found = check_invoice(r["inv_b"], CATALOG, seen)
        codes = {(f["code"], f["line"]) for f in found}
        for e in r["errors"]:
            want = {"line_total": ("line_total", e.get("line")), "vat": ("vat", e.get("line")),
                    "grand_total": ("grand_total", None), "price_spike": ("price_spike", e.get("line")),
                    "duplicate": ("duplicate", None)}[e["type"]]
            if e["type"] == "vat" and e.get("field") == "vat_total":
                want = ("total_c13", None)
            hit = want in codes
            rows.append((r["id"], e["type"], hit, next((f["msg"] for f in found if f["code"] == want[0]), "tapılmadı")))
    return rows


def agent_stage(results):
    """work/<ad>.json varsa (agent emal edib), son vəziyyəti truth ilə müqayisə et."""
    out = {}
    for r in results:
        p = os.path.join("work", r["id"] + ".json")
        if r.get("truth_kind") == "eqaime" and os.path.exists(p):
            st = load(p)
            touched = any(c.get("source") == "agent_vision" for c in st.get("corrections", []))
            out[r["id"]] = dict(score(st["inv"], load(os.path.join("data", "truth", r["id"] + ".json")), st["issues"]),
                                vision=touched)
    return out


def pct(a, b):
    return f"{100 * a / b:.1f}%" if b else "—"


def report(results, det, ag):
    L = []
    eq = [r for r in results if "A" in r]
    kinds_ok = sum(r["kind"] == r["truth_kind"] or (r["truth_kind"] != "eqaime" and r["kind"] == "unknown")
                   for r in results)
    L.append(f"# FakturaGuard · dəqiqlik ölçümü\n_Tarix: {time.strftime('%Y-%m-%d %H:%M')} · "
             f"{len(results)} faktura (data/truth/) · {len(eq)} e-qaimə xana-xana ölçüldü_\n")
    L.append("## Əsas nəticə")

    def agg(rs, st):
        return sum(r[st]["ok"] for r in rs), sum(r[st]["tot"] for r in rs)
    sc, ph = [r for r in eq if not r["phone"]], [r for r in eq if r["phone"]]
    silent = sum(1 for r in eq for w in r["B"]["wrong"] if w[2])
    remaining = sum(len(r["B"]["wrong"]) for r in eq)
    L.append("| Faktura növü | Fakturalar | Rəqəm xanası | Yalnız OCR | OCR + öz-düzəltmə | OCR + agent |")
    L.append("|---|---|---|---|---|---|")
    for name, rs in (("Skan (PNG)", sc), ("Telefon şəkli (JPG)", ph), ("Cəmi", eq)):
        a, t = agg(rs, "A")
        b, _ = agg(rs, "B")
        ar = [ag[r["id"]] for r in rs if r["id"] in ag]
        c = f"{pct(sum(x['ok'] for x in ar), sum(x['tot'] for x in ar))} ({len(ar)} faktura)" if ar else "agentlə işlədin"
        L.append(f"| {name} | {len(rs)} | {t} | {pct(a, t)} | {pct(b, t)} | {c} |")
    L.append("")
    L.append(f"- **Səssiz səhv: {silent}.** Öz-düzəltmədən sonra qalan {remaining} səhv xananın "
             f"{remaining - silent}-i rəsmi düsturlarla tutulur və agentə (şəkilə baxmağa) və ya insana yönləndirilir."
             if remaining else "- Öz-düzəltmədən sonra səhv xana qalmadı.")
    L.append(f"- **Sənəd növünün tanınması: {kinds_ok}/{len(results)}.** E-qaimə olmayan sənədlər tanınır və "
             "rəqəm çıxarılmadan insana göndərilir.")
    hits = sum(1 for d in det if d[2])
    L.append(f"- **Qəsdən qoyulmuş sənəd səhvləri: {hits}/{len(det)} tutuldu** (e-qaimələrdə: "
             f"{sum(1 for d in det if d[2])}/{sum(1 for d in det if 'e-qaimə deyil' not in d[3])}).\n")
    L.append("## Faktura üzrə")
    L.append("| Faktura | Növ | Sətir | Yalnız OCR | + öz-düzəltmə | + agent | Səssiz səhv | Saniyə |")
    L.append("|---|---|---|---|---|---|---|---|")
    for r in results:
        if "A" not in r:
            kind = "tanındı: e-qaimə deyil" if r["kind"] == "unknown" else f"{r['kind']} (gözlənilən {r['truth_kind']})"
            if r.get("fail"):
                kind = "oxunmadı: " + r["fail"][:40]
            L.append(f"| {r['id']} | {'telefon' if r['phone'] else 'skan'} | — | {kind} | | | | {r['secs']} |")
            continue
        a, b = r["A"], r["B"]
        c = ag.get(r["id"])
        cc = f"{c['ok']}/{c['tot']}" if c else "—"
        L.append(f"| {r['id']} | {'telefon' if r['phone'] else 'skan'} | {r['inv_a_lines']} | "
                 f"{a['ok']}/{a['tot']} | {b['ok']}/{b['tot']} | {cc} | "
                 f"{sum(1 for w in b['wrong'] if w[2])} | {r['secs']} |")
    L.append("\n## Qəsdən qoyulmuş sənəd səhvləri")
    L.append("| Faktura | Səhv növü | Tutuldu | Sistemin mesajı |")
    L.append("|---|---|---|---|")
    for d in det:
        L.append(f"| {d[0]} | {d[1]} | {'bəli' if d[2] else 'xeyr'} | {d[3]} |")
    L.append("\n## Mətn və başlıq (agentdən əvvəl)")
    tok, ttot = sum(r["B"]["tok"] for r in eq), sum(r["B"]["ttot"] for r in eq)
    L.append(f"- Məhsul adı və ölçü vahidi: {tok}/{ttot} ({pct(tok, ttot)}). Qalanını agent `set_text` ilə kataloqa görə düzəldir.")
    for k, label in (("series", "Seriya"), ("number", "Nömrə"), ("date", "Tarix"), ("voen", "VÖEN"), ("supplier", "Təchizatçı adı")):
        n = sum(r["B"]["hdr"][k] for r in eq)
        L.append(f"- {label}: {n}/{len(eq)}" + (" (OCR oxumur; agent başlıq şəklindən yazır)" if k in ("voen", "supplier") and n < len(eq) else ""))
    if ag:
        n = len(ag)
        tk, tt = sum(x["tok"] for x in ag.values()), sum(x["ttot"] for x in ag.values())
        hd = sum(sum(x["hdr"].values()) for x in ag.values())
        L.append(f"\n## Agentdən sonra ({n} faktura: {', '.join(sorted(ag))})")
        L.append(f"- Rəqəm xanaları: {sum(x['ok'] for x in ag.values())}/{sum(x['tot'] for x in ag.values())}")
        L.append(f"- Məhsul adı və ölçü vahidi: {tk}/{tt}")
        L.append(f"- Başlıq sahələri (seriya, nömrə, tarix, VÖEN, təchizatçı): {hd}/{5 * n}")
    L.append("\n## Metod")
    L.append("- Müqayisə xana-xanadır: hər sətirdə 9 rəqəm sütunu (4, 5, 6, 9-14) + yekun sətrində 3 sütun; tolerantlıq 0,005.")
    L.append("- \"Səssiz səhv\": dəyəri səhv olan, amma sətrində heç bir rəsmi düsturun pozulmadığı xana. Belə xana agentə görünməzdi.")
    L.append("- \"OCR + agent\" sütunu yalnız Claude Code-da agentin emal etdiyi fakturalar üçün doldurulur (work/<ad>.json).")
    L.append("- Data: `generate_data.py` ilə rəsmi formaya uyğun yaradılmış test fakturaları (skan və telefon effekti).")
    return "\n".join(L) + "\n"


def main():
    truths = sorted(glob.glob(os.path.join("data", "truth", "*.json")))
    if "--only" in sys.argv:
        only = set(sys.argv[sys.argv.index("--only") + 1].split(","))
        truths = [t for t in truths if os.path.basename(t)[:-5] in only]
    procs = int(os.environ.get("FG_PROCS") or max(1, min(4, (os.cpu_count() or 2) - 1)))
    print(f"{len(truths)} faktura, {procs} paralel proses. Bir neçə dəqiqə çəkəcək…")
    with mp.Pool(procs) as pool:
        results = []
        for r in pool.imap(run_one, truths):
            results.append(r)
            a = f"OCR {r['A']['ok']}/{r['A']['tot']} → {r['B']['ok']}/{r['B']['tot']}" if "A" in r else r["kind"]
            print(f"  {r['id']}: {a} ({r['secs']} san)")
    det, ag = detect(results), agent_stage(results)
    md = report(results, det, ag)
    os.makedirs("docs", exist_ok=True)
    with open(os.path.join("docs", "deqiqlik.md"), "w", encoding="utf-8") as f:
        f.write(md)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print("\n" + md)
    print("Yazıldı: docs/deqiqlik.md (nəzarət panelində: Jurnal)")


if __name__ == "__main__":
    mp.freeze_support()
    main()
