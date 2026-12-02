# -*- coding: utf-8 -*-
"""
fakturaguard_mcp.py - FakturaGuard alətlərini MCP server kimi Claude Code-a verir.

Claude Code bu serveri .mcp.json-dan özü işə salır (stdio). Əl ilə işə salmaq lazım deyil.
Quraşdırma:  py -m pip install mcp
Yoxlama:     Claude Code-da /mcp  →  fakturaguard: connected

- Alətlər ayrı axında (thread) işləyir, ona görə bir neçə işçi agent paralel işləyə bilər.
- Hər çağırış work/activity.jsonl-a yazılır: nəzarət paneli (control_room.py) agentlərin
  işini buradan canlı göstərir. 'agent' parametri hansı agentin çağırdığını bildirir.
- stdio rejimində print() İSTİFADƏ ETMƏ, stdout MCP protokolu üçündür.
"""
import datetime as dt
import json
import os
import threading
import time

import anyio

try:                                            # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server
except ImportError:                             # mcp 2.x (FastMCP → MCPServer adlandırılıb)
    from mcp.server.mcpserver import MCPServer as Server

import fg_tools as fg

mcp = Server("fakturaguard", instructions=(
    "FakturaGuard e-qaimə alətləri. Hər alətdə agent parametrinə öz adını yaz: "
    "orchestrator | worker | auditor | mailer. Nəzarət paneli kimin nə etdiyini buradan göstərir."))
_lock = threading.Lock()
ACTIVITY = os.path.join("work", "activity.jsonl")


def _short(res):
    """Panel üçün nəticənin bir sətirlik xülasəsi."""
    if not isinstance(res, dict):
        return f"{len(res)} qeyd" if isinstance(res, list) else str(res)[:120]
    if "template" in res:
        return f"{res['template']}: {res.get('səbəb', '')}"[:160]
    for k in ("mesaj", "səbəb", "status"):
        if k in res and res[k]:
            return str(res[k])[:160]
    if "sətir_sayı" in res:
        bad = sum(1 for l in res.get("sətirlər", []) if l.get("düstur_xətaları"))
        return f"{res['sətir_sayı']} sətir oxundu, {bad} sətirdə düstur pozulub"
    if "düzəlişlər" in res and "hələ_pozuq_sətirlər" in res:
        return f"{len(res['düzəlişlər'])} xana düzəldi, pozuq qalan sətir: {len(res['hələ_pozuq_sətirlər'])}"
    if "crop" in res:
        return f"şəkil kəsildi: {os.path.basename(res['crop'])}"
    return ", ".join(list(res)[:4])


def _log(tool, image, agent, args, res=None, err=None):
    os.makedirs("work", exist_ok=True)
    rec = dict(t=dt.datetime.now().isoformat(timespec="seconds"), ts=time.time(), tool=tool, image=image or "",
               agent=(agent or "orchestrator").strip().lower(), args=args,
               ok=err is None and not (isinstance(res, dict) and res.get("qəbul") is False),
               result=str(err)[:200] if err else _short(res))
    with _lock, open(ACTIVITY, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


async def _run(_tool, _fn, _image, _agent, _args=None, **kw):
    """Aləti ayrı axında işlədir və jurnala yazır."""
    _log(_tool + ":start", _image, _agent, _args or {})
    try:
        res = await anyio.to_thread.run_sync(lambda: _fn(**kw))
    except Exception as e:  # noqa: BLE001
        _log(_tool, _image, _agent, _args or {}, err=e)
        raise
    _log(_tool, _image, _agent, _args or {}, res=res)
    return res


@mcp.tool()
async def classify_document(image: str, agent: str = "orchestrator") -> dict:
    """Sənədin növünü təyin edir ('eqaime' və ya 'unknown'). image: layihə qovluğuna nisbi yol,
    məs. data/images/inv_03.png. Həmişə BİRİNCİ addımdır."""
    return await _run("classify_document", fg.classify, image, agent, image=image)


@mcp.tool()
async def extract_invoice(image: str, agent: str = "orchestrator") -> dict:
    """E-qaimə-fakturanı OCR ilə xana-xana oxuyur (~30-60 san). Başlıq, sətirlər, yekunlar və
    hər sətirdə pozulan rəsmi düsturları qaytarır. Vəziyyəti work/<ad>.json-da saxlayır."""
    return await _run("extract_invoice", fg.extract, image, agent, image=image)


@mcp.tool()
async def show_invoice(image: str, agent: str = "orchestrator") -> dict:
    """Fakturanın cari vəziyyətini göstərir (dəyərlər, düstur xətaları, düzəlişlər, alət izi).
    Heç nəyi dəyişmir (readonly)."""
    return await _run("show_invoice", fg.show, image, agent, image=image)


@mcp.tool()
async def reread_cells(image: str, agent: str = "orchestrator") -> dict:
    """Öz-düzəltmə: düsturu pozulan xanaları 8 fərqli şəkil emalı ilə yenidən OCR edir və
    düsturları ödəyən OXUNMUŞ variantı seçir (~10-80 san). Heç nə uydurmur."""
    return await _run("reread_cells", fg.reread, image, agent, image=image)


@mcp.tool()
async def crop_row(image: str, line: str, agent: str = "orchestrator") -> dict:
    """Sətrin (line='3') və ya yekun sətrinin (line='total') sütun başlıqları ilə birlikdə
    böyüdülmüş şəklini work/crops/-a yazır. Sonra Read aləti ilə açıb rəqəmləri GÖZLƏ oxu."""
    return await _run("crop_row", fg.crop_row, image, agent, {"line": line}, image=image, line=line)


@mcp.tool()
async def crop_header(image: str, agent: str = "orchestrator") -> dict:
    """Başlıq hissəsinin (seriya, nömrə, tarix, təchizatçı, VÖEN) şəklini work/crops/-a yazır
    və hazırda oxunmuş dəyərləri qaytarır. Sonra Read aləti ilə aç."""
    return await _run("crop_header", fg.crop_header, image, agent, image=image)


@mcp.tool()
async def set_cells(image: str, line: str, values: dict, reason: str, agent: str = "orchestrator") -> dict:
    """Şəkildə GÖRDÜYÜN dəyərləri bir sətirə yazır. values: {"c6": 2.39, "c13": 0.43}.
    Sahələr: qty, price, c6, c9, c10, c11, c12, c13, c14 (yekun üçün line='total': c9, c13, c14).
    Yalnız bütün rəsmi düsturlar ödənirsə qəbul olunur, əks halda heç nə dəyişmir."""
    if isinstance(values, str):
        values = json.loads(values)
    return await _run("set_cells", fg.set_cells, image, agent, {"line": line, "values": values},
                      image=image, line=line, values=values, reason=reason)


@mcp.tool()
async def set_header(image: str, field: str, value: str, reason: str, agent: str = "orchestrator") -> dict:
    """Başlıq sahəsini şəkildə gördüyün dəyərlə düzəldir. field: supplier | voen | series | number | date."""
    return await _run("set_header", fg.set_header, image, agent, {"field": field, "value": value},
                      image=image, field=field, value=value, reason=reason)


@mcp.tool()
async def set_text(image: str, line: str, field: str, value: str, reason: str, agent: str = "orchestrator") -> dict:
    """Sətirdə mətn sahəsini şəkildə gördüyün dəyərlə düzəldir. field: name (məhsul adı) | unit (ölçü vahidi).
    Ad kataloqla, vahid həmin məhsulun kataloq vahidi ilə yoxlanılır."""
    return await _run("set_text", fg.set_text, image, agent, {"line": line, "field": field, "value": value},
                      image=image, line=line, field=field, value=value, reason=reason)


@mcp.tool()
async def validate_invoice(image: str, agent: str = "orchestrator") -> dict:
    """Deterministik yoxlama: rəsmi düsturlar, ƏDV 18%, kataloq qiyməti, dublikat (memory/ledger.json).
    status: green | yellow | red. Heç nəyi dəyişmir (readonly)."""
    return await _run("validate_invoice", fg.validate, image, agent, image=image)


@mcp.tool()
async def export_erp(image: str, decision: str, note: str = "", agent: str = "orchestrator") -> dict:
    """ERP Excel faylını output/-a yazır və fakturanı memory/ledger.json-a əlavə edir.
    decision: auto_green (yalnız status GREEN olanda) | human_approved | human_rejected | needs_review.
    YALNIZ orkestrator çağırır (işçilər yox), ledger-ə yazılar ardıcıl olsun."""
    return await _run("export_erp", fg.export, image, agent, {"decision": decision},
                      image=image, decision=decision, note=note)


@mcp.tool()
async def supplier_history(supplier: str = "", agent: str = "orchestrator") -> list:
    """memory/ledger.json-dan əvvəl emal olunmuş fakturalar (təchizatçı adına görə süzmək olar)."""
    return await _run("supplier_history", fg.history, "", agent, {"supplier": supplier}, supplier=supplier)


if __name__ == "__main__":
    mcp.run()
