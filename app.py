# -*- coding: utf-8 -*-
"""
app.py - FakturaGuard demo interfeysi (Streamlit).
İşə sal:  python -m streamlit run app.py
Streamlit = Python kodunu veb səhifəyə çevirən kitabxana. Hər kliklə bu fayl yuxarıdan aşağı yenidən işləyir.
"""
import glob
import hashlib
import os

import pandas as pd
import streamlit as st

from orchestrator import overlay, record_decision, run, to_excel_bytes

st.set_page_config(page_title="FakturaGuard", page_icon="🧾", layout="wide")
rerun = getattr(st, "rerun", None) or st.experimental_rerun      # köhnə/yeni Streamlit versiyaları üçün

if "seen" not in st.session_state:          # dublikat aşkarı üçün: bu sessiyada qəbul olunmuş fakturalar
    st.session_state.seen = {}


@st.cache_resource(show_spinner=False)
def process(path, mtime, _seen):
    """Agent axınını bir dəfə işlədir və nəticəni yadda saxlayır (təkrar klikdə gözlətmir)."""
    return run(path, _seen)


# ------------------------------------------------------------ yan panel: faktura seçimi
st.sidebar.header("Faktura")
mode = st.sidebar.radio("Mənbə", ["Nümunə faktura", "Fayl yüklə"])
path = None
if mode == "Nümunə faktura":
    samples = sorted(glob.glob("data/images/*.png") + glob.glob("data/images/*.jpg"))
    if samples:
        path = st.sidebar.selectbox("Seç", samples, format_func=os.path.basename)
else:
    up = st.sidebar.file_uploader("Faktura şəkli", type=["png", "jpg", "jpeg"])
    if up is not None:
        os.makedirs("uploads", exist_ok=True)
        path = os.path.join("uploads", hashlib.md5(up.getvalue()).hexdigest()[:10] + "_" + up.name)
        if not os.path.exists(path):
            with open(path, "wb") as f:
                f.write(up.getvalue())
if st.sidebar.button("Tarixçəni sıfırla"):
    st.cache_resource.clear()
    st.session_state.seen = {}
    st.session_state.pop("active", None)
    rerun()

# ------------------------------------------------------------ başlıq
st.title("🧾 FakturaGuard")
st.caption("e-qaimə-faktura agenti: oxu → yoxla → öz-düzəlt → lazım olsa insana göstər")
if path is None:
    st.info("Soldan faktura seç və ya yüklə.")
    st.stop()
if st.button("▶ Faktura emal et", type="primary"):
    st.session_state.active = path
if st.session_state.get("active") != path:
    st.stop()

with st.spinner("Agent işləyir..."):
    case = process(path, os.path.getmtime(path), st.session_state.seen)

# ------------------------------------------------------------ status
color, label = {"green": ("#16a34a", "YAŞIL · yoxlamadan keçdi"),
                "yellow": ("#d97706", "SARI · insan baxmalıdır"),
                "red": ("#dc2626", "QIRMIZI · səhv tapıldı")}[case["status"]]
st.markdown(f"<div style='padding:14px 18px;border-radius:12px;background:{color};color:white;"
            f"font-size:26px;font-weight:700'>{label}</div>", unsafe_allow_html=True)
if case["approved"]:
    st.success("İnsan tərəfindən təsdiq edilib.")

left, right = st.columns([3, 2])

with right:
    t_trace, t_find, t_erp = st.tabs(["🤖 Agent izi", "⚠️ Tapıntılar", "📊 ERP cədvəli"])
    with t_trace:
        for s in case["trace"]:
            st.markdown(f"**{s['step']}. {s['agent']}**  \n_{s['why']}_  \n→ {s['result']}")
    with t_find:
        icon = {"red": "🔴", "yellow": "🟡", "info": "🔧"}
        shown = [f for f in case["findings"]]
        if not shown:
            st.write("Heç bir problem tapılmadı.")
        for f in shown:
            st.markdown(f"{icon[f['sev']]} {f['msg']}")
    with t_erp:
        if case["erp"] is not None:
            st.dataframe(case["erp"])
            if case["status"] == "green" or case["approved"]:
                st.download_button("⬇ Excel yüklə (ERP-yə hazır)", to_excel_bytes(case["erp"]),
                                   file_name="erp_faktura.xlsx",
                                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            else:
                st.warning("Excel insan təsdiqindən sonra yüklənəcək.")
        else:
            st.write("Bu sənəd üçün ERP cədvəli hazırlanmadı.")

with left:
    sel = None
    if case["invoice"]:
        nums = [l["no"] for l in case["invoice"]["lines"]]
        sel = st.selectbox("Sətir seç (mənbə fakturada işıqlanır)", [None] + nums,
                           format_func=lambda x: "—" if x is None else f"Sətir {x}")
    img = overlay(case, sel)
    if img is not None:
        st.image(img, caption="Qırmızı: kritik · Sarı: diqqət · Mavi: agent düzəltdi · Bənövşəyi: seçilmiş sətir")
    else:
        st.image(path)

# ------------------------------------------------------------ insan yoxlaması
if case["review"]:
    st.subheader("👤 İnsan yoxlaması")
    for r in case["review"]:
        st.write("• " + r)
    note = st.text_input("Qeyd (istəyə bağlı)")
    c1, c2 = st.columns(2)
    if c1.button("✅ Təsdiq et"):
        record_decision(case, "Təsdiq edildi", note)
        rerun()
    if c2.button("⛔ Rədd et"):
        record_decision(case, "Rədd edildi", note)
        rerun()
    if case["decisions"]:
        st.caption("Qərar jurnalı")
        st.table(pd.DataFrame(case["decisions"]))
