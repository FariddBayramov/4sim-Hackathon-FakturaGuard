# -*- coding: utf-8 -*-
"""
generate_data.py - sintetik faktura dəsti generatoru (tam offline, yalnız Pillow lazımdır)

Əsas fikir: ƏVVƏL düzgün cavab (JSON), SONRA ondan faktura şəkli.
Beləliklə hər şəklin "cavab açarı" avtomatik hazır olur və agentin
nəticəsini bu açarla müqayisə edib real dəqiqlik rəqəmi ala bilirik.

İşə salmaq:   pip install pillow   →   python generate_data.py
Nəticə:       data/images/*.png|jpg   data/truth/*.json   data/catalog.json
"""

# ----- İMPORTLAR (hər biri nə üçündür) -----
import copy                      # deepcopy: bir fakturanın tam, müstəqil surətini çıxarmaq (dublikat üçün)
import json                      # Python lüğətlərini .json fayla yazmaq
import random                    # təsadüfi seçimlər; Random(SEED) hər dəfə eyni nəticə verir (təkrarlana bilən)
from functools import lru_cache  # eyni şrifti dəfələrlə diskdən yükləməmək üçün keş
from pathlib import Path         # fayl yollarını Windows/Mac/Linux-da eyni cür idarə etmək

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
# Image       - şəkil obyekti yaratmaq/saxlamaq
# ImageDraw   - şəkil üzərində xətt, düzbucaqlı, mətn çəkmək
# ImageFont   - TTF şrift yükləmək (ə, ı, ş, ğ hərfləri üçün düzgün şrift lazımdır)
# ImageFilter - blur (bulanıqlıq) effekti
# ImageChops  - iki şəkli piksel-piksel birləşdirmək (kölgə effekti üçün "multiply")

OUT = Path("data")
SEED = 2026
VAT_RATE = 0.18   # Azərbaycanda ƏDV dərəcəsi

# ----- ŞRİFTLƏR: Azərbaycan hərfləri olan şrift lazımdır -----
REGULAR = ["C:/Windows/Fonts/arial.ttf", "/Library/Fonts/Arial.ttf",
           "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
           "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
BOLD = ["C:/Windows/Fonts/arialbd.ttf", "/Library/Fonts/Arial Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


@lru_cache(maxsize=None)
def font(size, bold=False):
    """Siyahıdakı ilk mövcud şrifti verilən ölçüdə yükləyir."""
    for path in (BOLD if bold else REGULAR):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    raise SystemExit("Şrift tapılmadı: REGULAR/BOLD siyahısına öz şrift yolunu əlavə et.")


# ----- MAL KATALOQU (norma qiymətlər; sonra qiymət-sıçrayış yoxlaması bunu istifadə edəcək) -----
# (kod, Az ad, Ru ad, En ad, (vahid Az, Ru, En), norma qiyməti AZN)
_RAW = [
    ("M001", "Polad boru 50 mm", "Стальная труба 50 мм", "Steel pipe 50 mm", ("metr", "м", "m"), 12.50),
    ("M002", "Rulman 6205", "Подшипник 6205", "Bearing 6205", ("ədəd", "шт", "pcs"), 8.90),
    ("M003", "Hidravlik yağ 20 l", "Гидравлическое масло 20 л", "Hydraulic oil 20 l", ("ədəd", "шт", "pcs"), 96.00),
    ("M004", "Yağ filtri", "Масляный фильтр", "Oil filter", ("ədəd", "шт", "pcs"), 14.00),
    ("M005", "Güc kabeli 3x2,5", "Силовой кабель 3х2,5", "Power cable 3x2.5", ("metr", "м", "m"), 3.20),
    ("M006", "Bolt M12x60", "Болт М12х60", "Bolt M12x60", ("ədəd", "шт", "pcs"), 0.45),
    ("M007", "Qayka M12", "Гайка М12", "Nut M12", ("ədəd", "шт", "pcs"), 0.20),
    ("M008", "Qaynaq elektrodu 3 mm", "Сварочный электрод 3 мм", "Welding electrode 3 mm", ("kq", "кг", "kg"), 5.80),
    ("M009", "Təhlükəsizlik əlcəyi", "Защитные перчатки", "Safety gloves", ("cüt", "пара", "pair"), 2.40),
    ("M010", "Kəmər B-1500", "Ремень B-1500", "V-belt B-1500", ("ədəd", "шт", "pcs"), 11.30),
    ("M011", "Kompressor yağı 5 l", "Масло компрессорное 5 л", "Compressor oil 5 l", ("ədəd", "шт", "pcs"), 42.00),
    ("M012", "Kontaktor 25A", "Контактор 25А", "Contactor 25A", ("ədəd", "шт", "pcs"), 38.50),
    ("M013", "Rele 24V", "Реле 24В", "Relay 24V", ("ədəd", "шт", "pcs"), 6.70),
    ("M014", "Qoruyucu 16A", "Автомат 16А", "Circuit breaker 16A", ("ədəd", "шт", "pcs"), 4.90),
    ("M015", "Manometr 0-10 bar", "Манометр 0-10 бар", "Pressure gauge 0-10 bar", ("ədəd", "шт", "pcs"), 18.20),
    ("M016", "Klapan DN50", "Клапан DN50", "Valve DN50", ("ədəd", "шт", "pcs"), 27.00),
    ("M017", "Rulman sürtküsü 1 kq", "Смазка подшипн. 1 кг", "Bearing grease 1 kg", ("kq", "кг", "kg"), 9.50),
    ("M018", "LED lampa 50W", "LED лампа 50Вт", "LED lamp 50W", ("ədəd", "шт", "pcs"), 21.00),
    ("X001", "Avadanlığın texniki xidməti", "Техническое обслуживание", "Equipment maintenance", ("saat", "час", "hour"), 35.00),
    ("X002", "Çatdırılma xidməti", "Услуги доставки", "Delivery service", ("reys", "рейс", "trip"), 60.00),
]
CATALOG = [dict(code=r[0], names=dict(az=r[1], ru=r[2], en=r[3]),
                units=dict(az=r[4][0], ru=r[4][1], en=r[4][2]), price=r[5]) for r in _RAW]

# ----- UYDURMA təchizatçılar (VÖEN-lər təsadüfi uydurmadır, real şirkətlərə aid deyil) -----
_r = random.Random(7)   # ayrıca generator: təchizatçılar hər işə salmada eyni qalsın


def _company(name):
    return dict(name=name, voen=str(_r.randint(1_000_000_000, 3_999_999_999)),
                iban="AZ21TEST" + "".join(str(_r.randint(0, 9)) for _ in range(20)))


SUPPLIERS = [_company(n) for n in [
    'Bakı Sənaye Təchizat MMC', 'Qafqaz Metal Trade MMC', 'Xəzər Elektrik MMC',
    'Sumqayıt Kimya Servis MMC', 'Neftçi Texnika MMC', 'Şirvan Rulman MMC']]
BUYER = _company('Nümunə Sənaye Zavodu MMC')

# ----- "Sadə hesab-faktura" şablonunun dil etiketləri -----
LABELS = {
    "az": dict(title="HESAB-FAKTURA", date="Tarix", sup="Satıcı", buy="Alıcı", bank="Bank hesabı (IBAN)",
               cols=["№", "Malın (xidmətin) adı", "Ölçü vahidi", "Miqdar", "Qiymət", "Məbləğ"],
               sub="Cəmi (ƏDV-siz)", vat="ƏDV 18%", tot="Yekun (ƏDV daxil)", cur="AZN"),
    "ru": dict(title="СЧЁТ-ФАКТУРА", date="Дата", sup="Поставщик", buy="Покупатель", bank="Расчётный счёт (IBAN)",
               cols=["№", "Наименование товара (услуги)", "Ед. изм.", "Кол-во", "Цена", "Сумма"],
               sub="Итого (без НДС)", vat="НДС 18%", tot="Всего к оплате", cur="AZN"),
    "en": dict(title="INVOICE", date="Date", sup="Supplier", buy="Buyer", bank="Bank account (IBAN)",
               cols=["No", "Description", "Unit", "Qty", "Unit price", "Amount"],
               sub="Subtotal (excl. VAT)", vat="VAT 18%", tot="Total due", cur="AZN"),
}

# e-qaimə-faktura formasının 14 sütunu (rəsmi formadan)
EQ_HEAD = ["Sıra №", "Mətn (işin, xidmətin adı)", "Ölçü vahidi", "Miqdarı, həcmi",
           "Vahidin buraxılış qiyməti (manatla)", "Cəmi məbləğ (manatla)", "Aksiz dərəcəsi (%)",
           "Aksiz məbləği (manatla)", "Təqdim edilmiş malın dəyəri (ƏDV-siz) cəmi",
           "ƏDV-yə cəlb edilən əməliyyatların məbləği", "ƏDV-yə cəlb edilməyən",
           "ƏDV-yə “0” dərəcədə cəlb edilən", "ƏDV məbləği (manatla)", "Yekun məbləğ (manatla)"]
EQ_W = [4, 20, 6, 7, 9, 9, 6, 8, 9, 10, 9, 9, 8, 9]   # sütunların nisbi eni


# =====================  1) MƏLUMAT (JSON) YARATMAQ  =====================
def fmt(x, style):
    """Rəqəmi yazı formasına çevirir. 'dot' → 1234.50 ; 'comma' → 1 234,50 (real fakturalarda hər ikisi var)."""
    s = f"{x:,.2f}"
    if style == "comma":
        return s.replace(",", " ").replace(".", ",")
    return s.replace(",", "")


def qty_fmt(q):
    return str(int(q)) if q == int(q) else str(q)


def totals_from(lines, template):
    """Yekunları sətirlərdən hesablayır (e-qaimədə: sətirlərin cəmi; sadədə: ƏDV ümumi məbləğdən)."""
    if template == "eqaime":
        return dict(c9=round(sum(l["c9"] for l in lines), 2),
                    c13=round(sum(l["c13"] for l in lines), 2),
                    c14=round(sum(l["c14"] for l in lines), 2))
    sub = round(sum(l["c6"] for l in lines), 2)
    vat = round(sub * VAT_RATE, 2)
    return dict(c9=sub, c13=vat, c14=round(sub + vat, 2))


def make_invoice(rng, idx, template, lang, n_lines, error):
    """Bir faktura üçün 'çap olunmuş' dəyərləri və (varsa) qəsdən salınmış səhvi yaradır."""
    supplier = rng.choice(SUPPLIERS)
    month = rng.choice([10, 11])
    date = f"{rng.randint(1, 28):02d}.{month:02d}.2026"
    if template == "eqaime":
        series, number = f"MT26{month:02d}", f"{rng.randint(1, 99_999_999):08d}"
    else:
        series, number = "HF", f"{rng.randint(1, 999):03d}"

    items = rng.sample(CATALOG, n_lines)                 # eyni mal bir fakturada təkrarlanmasın
    spike = rng.randrange(n_lines) if error == "price_spike" else None
    errors, lines = [], []
    for i, item in enumerate(items):
        lg = rng.choice(["az", "ru", "en"]) if lang == "mix" else lang
        qty = rng.choice([1, 2, 3, 5, 10, 12, 20, 50, 100])
        price = round(item["price"] * rng.uniform(0.95, 1.05), 2)
        if i == spike:
            price = round(price * 10, 2)                 # hesab düzdür, amma qiymət şübhəli dərəcədə baha
            errors.append(dict(type="price_spike", line=i + 1, field="price",
                               printed=price, catalog_price=item["price"]))
        c6 = round(qty * price, 2)                       # forma düsturu: 6 = 4 × 5
        ln = dict(no=i + 1, catalog_code=item["code"], name=item["names"][lg], unit=item["units"][lg],
                  qty=qty, price=price, c6=c6)
        if template == "eqaime":
            exempt = rng.random() < 0.1                  # 10% sətir ƏDV-dən azad olsun
            ln.update(c9=c6, c10=0.0 if exempt else c6, c11=c6 if exempt else 0.0, c12=0.0)
            ln["c13"] = round(ln["c10"] * VAT_RATE, 2)   # forma düsturu: 13 = 10 × 0,18
            ln["c14"] = round(ln["c9"] + ln["c13"], 2)   # forma düsturu: 14 = 9 + 13
        lines.append(ln)

    totals = totals_from(lines, template)

    # --- qəsdən səhvlər (yoxlayıcı agentin tutmalı olduğu şeylər) ---
    if error == "line_total":
        j = rng.randrange(n_lines)
        true = lines[j]["c6"]
        lines[j]["c6"] = round(true * 10, 2)             # cəmi məbləğ 10 dəfə şişirdilib
        errors.append(dict(type="line_total", line=j + 1, field="c6", printed=lines[j]["c6"], expected=true))
    elif error == "vat":
        if template == "eqaime":
            j = rng.choice([k for k, l in enumerate(lines) if l["c10"] > 0])
            true = lines[j]["c13"]
            lines[j]["c13"] = round(lines[j]["c10"] * 0.08, 2)     # 18% əvəzinə 8%
            lines[j]["c14"] = round(lines[j]["c9"] + lines[j]["c13"], 2)
            totals = totals_from(lines, template)
            errors.append(dict(type="vat", line=j + 1, field="c13", printed=lines[j]["c13"], expected=true))
        else:
            true = totals["c13"]
            totals["c13"] = round(totals["c9"] * 0.08, 2)
            totals["c14"] = round(totals["c9"] + totals["c13"], 2)
            errors.append(dict(type="vat", field="vat_total", printed=totals["c13"], expected=true))
    elif error == "grand_total":
        true = totals["c14"]
        totals["c14"] = round(true + rng.choice([-1, 1]) * rng.choice([10, 25, 100]), 2)
        errors.append(dict(type="grand_total", field="c14", printed=totals["c14"], expected=true))

    return dict(id=f"inv_{idx:02d}", template=template, lang=lang, series=series, number=number,
                date=date, type="cari", supplier=supplier, buyer=BUYER, lines=lines, totals=totals,
                errors=errors, num_style=rng.choice(["dot", "comma"]))


# =====================  2) ŞƏKİL ÇƏKMƏK  =====================
def wrap(draw, text, fnt, max_w):
    """Mətni verilən enə sığacaq şəkildə sətirlərə bölür (başlıq xanaları üçün)."""
    out, cur = [], ""
    for w in text.split():
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=fnt) <= max_w:
            cur = trial
        else:
            if cur:
                out.append(cur)
            cur = w
    if cur:
        out.append(cur)
    return out


def cell(d, x0, x1, y0, y1, text, fnt, align):
    """Xananın daxilinə mətn yazır (sol/sağ/mərkəz hizalama)."""
    ym = (y0 + y1) / 2
    if align == "l":
        d.text((x0 + 8, ym), text, font=fnt, fill="black", anchor="lm")
    elif align == "r":
        d.text((x1 - 8, ym), text, font=fnt, fill="black", anchor="rm")
    else:
        d.text(((x0 + x1) / 2, ym), text, font=fnt, fill="black", anchor="mm")


def scribble(d, rng, x, y, w=220, h=60):
    """Əl imzasına bənzər təsadüfi əyri xətt."""
    pts = [(x + k * w / 8, y + rng.uniform(-h / 2, h / 2)) for k in range(9)]
    d.line(pts, fill=(20, 30, 120), width=3)


def stamp(d, x, y, r=85):
    """Mavi dairəvi möhür 'M.Y.'"""
    d.ellipse([x, y, x + 2 * r, y + 2 * r], outline=(40, 60, 160), width=4)
    d.ellipse([x + 14, y + 14, x + 2 * r - 14, y + 2 * r - 14], outline=(40, 60, 160), width=2)
    d.text((x + r, y + r), "M.Y.", font=font(30, True), fill=(40, 60, 160), anchor="mm")


def voen_boxes(d, x, y, voen):
    """VÖEN-i 10 ayrı xanada çəkir (rəsmi formadakı kimi)."""
    for k, ch in enumerate(voen):
        d.rectangle([x + k * 36, y, x + k * 36 + 36, y + 42], outline="black", width=2)
        d.text((x + k * 36 + 18, y + 21), ch, font=font(28), fill="black", anchor="mm")


def render_eqaime(inv, rng):
    L, T, st = inv["lines"], inv["totals"], inv["num_style"]
    n, W, X0, row_h, head_h, idx_h, top = len(L), 2339, 60, 46, 170, 38, 400
    H = top + head_h + idx_h + (n + 1) * row_h + 420
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)

    d.text((W / 2, 55), "ELEKTRON QAIMƏ-FAKTURA", font=font(48, True), fill="black", anchor="mm")
    d.text((X0, 110), f"Seriya {inv['series']}    №  {inv['number']}    Tarix: {inv['date']}",
           font=font(30), fill="black")
    d.text((X0, 155), f"Növü: {inv['type']}", font=font(28), fill="black")
    d.text((X0, 210), "Təqdim edən: VÖEN", font=font(28), fill="black")
    voen_boxes(d, 330, 202, inv["supplier"]["voen"])
    d.text((710, 210), inv["supplier"]["name"], font=font(28), fill="black")
    d.text((X0, 275), "Alıcı: VÖEN", font=font(28), fill="black")
    voen_boxes(d, 330, 267, inv["buyer"]["voen"])
    d.text((710, 275), inv["buyer"]["name"], font=font(28), fill="black")
    d.text((X0, 335), f"Əsas: müqavilə  tarix {inv['date']}", font=font(24), fill="black")

    tot_w = sum(EQ_W)
    xs = [X0]
    for w in EQ_W:
        xs.append(xs[-1] + (W - 2 * X0) * w / tot_w)

    y = top                                              # başlıq sətri
    for c in range(14):
        d.rectangle([xs[c], y, xs[c + 1], y + head_h], outline="black", width=2)
        ls = wrap(d, EQ_HEAD[c], font(19), xs[c + 1] - xs[c] - 10)
        ty = y + head_h / 2 - len(ls) * 13
        for k, t in enumerate(ls):
            d.text(((xs[c] + xs[c + 1]) / 2, ty + k * 26 + 13), t, font=font(19), fill="black", anchor="mm")
    y += head_h
    for c in range(14):                                  # 1..14 nömrə sətri
        d.rectangle([xs[c], y, xs[c + 1], y + idx_h], outline="black", width=2)
        cell(d, xs[c], xs[c + 1], y, y + idx_h, str(c + 1), font(20), "c")
    y += idx_h

    aligns = ["c", "l", "c"] + ["r"] * 11
    z = lambda v: fmt(v, st) if v else ""                # 0 olan xana boş qalır
    for ln in L:
        vals = [str(ln["no"]), ln["name"], ln["unit"], qty_fmt(ln["qty"]), fmt(ln["price"], st),
                fmt(ln["c6"], st), "", "", fmt(ln["c9"], st), z(ln["c10"]), z(ln["c11"]), z(ln["c12"]),
                z(ln["c13"]), fmt(ln["c14"], st)]
        for c in range(14):
            d.rectangle([xs[c], y, xs[c + 1], y + row_h], outline="black", width=1)
            cell(d, xs[c], xs[c + 1], y, y + row_h, vals[c], font(23), aligns[c])
        y += row_h
    for c in range(14):                                  # "Cəmi" sətri
        d.rectangle([xs[c], y, xs[c + 1], y + row_h], outline="black", width=2)
    cell(d, xs[1], xs[2], y, y + row_h, "Cəmi", font(24, True), "l")
    for c, key in ((8, "c9"), (12, "c13"), (13, "c14")):
        cell(d, xs[c], xs[c + 1], y, y + row_h, fmt(T[key], st), font(23, True), "r")
    y += row_h

    d.text((X0, y + 35), f"Yekun (ƏDV daxil): {fmt(T['c14'], st)} manat", font=font(32, True), fill="black")
    by = y + 130
    stamp(d, X0, by)
    for k, label in enumerate(["Rəhbər", "Baş mühasib", "Təhvil verdim", "Təhvil aldım"]):
        bx = X0 + 260 + k * 490
        d.rectangle([bx, by, bx + 450, by + 170], outline="black", width=2)
        d.text((bx + 12, by + 12), label, font=font(24), fill="black")
        d.line([bx + 12, by + 140, bx + 300, by + 140], fill="black", width=1)
        scribble(d, rng, bx + 40, by + 105)
    return img


def render_simple(inv, rng):
    lab = LABELS["az" if inv["lang"] == "mix" else inv["lang"]]
    L, T, st = inv["lines"], inv["totals"], inv["num_style"]
    n, W, X0, row_h, head_h, top = len(L), 1654, 80, 54, 64, 560
    H = top + head_h + n * row_h + 640
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)

    d.text((W / 2, 80), f"{lab['title']} № {inv['series']}-{inv['number']}", font=font(46, True),
           fill="black", anchor="mm")
    d.text((W / 2, 140), f"{lab['date']}: {inv['date']}", font=font(28), fill="black", anchor="mm")
    sup, buy = inv["supplier"], inv["buyer"]
    d.text((X0, 210), lab["sup"], font=font(26, True), fill=(70, 70, 70))
    d.text((X0, 250), sup["name"], font=font(30, True), fill="black")
    d.text((X0, 295), f"VÖEN: {sup['voen']}", font=font(28), fill="black")
    d.text((X0, 340), f"{lab['bank']}:", font=font(24), fill="black")
    d.text((X0, 375), sup["iban"], font=font(26), fill="black")
    d.text((W / 2 + 40, 210), lab["buy"], font=font(26, True), fill=(70, 70, 70))
    d.text((W / 2 + 40, 250), buy["name"], font=font(30, True), fill="black")
    d.text((W / 2 + 40, 295), f"VÖEN: {buy['voen']}", font=font(28), fill="black")

    ws = [5, 38, 9, 9, 14, 17]
    xs = [X0]
    for w in ws:
        xs.append(xs[-1] + (W - 2 * X0) * w / sum(ws))
    y = top
    for c in range(6):
        d.rectangle([xs[c], y, xs[c + 1], y + head_h], outline="black", fill=(235, 235, 240), width=2)
        cell(d, xs[c], xs[c + 1], y, y + head_h, lab["cols"][c], font(22, True), "c")
    y += head_h
    aligns = ["c", "l", "c", "r", "r", "r"]
    for ln in L:
        vals = [str(ln["no"]), ln["name"], ln["unit"], qty_fmt(ln["qty"]), fmt(ln["price"], st), fmt(ln["c6"], st)]
        for c in range(6):
            d.rectangle([xs[c], y, xs[c + 1], y + row_h], outline="black", width=1)
            cell(d, xs[c], xs[c + 1], y, y + row_h, vals[c], font(24), aligns[c])
        y += row_h

    y += 25
    for label, key, bold in ((lab["sub"], "c9", False), (lab["vat"], "c13", False), (lab["tot"], "c14", True)):
        d.text((xs[5] - 20, y), label, font=font(28, bold), fill="black", anchor="ra")
        d.text((xs[6] - 8, y), f"{fmt(T[key], st)} {lab['cur']}", font=font(28, bold), fill="black", anchor="ra")
        y += 50
    by = y + 60
    stamp(d, X0, by)
    d.line([X0 + 300, by + 130, X0 + 700, by + 130], fill="black", width=1)
    scribble(d, rng, X0 + 360, by + 95)
    return img


def phone_effect(img, rng):
    """Təmiz şəkli telefonla çəkilmiş kağıza oxşadır: kölgə, əyilmə, bulanıqlıq, səs-küy, JPEG."""
    img = img.convert("RGB")
    w, h = img.size
    diag = int((w * w + h * h) ** 0.5) + 2                               # şəklin diaqonalı qədər kvadrat
    g = Image.linear_gradient("L").resize((diag, diag))                  # qaradan ağaya yumşaq keçid
    g = g.rotate(rng.randint(0, 359), resample=Image.BILINEAR)           # keçidin istiqaməti təsadüfi
    g = g.crop(((diag - w) // 2, (diag - h) // 2, (diag - w) // 2 + w, (diag - h) // 2 + h))   # ortadan kəs
    g = g.point(lambda p: 150 + p * 105 // 255)                          # 150..255 aralığına sıxırıq
    img = ImageChops.multiply(img, Image.merge("RGB", (g, g, g)))        # kölgə: iki şəkli vururuq
    angle = rng.uniform(1.0, 3.5) * rng.choice([-1, 1])
    img = img.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=(70, 70, 75))   # əyri çəkiliş
    img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.8, 1.4)))     # fokus qüsuru
    img = Image.blend(img, Image.effect_noise(img.size, 18).convert("RGB"), 0.07)   # kamera səs-küyü
    img.thumbnail((2000, 2000))                                           # telefon şəkli ölçüsünə qədər kiçilt
    return img


# =====================  3) DƏST: hansı fakturalar yaranacaq  =====================
# (şablon, dil, sətir sayı, telefon effekti?, səhv növü)
SPECS = [
    ("eqaime", "az", 5, False, None), ("eqaime", "az", 8, False, None),
    ("eqaime", "az", 12, False, None), ("eqaime", "az", 20, False, None),
    ("simple", "az", 3, False, None), ("simple", "az", 6, False, None),
    ("simple", "az", 10, False, None), ("simple", "az", 20, False, None),
    ("simple", "ru", 6, False, None), ("simple", "ru", 12, False, None),
    ("simple", "mix", 8, False, None), ("simple", "en", 8, False, None),
    ("eqaime", "az", 8, True, None), ("eqaime", "az", 12, True, None),
    ("simple", "ru", 6, True, None), ("simple", "az", 10, True, None),
    ("eqaime", "az", 8, False, "line_total"), ("eqaime", "az", 10, False, "vat"),
    ("simple", "az", 8, False, "grand_total"), ("simple", "az", 10, False, "price_spike"),
    ("duplicate", "az", 0, True, "duplicate"),        # inv_01-in telefonla çəkilmiş təkrarı
]


def main():
    (OUT / "images").mkdir(parents=True, exist_ok=True)
    (OUT / "truth").mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)
    (OUT / "catalog.json").write_text(json.dumps(CATALOG, ensure_ascii=False, indent=2), encoding="utf-8")

    invoices = []
    for idx, (tpl, lang, n, phone, err) in enumerate(SPECS, start=1):
        if tpl == "duplicate":
            inv = copy.deepcopy(invoices[0])
            inv["id"] = f"inv_{idx:02d}"
            inv["errors"] = [dict(type="duplicate", duplicate_of=invoices[0]["id"])]
        else:
            inv = make_invoice(rng, idx, tpl, lang, n, err)
        invoices.append(inv)

        img = (render_eqaime if inv["template"] == "eqaime" else render_simple)(inv, rng)
        if phone:
            img = phone_effect(img, rng)
            path = OUT / "images" / f"{inv['id']}.jpg"
            img.save(path, quality=60)
        else:
            path = OUT / "images" / f"{inv['id']}.png"
            img.save(path)
        inv["image"] = f"images/{path.name}"
        (OUT / "truth" / f"{inv['id']}.json").write_text(
            json.dumps(inv, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{inv['id']}  {inv['template']:8} {inv['lang']:3} sətir={len(inv['lines']):2}  "
              f"{'TELEFON' if phone else 'təmiz  '}  səhv={[e['type'] for e in inv['errors']]}")


if __name__ == "__main__":
    main()
