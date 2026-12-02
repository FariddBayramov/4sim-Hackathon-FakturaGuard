# FakturaGuard · işə salma və demo

## Quraşdırma (bir dəfə və hər yeniləmədən sonra)
```powershell
cd "C:\Users\PROFITECH\Documents\4sim Hackathon\4sim Hackathon"
py setup_agent.py
```
Sonra Claude app → **Code** → bu qovluq → **yeni sessiya**. Yoxlama: "fakturaguard alətlərini sadala".

## Demo ekranı (iki pəncərə yan-yana)
- **Sol:** Claude app → Code (agentə tapşırıq verirsiniz)
- **Sağ:** Nəzarət otağı → `Nezaret_otagi.bat` faylına iki dəfə klik (və ya `py control_room.py`).
  Chrome/Edge ünvan çubuğu olmayan proqram pəncərəsi kimi açılır: http://localhost:8765

## Komanda (4 agent)
| Agent | Rol | Fayl |
|---|---|---|
| Dispetçer | işi bölür, qərar verir, ERP-yə göndərir | `CLAUDE.md` |
| İşçi | bir fakturanı oxuyur, öz-düzəldir (paralel) | `.claude/agents/invoice-processor.md` |
| Auditor | şəkillə müstəqil yoxlayır, heç nəyi dəyişmir | `.claude/agents/invoice-auditor.md` |
| Məktub | təchizatçıya məktub qaralaması yazır | `.claude/agents/supplier-mailer.md` |

Agent Kit addımları: təlimat `CLAUDE.md` · kontekst `context/eqaime_rules.md` · alətlər/MCP `fakturaguard_mcp.py` ·
yaddaş `memory/` · skill `/process-invoice`, `/process-inbox` · subagentlər `.claude/agents/`.

## Demo ssenarisi (~8 dəq)
0. `py reset_demo.py` (təmiz başlanğıc), nəzarət otağını aç.
1. **Komanda:** "Komandanı və hər agentin rolunu qısa təqdim et."
2. **Paralel emal + öz-düzəltmə:**
   ```
   /process-inbox data/images/inv_03.png data/images/inv_13.jpg data/images/inv_05.png
   ```
   Panelde: iki İşçi paralel işləyir, `inv_13` (telefon şəkli) üzərində bənövşəyi sətirlər =
   agent şəkilə baxıb düzəltdi, `inv_05` = tanınmadı. Auditor yoxlayır, Dispetçer möhür vurur.
3. **Dublikat + məktub:** PowerShell-də
   `Copy-Item data\images\inv_03.png data\images\inv_03_yeniden.png`, sonra
   `/process-invoice data/images/inv_03_yeniden.png` → QIRMIZI, panelde **Rədd et** → möhür,
   Məktub agenti qaralama yazır (panelde "Məktub qaralaması" tabı).
4. **Yaddaş:** "Bundan sonra hər hesabatın sonunda 'Ödəniş tövsiyəsi: …' sətri olsun." → `memory/notes.md`.
5. **Növbəti addımlar** (təsdiqlənmiş faktura, sağ panel): ERP-yə ixrac → e-taxes.gov.az-da qəbul →
   ödəniş reyestri (`output/odenis_reyestri.xlsx`: ƏDV-siz məbləğ bank hesabına, ƏDV depozit hesabına,
   son ödəniş tarixi) → ödənildi → arxiv paketi (`archive/<ad>.zip`). Rədd edilən: məktubu e-poçtda aç → arxiv.
6. **Məhsullar** tabı: məsələn "Klapan DN50" → 3 faktura, 2 təchizatçı, qiymət dinamikası, ən sərfəli
   təchizatçı və mümkün qənaət; cədvəldə sətrə basın → faktura həmin sətir marker ilə vurğulanmış açılır.
7. **Jurnal** tabı: bütün qərarlar, günün xülasəsi, dəqiqlik ölçümü, məktublar.
8. Sağ paneldə **Bu faktura / Hamısı**: seçilmiş fakturanın öz prosesi və ya bütün komandanın canlı axını.

## Panelde rənglər
- Faktura üzərində: firuzəyi = OCR özü düzəltdi · bənövşəyi = agent şəkildə görüb düzəltdi ·
  qırmızı = düstur pozulub · narıncı = diqqət (kataloq, oxunmayan xana)
- Canlı izdə hər agentin öz rəngi var; "işləyir…" = alət hələ işləyir.

## Ehtiyat
- Limit və ya internet problemi üçün demonun videosunu əvvəlcədən yazın.
- MCP qoşulmasa, agent `py fg_tools.py ...` ilə işləyir (panel o halda canlı izi göstərmir, nəticələri göstərir).
