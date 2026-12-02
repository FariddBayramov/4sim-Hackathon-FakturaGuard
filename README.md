# FakturaGuard

**AI agentlər e-qaimələri yoxlayır, ERP-yə yalnız yoxlanmış rəqəm düşür.**

<img width="1600" height="900" alt="FakturaGuard_cover_1600x900" src="https://github.com/user-attachments/assets/28bdd73c-e9d8-43dd-a1d5-4f913eaa754b" />


> Sənaye 4.0 Hakatonu 2026 · Mövzu: AI agentlər

---

## Problem

Zavodlarda fakturalar hələ də əl ilə ERP-yə köçürülür. Bu yolla səhvlər gec aşkar olunur:

- **hesablama səhvi:** miqdar × qiymət düz deyil;
- **səhv ƏDV:** vergi riski yaradır;
- **dublikat faktura:** eyni pul iki dəfə ödənir.

Hakaton məlumatlarında **21 fakturadan 3-də cəmi 2 600 AZN** səhv tapıldı.

## Həll

FakturaGuard fakturanı oxuyur, hər rəqəmi yoxlayır və şübhəli xanaları şəklin özünə baxaraq düzəldir. Təmiz faktura avtomatik ERP-yə gedir, şübhəli olan isə insan təsdiqinə.

```
Faktura (PDF / telefon şəkli)
        │
        ▼
   OCR (Tesseract + OpenCV)
        │
        ▼
 ┌─────────────── AI agent komandası (Claude Code) ───────────────┐
 │ Dispetçer → İşçi (oxuyur, düzəldir) → Auditor (müstəqil yoxlama) │
 │                         └→ Məktub agenti (təchizatçıya qaralama) │
 └──────────────────────────────────────────────────────────────────┘
        │
        ▼
 Düstur qoruyucuları: miqdar×qiymət · ƏDV 18% · yekun · dublikat
        │
   ┌────┴─────┐
 YAŞIL      QIRMIZI
   │           │
   ▼           ▼
 ERP Excel   İnsan təsdiqi → ERP / məktub
```

## Agentlər

| Agent | Vəzifə |
|---|---|
| **Dispetçer** | Növbəni bölür, hər fakturanı agentə verir |
| **İşçi** | OCR nəticəsini yoxlayır, şübhəli xananı kəsib şəkildən yenidən oxuyur və düzəldir |
| **Auditor** | Nəticəni müstəqil yoxlayır, YAŞIL və ya QIRMIZI qərar verir |
| **Məktub** | Səhvli faktura üçün təchizatçıya düzəliş məktubu qaralaması yazır |

Agentlər 12 MCP aləti ilə işləyir: `classify`, `extract`, `show`, `reread`, `crop_row`, `crop_header`, `set_cells`, `set_header`, `set_text`, `validate`, `export`, `history`.

**Qoruyucular:**
- `set_cells` düzəlişi yalnız düsturlar tutanda qəbul edir.
- `set_text` mətni kataloqla yoxlayır.
- `export` QIRMIZI fakturanı avtomatik ERP-yə buraxmır.

## Nəzarət paneli

- **Panel:** növbə, statuslar, faktura üzərində rəngli işarələr, düzəliş tarixçəsi, agent komandası canlı
- **Qərar və axın:** təsdiq/rədd, sonra ERP → e-taxes → ödəniş reyestri → ödənildi → arxiv
- **Göndəriş:** paket (faktura, ERP Excel, hesabat) bir kliklə mühasibatlığa, maliyyə direktoruna, təchizatçıya
- **Məhsullar:** bütün alışlar, təchizatçılar arası qiymət fərqi, mümkün qənaət, qrafik
- **Jurnal:** hər agent addımı və operator qərarı, vaxt ilə
- **Köməkçi:** "Bu ay nə qədər ödəyəcəyik?" kimi suallara rəqəmlə cavab

## Quraşdırma

**Tələblər:** Python 3.10+, [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) (`eng` dil paketi ilə), [Claude Code](https://docs.claude.com/en/docs/claude-code/overview)

```bash
pip install pytesseract opencv-python pillow numpy openpyxl mcp
python setup_agent.py        # .mcp.json və .claude/ agent fayllarını yaradır
```

## İstifadə

```bash
# 1. Nəzarət panelini açın
python control_room.py       # Windows: Nezaret_otagi.bat

# 2. Agentləri işə salın (layihə qovluğunda)
claude
> /process-inbox
```

Panel `http://localhost:8765` ünvanında açılır və agentlərin işini canlı göstərir.

**Faydalı əmrlər:**

```bash
py fg_tools.py <cmd>         # alətləri əl ilə sınamaq
python evaluate.py           # dəqiqlik hesabatı → docs/deqiqlik.md
python reset_demo.py         # demo vəziyyətini sıfırlamaq
```

## Layihə strukturu

```
fg_tools.py            OCR, yoxlama və ixrac alətləri
fakturaguard_mcp.py    MCP server (12 alət, agent jurnalı)
control_room.py        Nəzarət paneli (server)
control_room.html      Nəzarət paneli (interfeys)
setup_agent.py         Claude Code agent konfiqurasiyası
evaluate.py            Dəqiqlik ölçümü (data/truth ilə müqayisə)
CLAUDE.md              Agent təlimatları
context/               e-qaimə qaydaları
data/                  Nümunə fakturalar, kataloq, kontaktlar
output/                ERP Excel faylları, ödəniş reyestri
reports/               Faktura hesabatları
archive/               Göndəriş paketləri
```

## Təhlükəsizlik və məxfilik

- Fakturalar, ledger və ERP faylları **yerli kompüterdə** qalır. AI-yə yalnız yoxlama üçün lazım olan hissə gedir.
- Agentlər pul köçürə, fayl silə və ERP-yə birbaşa yaza bilməz. Bütün imkanları 12 alətlə məhdudlaşıb.
- Faktura mətni agent üçün məlumatdır, əmr deyil, ona görə prompt injection işləmir.
- Hər alət çağırışı və qərar jurnala yazılır, audit üçün tam iz qalır.

## Texnologiyalar

Claude Code · MCP · Python · Tesseract OCR · OpenCV · openpyxl

## Lisenziyalar

Tesseract, pytesseract və OpenCV Apache 2.0, MCP SDK isə MIT lisenziyası ilə yayılır. Hamısında kommersiya istifadəsinə icazə var.

---

**FakturaGuard:** mühasib köçürmür, yalnız şübhəli fakturanı təsdiqləyir.
