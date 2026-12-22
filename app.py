from __future__ import annotations

import copy
import datetime
import os
from typing import Any

import streamlit as st

from shufersal_sync import (
    DEFAULT_STORE_ID,
    DEFAULT_STORE_NAME,
    EXCEL_OUTPUT_PATH,
    JSON_OUTPUT_PATH,
    export_to_excel,
    load_cached_branch_catalog,
    needs_daily_6am_sync,
    sync_branch_catalog,
)
from smart_engine import (
    build_cart_excel_bytes,
    build_search_index,
    classify_aisle,
    compute_smart_insights,
    format_whatsapp_summary,
    match_product_in_branch,
    normalize_hebrew,
    search_branch_products,
)
from storage import (
    DEFAULT_CATEGORIES,
    get_secret_safe,
    get_storage_status,
    load_all_data,
    log_event,
    now_ist_str,
    read_logs,
    save_all_data,
)

# --- הגדרות עמוד ---
st.set_page_config(
    page_title="CaPow Smart Fridge ⚡",
    page_icon="⚡",
    layout="centered",
)

# --- הזרקת CSS מותאם RTL ל-CaPow (ללא פגיעה באייקוני Material של Streamlit) ---
st.markdown(
    """
<style>
    @import url('https://fonts.googleapis.com/css2?family=Heebo:wght@400;500;700;900&display=swap');

    [data-testid="stHeader"] {
        display: none !important;
    }
    footer {
        visibility: hidden !important;
    }

    .stApp, .stApp .main {
        direction: rtl;
        font-family: 'Heebo', sans-serif;
    }

    /* שמירה על פונט Heebo בטקסטים מבלי לשבור אייקוני Material Symbols */
    .stApp p, .stApp h1, .stApp h2, .stApp h3, .stApp h4,
    .stApp label, .stApp input, .stApp textarea, .stApp button,
    .stMarkdown {
        font-family: 'Heebo', sans-serif !important;
    }

    [data-testid="stIconMaterial"], .material-symbols-rounded {
        font-family: 'Material Symbols Rounded' !important;
        direction: ltr !important;
    }

    .capow-title {
        background: linear-gradient(90deg, #0052D4 0%, #4364F7 50%, #6FB1FC 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        font-weight: 900;
    }

    div[data-baseweb="select"], div[data-baseweb="base-input"] input {
        direction: rtl;
    }

    div[data-baseweb="base-input"] > div, div[data-baseweb="select"] > div {
        border-radius: 10px !important;
        border: 1.5px solid #d1d5db !important;
        background-color: #f9fafb !important;
    }

    div[data-baseweb="base-input"] > div:focus-within, div[data-baseweb="select"] > div:focus-within {
        border-color: #4364F7 !important;
        box-shadow: 0 0 10px rgba(67, 100, 247, 0.2) !important;
    }

    .stButton > button {
        background: linear-gradient(90deg, #4364F7, #6FB1FC) !important;
        color: white !important;
        border: none !important;
        border-radius: 8px !important;
        padding: 8px 18px !important;
        font-weight: 700 !important;
        transition: all 0.2s ease !important;
        border-bottom: 3px solid #0052D4 !important;
    }

    .stButton > button:hover {
        transform: translateY(-1px) !important;
        box-shadow: 0 5px 14px rgba(67, 100, 247, 0.28) !important;
        color: white !important;
    }

    div[data-testid="stAlert"] {
        direction: rtl;
        border-radius: 10px !important;
        border-right: 5px solid #4364F7 !important;
        border-left: none !important;
    }

    .kpi-box {
        background: linear-gradient(135deg, #f8faff 0%, #eef4ff 100%);
        border: 1px solid #dbeafe;
        border-radius: 12px;
        padding: 12px 14px;
        text-align: center;
    }
    .kpi-val {
        font-size: 1.35rem;
        font-weight: 900;
        color: #1e40af;
    }
    .kpi-lbl {
        font-size: 0.82rem;
        color: #475569;
    }
    .stock-ok {
        display: inline-block;
        background: #dcfce7;
        color: #166534;
        border-radius: 999px;
        padding: 2px 8px;
        font-size: 0.76rem;
        font-weight: 700;
        margin-top: 4px;
    }
    .stock-miss {
        display: inline-block;
        background: #ffedd5;
        color: #9a3412;
        border-radius: 999px;
        padding: 2px 8px;
        font-size: 0.76rem;
        font-weight: 700;
        margin-top: 4px;
    }
    .promo-pill {
        display: inline-block;
        background: #fef3c7;
        color: #92400e;
        border-radius: 999px;
        padding: 2px 8px;
        font-size: 0.73rem;
        font-weight: 700;
        margin-top: 3px;
    }
    .in-cart-pill {
        display: inline-block;
        background: #dbeafe;
        color: #1d4ed8;
        border-radius: 999px;
        padding: 2px 8px;
        font-size: 0.75rem;
        font-weight: 700;
        margin-top: 3px;
    }
</style>
""",
    unsafe_allow_html=True,
)

# --- אתחול Session State ---
for key_name, default_val in [
    ("user_note", ""),
    ("add_qty", 1),
    ("add_urgent", False),
    ("pending_toast", None),
    ("shufersal_auto_checked_date", ""),
]:
    if key_name not in st.session_state:
        st.session_state[key_name] = default_val

if st.session_state["pending_toast"]:
    msg, icn = st.session_state["pending_toast"]
    st.toast(msg, icon=icn)
    st.session_state["pending_toast"] = None

# --- קריאת סודות בצורה בטוחה (ללא קריסה גם אם אין secrets.toml) ---
JSONBIN_API_KEY = get_secret_safe(st, "JSONBIN_API_KEY", "")
JSONBIN_BIN_ID = get_secret_safe(st, "JSONBIN_BIN_ID", "")
ADMIN_PASSWORD = get_secret_safe(st, "ADMIN_PASSWORD", "capow2026")
BUYER_PASSWORD = get_secret_safe(st, "BUYER_PASSWORD", "1234")


# --- טעינה חכמה וסינכרון יומי ב-06:00 של מלאי שופרסל רחוב האנרגיה 77 (סניף 90) ---
@st.cache_resource(show_spinner=False)
def get_indexed_shufersal_state(cache_buster: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    _ = cache_buster
    cat = load_cached_branch_catalog(JSON_OUTPUT_PATH)
    idx = build_search_index(cat)
    return cat, idx


def ensure_shufersal_daily_6am() -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    cached = load_cached_branch_catalog(JSON_OUTPUT_PATH)
    today_key = now_ist_str("%Y-%m-%d-%H")
    if needs_daily_6am_sync(cached) and st.session_state.get("shufersal_auto_checked_date") != today_key:
        st.session_state["shufersal_auto_checked_date"] = today_key
        try:
            log_event("INFO", "מבצע סנכרון אוטומטי יומי (06:00) מול שופרסל סניף האנרגיה 77 (סניף 90)...")
            cached = sync_branch_catalog(
                store_id=DEFAULT_STORE_ID,
                json_path=JSON_OUTPUT_PATH,
                excel_path=EXCEL_OUTPUT_PATH,
            )
            log_event("INFO", f"סנכרון שופרסל הצליח: {cached.get('total_items', 0)} מוצרים.")
        except Exception as exc:
            log_event("WARN", f"סנכרון שופרסל אוטומטי נכשל (ממשיך עם מטמון קיים): {exc}")

    buster = (cached or {}).get("synced_at_ist", "none")
    return get_indexed_shufersal_state(buster)


shufersal_catalog, shufersal_index = ensure_shufersal_daily_6am()

# --- טעינת נתוני המקרר ---
db_data = load_all_data(api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
shopping_list: list[dict[str, Any]] = db_data.get("shopping_list", [])
CATEGORIES: dict[str, list[dict[str, str]]] = db_data.get("categories", {})


# --- פונקציית הוספה חכמה (כולל הצבעת +1, כמות, דחיפות, וקוד מוצר משופרסל) ---
def add_product_to_list(
    name: str,
    emoji: str = "📦",
    shufersal_code: str = "",
    custom_price: float | None = None,
    explicit_qty: int | None = None,
    explicit_urgent: bool | None = None,
    explicit_note: str | None = None,
) -> None:
    note = (explicit_note if explicit_note is not None else st.session_state.get("user_note", "")).strip()
    qty = int(explicit_qty if explicit_qty is not None else st.session_state.get("add_qty", 1) or 1)
    urgent = bool(explicit_urgent if explicit_urgent is not None else st.session_state.get("add_urgent", False))

    if name == "אחר" and not note:
        st.session_state["pending_toast"] = ("⚠️ חובה להקליד הערה מה חסר לפני שמוסיפים 'אחר'!", "⚠️")
        return

    base_name = name if name != "אחר" else note
    display_item = f"{emoji} {name}" if name != "אחר" else f"{emoji} מוצר אחר"
    if note:
        display_item += f" ({note})"

    fresh_db = load_all_data(api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
    cur_list: list[dict[str, Any]] = fresh_db.get("shopping_list", [])

    # בדיקה אם המוצר כבר בעגלה -> העלאת כמות/ביקוש במקום שגיאה!
    norm_target = normalize_hebrew(base_name)
    matched_existing = None
    for existing in cur_list:
        ex_base = normalize_hebrew(existing.get("base_name") or existing.get("item", ""))
        if (shufersal_code and existing.get("shufersal_code") == shufersal_code) or (
            norm_target and ex_base == norm_target and existing.get("note", "") == note
        ):
            matched_existing = existing
            break

    if matched_existing is not None:
        matched_existing["qty"] = int(matched_existing.get("qty", 1)) + qty
        matched_existing["votes"] = int(matched_existing.get("votes", 1)) + 1
        if urgent:
            matched_existing["urgent"] = True
        toast_text = f"עודכן ביקוש בעגלה: {matched_existing['item']} (×{matched_existing['qty']}) 🔥"
    else:
        cur_list.append(
            {
                "item": display_item,
                "base_name": base_name,
                "emoji": emoji,
                "note": note,
                "qty": max(1, qty),
                "votes": 1,
                "urgent": urgent,
                "date": now_ist_str("%d/%m/%Y"),
                "added_ts": now_ist_str(),
                "shufersal_code": shufersal_code,
                "custom_price": custom_price,
            }
        )
        toast_text = f"התווסף לעגלה: {display_item} ⚡"

    # עדכון מונה מבוקשים להיסטוריה חכמה
    req_stats = fresh_db.setdefault("request_stats", {})
    req_stats[base_name] = int(req_stats.get(base_name, 0)) + 1

    fresh_db["shopping_list"] = cur_list
    ok, _ = save_all_data(fresh_db, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
    if ok:
        st.session_state["user_note"] = ""
        st.session_state["add_qty"] = 1
        st.session_state["add_urgent"] = False
        st.session_state["pending_toast"] = (toast_text, "✅")
    else:
        st.session_state["pending_toast"] = ("⚠️ שגיאה בשמירת הפריט.", "❌")


# --- העשרת עגלת הקניות מול מלאי ומחירי שופרסל האנרגיה 77 ---
enriched_cart: list[dict[str, Any]] = []
estimated_total_nis = 0.0
missing_in_branch_count = 0

for cart_item in shopping_list:
    b_name = cart_item.get("base_name") or cart_item.get("item", "")
    match_res = match_product_in_branch(
        query_name=b_name,
        indexed_catalog=shufersal_index,
        shufersal_code=cart_item.get("shufersal_code", ""),
    )
    best = match_res.get("best_match")
    unit_price = None
    promo_text = ""
    matched_name = ""
    matched_code = ""

    if best:
        unit_price = best.get("price") or 0.0
        matched_name = best.get("name", "")
        matched_code = best.get("code", "")
        if best.get("promos"):
            promo_text = best["promos"][0]
    elif cart_item.get("custom_price"):
        unit_price = float(cart_item["custom_price"])

    qty_val = max(1, int(cart_item.get("qty", 1) or 1))
    line_total = round((unit_price or 0.0) * qty_val, 2)
    estimated_total_nis += line_total
    if match_res.get("in_stock") is False:
        missing_in_branch_count += 1

    enriched_cart.append(
        {
            **cart_item,
            "aisle": classify_aisle(b_name),
            "in_stock": match_res.get("in_stock"),
            "matched_name": matched_name,
            "matched_code": matched_code,
            "unit_price": unit_price,
            "line_total": line_total,
            "promo_text": promo_text,
            "alternatives": match_res.get("alternatives", []),
        }
    )

# מיון דחופים לראש הרשימה
enriched_cart.sort(key=lambda x: (not x.get("urgent", False)))

cart_qty_by_norm: dict[str, int] = {}
for c_item in shopping_list:
    nm = normalize_hebrew(c_item.get("base_name") or c_item.get("item", ""))
    if nm:
        cart_qty_by_norm[nm] = cart_qty_by_norm.get(nm, 0) + int(c_item.get("qty", 1) or 1)

# --- כותרת ממותגת CaPow ---
st.markdown(
    '<h1 style="text-align: right; margin-top: 10px;">המקרר החכם של <span class="capow-title">CaPow</span> ⚡</h1>',
    unsafe_allow_html=True,
)
st.markdown(
    '<div style="text-align: right;"><p dir="ltr" style="direction: ltr; display: inline-block; font-size: 1.05rem; color: #6b7280; margin-top: -12px; margin-bottom: 16px;">100% Uptime for our team\'s energy! • מסונכרן עם שופרסל רחוב האנרגיה 77</p></div>',
    unsafe_allow_html=True,
)

# --- סרגל מדדים חכם (KPIs) ---
urgent_count = sum(1 for x in shopping_list if x.get("urgent"))
k1, k2, k3 = st.columns(3)
with k1:
    st.markdown(
        f'<div class="kpi-box"><div class="kpi-val">🛒 {len(shopping_list)}</div>'
        f'<div class="kpi-lbl">מוצרים ברשימה{f" ({urgent_count} דחופים 🚨)" if urgent_count else ""}</div></div>',
        unsafe_allow_html=True,
    )
with k2:
    price_disp = f"₪{estimated_total_nis:.2f}" if estimated_total_nis > 0 else "₪0"
    st.markdown(
        f'<div class="kpi-box"><div class="kpi-val">💰 {price_disp}</div>'
        f'<div class="kpi-lbl">אומדן סל בשופרסל האנרגיה</div></div>',
        unsafe_allow_html=True,
    )
with k3:
    if shufersal_catalog:
        shuf_count = f"{shufersal_catalog.get('total_items', 0):,}"
        shuf_sub = f"עודכן: {shufersal_catalog.get('synced_at_ist', '')[:16]}"
    else:
        shuf_count = "טרם סונכרן"
        shuf_sub = "לחצו לסנכרון סניף 90"
    st.markdown(
        f'<div class="kpi-box"><div class="kpi-val">🏪 {shuf_count}</div>'
        f'<div class="kpi-lbl">מוצרים בסניף האנרגיה 77<br><span style="font-size:0.72rem;">{shuf_sub}</span></div></div>',
        unsafe_allow_html=True,
    )

st.write("")

# --- פס סטטוס ואקסל שופרסל רחוב האנרגיה 77 ---
with st.expander("🏪 מצב מלאי וקובץ אקסל — שופרסל אקספרס רחוב האנרגיה 77 (סניף 90)", expanded=False):
    if shufersal_catalog:
        st.markdown(
            f"**סניף מחובר:** `{shufersal_catalog.get('store_name', DEFAULT_STORE_NAME)}` (קוד סניף `{shufersal_catalog.get('store_id', 90)}`)  \n"
            f"**עדכון אוטומטי:** מדי בוקר בשעה **06:00** (שעון ישראל) מתוך מאגר שקיפות המחירים הרשמי של שופרסל (`PriceFull` + `PromoFull`).  \n"
            f"**סנכרון אחרון:** `{shufersal_catalog.get('synced_at_ist', '')}` | **מוצרים פעילים בסניף:** `{shufersal_catalog.get('total_items', 0):,}` | **מוצרים במבצע:** `{shufersal_catalog.get('items_on_promo', 0):,}`"
        )
        st.caption(
            "💡 הנתונים משקפים את קטלוג המוצרים הפעיל, הברקודים, המחירים והמבצעים המפורסמים לסניף האנרגיה 77."
        )
    else:
        st.warning("קובץ הסניף טרם הורד בשרת זה. לחצו על 'סנכרן עכשיו משופרסל' כדי למשוך את הנתונים החיים.")

    b_sync_col, b_xlsx_col = st.columns(2)
    with b_sync_col:
        if st.button("🔄 סנכרן עכשיו משופרסל (האנרגיה 77)", use_container_width=True):
            with st.spinner("מושך קובץ PriceFull ו-PromoFull עדכני מסניף 90 (האנרגיה 77)..."):
                try:
                    updated = sync_branch_catalog(
                        store_id=DEFAULT_STORE_ID,
                        json_path=JSON_OUTPUT_PATH,
                        excel_path=EXCEL_OUTPUT_PATH,
                    )
                    st.cache_resource.clear()
                    st.session_state["pending_toast"] = (
                        f"סונכרנו {updated['total_items']:,} מוצרים מסניף האנרגיה 77! ✅",
                        "🏪",
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(f"לא ניתן היה למשוך ישירות כרגע: {exc}")

    with b_xlsx_col:
        if shufersal_catalog:
            if not os.path.exists(EXCEL_OUTPUT_PATH):
                try:
                    export_to_excel(shufersal_catalog, EXCEL_OUTPUT_PATH)
                except Exception:
                    pass
            if os.path.exists(EXCEL_OUTPUT_PATH):
                with open(EXCEL_OUTPUT_PATH, "rb") as xf:
                    st.download_button(
                        label="📥 הורד אקסל מלא של סניף האנרגיה (.xlsx)",
                        data=xf.read(),
                        file_name=f"shufersal_haenergia_90_{shufersal_catalog.get('synced_date_ist', 'latest')}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                    )

st.divider()

# --- 1. הגדרת אפשרויות הוספה מהירה (הערה, כמות, דחיפות) ---
st.markdown("### 1. מה חסר במקרר או במזווה? 👇")

opt_c1, opt_c2, opt_c3 = st.columns([3, 1, 1.3])
with opt_c1:
    st.text_input(
        "✍️ הערה מיוחדת (או פירוט למוצר 'אחר'):",
        key="user_note",
        placeholder="למשל: 'ללא לקטוז', '3 מארזים', או שם מוצר עבור 'אחר'...",
    )
with opt_c2:
    st.number_input("כמות:", min_value=1, max_value=20, step=1, key="add_qty")
with opt_c3:
    st.write("")
    st.checkbox("🚨 נגמר לגמרי! (דחוף)", key="add_urgent")

# --- שלוש לשוניות חכמות להוספת מוצרים ---
mode_catalog, mode_shufersal, mode_smart = st.tabs(
    [
        "⚡ קטלוג המשרד המהיר",
        "🔍 חיפוש במלאי שופרסל האנרגיה 77",
        "🧠 השלמה חכמה ומועדפים",
    ]
)

with mode_catalog:
    quick_filter = st.text_input(
        "🔎 סינון מהיר בקטלוג המשרד:",
        placeholder="הקלידו שם מוצר לסינון מהיר (למשל: חלב, קפה, לחם)...",
        key="catalog_quick_filter",
    ).strip()

    if quick_filter:
        # הצגת כל המוצרים התואמים מכל הקטגוריות יחד
        filtered_hits: list[tuple[str, dict[str, str]]] = []
        norm_qf = normalize_hebrew(quick_filter)
        for c_name, c_items in CATEGORIES.items():
            for it in c_items:
                if it["name"] != "אחר" and norm_qf in normalize_hebrew(it["name"]):
                    filtered_hits.append((c_name, it))

        if not filtered_hits:
            st.info(f"לא נמצא '{quick_filter}' בקטלוג הקבוע. חפשו בלשונית '🔍 חיפוש במלאי שופרסל האנרגיה 77' או הוסיפו דרך 'אחר'!")
        else:
            cols = st.columns(3)
            for idx, (c_name, item) in enumerate(filtered_hits):
                with cols[idx % 3]:
                    with st.container(border=True):
                        m_info = match_product_in_branch(item["name"], shufersal_index)
                        best_m = m_info.get("best_match")
                        in_c = cart_qty_by_norm.get(normalize_hebrew(item["name"]), 0)
                        badge_html = ""
                        if in_c:
                            badge_html += f'<div class="in-cart-pill">בעגלה ×{in_c}</div> '
                        if best_m:
                            badge_html += f'<div class="stock-ok">🟢 ₪{best_m["price"]:.2f} בסניף</div>'
                        elif m_info.get("in_stock") is False:
                            badge_html += '<div class="stock-miss">🟠 חסר בסניף 90</div>'

                        st.markdown(
                            f"<div style='text-align:center; font-size:1.08rem; font-weight:700;'>{item['emoji']} {item['name']}</div>"
                            f"<div style='text-align:center; min-height:28px;'>{badge_html}</div>",
                            unsafe_allow_html=True,
                        )
                        btn_lbl = "הוסף עוד +1 ⚡" if in_c else "הוסף ➕"
                        st.button(
                            btn_lbl,
                            key=f"flt_btn_{idx}_{c_name}_{item['name']}",
                            on_click=add_product_to_list,
                            args=(item["name"], item["emoji"]),
                            use_container_width=True,
                        )
    else:
        cat_tabs = st.tabs(list(CATEGORIES.keys()))
        for tab, (cat_name, items) in zip(cat_tabs, CATEGORIES.items()):
            with tab:
                cols = st.columns(3)
                for idx, item in enumerate(items):
                    with cols[idx % 3]:
                        with st.container(border=True):
                            in_c = cart_qty_by_norm.get(normalize_hebrew(item["name"]), 0)
                            badge_html = ""
                            if item["name"] != "אחר":
                                if in_c:
                                    badge_html += f'<div class="in-cart-pill">בעגלה ×{in_c}</div> '
                                m_info = match_product_in_branch(item["name"], shufersal_index)
                                best_m = m_info.get("best_match")
                                if best_m:
                                    badge_html += f'<div class="stock-ok">🟢 ₪{best_m["price"]:.2f}</div>'
                                    if best_m.get("promos"):
                                        badge_html += ' <div class="promo-pill">🏷️ מבצע</div>'
                                elif m_info.get("in_stock") is False:
                                    badge_html += '<div class="stock-miss">🟠 לא בסניף 90</div>'
                            else:
                                badge_html = '<div style="font-size:0.76rem; color:#6b7280;">הקלידו פירוט למעלה</div>'

                            st.markdown(
                                f"<div style='text-align:center; font-size:1.08rem; font-weight:700;'>{item['emoji']} {item['name']}</div>"
                                f"<div style='text-align:center; min-height:30px; margin-bottom:6px;'>{badge_html}</div>",
                                unsafe_allow_html=True,
                            )
                            btn_lbl = "הוסף עוד +1 ⚡" if in_c else "הוסף ➕"
                            st.button(
                                btn_lbl,
                                key=f"btn_{cat_name}_{idx}_{item['name']}",
                                on_click=add_product_to_list,
                                args=(item["name"], item["emoji"]),
                                use_container_width=True,
                            )

with mode_shufersal:
    st.markdown("#### 🏪 חיפוש ישיר בכל מוצרי שופרסל אקספרס — רחוב האנרגיה 77")
    if not shufersal_index:
        st.info("לחצו למעלה על '🔄 סנכרן עכשיו משופרסל' כדי לטעון את קטלוג הסניף.")
    else:
        s_col1, s_col2 = st.columns([3, 1.3])
        with s_col1:
            shuf_q = st.text_input(
                "חפשו כל מוצר, מותג או ברקוד בסניף האנרגיה 77:",
                placeholder="למשל: אלפרו, קוטג, טחינה, נספרסו, חטיף חלבון, פסטרמה...",
                key="shuf_direct_search",
            )
        with s_col2:
            st.write("")
            only_promos_chk = st.checkbox("🏷️ רק מוצרים במבצע", key="shuf_only_promos")

        results = search_branch_products(shuf_q, shufersal_index, only_promos=only_promos_chk, limit=24)
        if not shuf_q.strip() and not only_promos_chk:
            st.caption("💡 הקלידו מילת חיפוש או סמנו 'רק מוצרים במבצע' כדי לראות מה זמין בסניף מתחת למשרד.")
        elif not results:
            st.warning("לא נמצאו מוצרים תואמים בקטלוג של סניף שופרסל האנרגיה 77 — ייתכן שהמוצר אינו נמכר בסניף האקספרס הזה.")
        else:
            st.caption(f"נמצאו {len(results)} תוצאות מובילות בסניף האנרגיה 77:")
            for r_idx, prod in enumerate(results):
                with st.container(border=True):
                    rc1, rc2 = st.columns([3.5, 1.3])
                    with rc1:
                        brand_txt = f" | {prod['manufacturer']}" if prod.get("manufacturer") else ""
                        size_txt = f" ({prod['quantity']} {prod['unit_qty']})".strip() if prod.get("quantity") else ""
                        st.markdown(f"**🛒 {prod['name']}**{size_txt}{brand_txt}")
                        sub_line = f"💰 **₪{prod['price']:.2f}**  •  ברקוד: `{prod['code']}`"
                        if prod.get("promos"):
                            sub_line += f"  •  🏷️ **{prod['promos'][0]}**"
                        st.caption(sub_line)
                    with rc2:
                        st.button(
                            "הוסף לעגלה ➕",
                            key=f"add_shuf_{r_idx}_{prod['code']}",
                            on_click=add_product_to_list,
                            kwargs={
                                "name": prod["name"],
                                "emoji": "🛒",
                                "shufersal_code": prod["code"],
                                "custom_price": prod["price"],
                            },
                            use_container_width=True,
                        )

with mode_smart:
    insights = compute_smart_insights(db_data)
    st.markdown("#### 🧠 המלצות השלמה חכמות ומוצרים מבוקשים ב-CaPow")

    if insights["restock_suggestions"]:
        st.markdown("**🔄 מוצרים שהצוות מזמין בתדירות גבוהה ואינם כרגע בעגלה:**")
        s_cols = st.columns(min(3, len(insights["restock_suggestions"])))
        for s_idx, sug in enumerate(insights["restock_suggestions"]):
            with s_cols[s_idx % len(s_cols)]:
                with st.container(border=True):
                    em = sug.get("emoji", "⚡")
                    st.markdown(f"**{em} {sug['name']}**")
                    st.caption(f"הוזמן {sug['count']} פעמים")
                    st.button(
                        "הוסף להשלמה ➕",
                        key=f"sug_btn_{s_idx}_{sug['name']}",
                        on_click=add_product_to_list,
                        args=(sug["name"], em),
                        use_container_width=True,
                    )
    else:
        st.info("ככל שהצוות והקניין ישתמשו במערכת, המנוע החכם ילמד אילו מוצרים נגמרים קבוע ויציע להשלים אותם בלחיצה אחת!")

    if insights["top_favorites"]:
        st.markdown("**🏆 המוצרים המבוקשים ביותר במשרד:**")
        fav_text = "  •  ".join(f"**{f['name']}** ({f['count']})" for f in insights["top_favorites"])
        st.markdown(fav_text)

st.divider()

# --- אזור רשימת הקניות הנוכחית ומצב קניין חכם ---
cart_hdr_c1, cart_hdr_c2 = st.columns([2.4, 1.6])
with cart_hdr_c1:
    st.subheader("רשימת הקניות הנוכחית 🛒")
with cart_hdr_c2:
    group_by_aisle = st.toggle("🧭 מצב קניין (לפי מחלקות בסופר)", value=True)

if enriched_cart:
    if missing_in_branch_count > 0:
        st.warning(
            f"⚠️ שימו לב: **{missing_in_branch_count}** מהמוצרים ברשימה לא נמצאו בקטלוג של **שופרסל אקספרס האנרגיה 77** — הוצגו עבורם חלופות זמינות בסניף מתחת לכל פריט."
        )

    # כפתורי ייצוא ושיתוף מהיר לקניין
    exp_c1, exp_c2 = st.columns(2)
    with exp_c1:
        cart_xlsx_bytes = build_cart_excel_bytes(
            enriched_cart,
            store_name=(shufersal_catalog or {}).get("store_name", DEFAULT_STORE_NAME),
        )
        st.download_button(
            "📥 הורד רשימת קניות לאקסל (.xlsx)",
            data=cart_xlsx_bytes,
            file_name=f"capow_shopping_list_{now_ist_str('%Y%m%d')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    with exp_c2:
        with st.popover("📲 טקסט מוכן לוואטסאפ / Slack", use_container_width=True):
            wa_text = format_whatsapp_summary(
                enriched_cart,
                total_estimated=estimated_total_nis,
                store_name=(shufersal_catalog or {}).get("store_name", DEFAULT_STORE_NAME),
            )
            st.code(wa_text, language="markdown")

    with st.form("buyer_cart_form"):
        st.markdown("**סמנו ב-V את המוצרים שקניתם/אספתם:** (מה שלא יסומן יישאר בעגלה)")

        checked_map: dict[int, bool] = {}

        if group_by_aisle:
            aisle_groups: dict[str, list[tuple[int, dict[str, Any]]]] = {}
            for idx, item_row in enumerate(enriched_cart):
                aisle_groups.setdefault(item_row["aisle"], []).append((idx, item_row))

            for aisle_title, rows in aisle_groups.items():
                st.markdown(f"##### {aisle_title}")
                for idx, prod in rows:
                    urgent_tag = "🚨 **[דחוף]** " if prod.get("urgent") else ""
                    qty_tag = f" ×{prod['qty']}" if prod.get("qty", 1) > 1 else ""
                    votes_tag = f" • 🔥 {prod['votes']} ביקשו" if prod.get("votes", 1) > 1 else ""
                    price_tag = f" • 💰 ~₪{prod['line_total']:.2f}" if prod.get("unit_price") else ""
                    label = f"{urgent_tag}{prod['item']}{qty_tag}{price_tag}{votes_tag} 📅 [{prod['date']}]"
                    checked_map[idx] = st.checkbox(label, key=f"chk_prod_{idx}")

                    if prod.get("in_stock") is True and prod.get("matched_name"):
                        promo_str = f" | 🏷️ {prod['promo_text']}" if prod.get("promo_text") else ""
                        st.caption(f"   ↳ ✅ בשופרסל האנרגיה 77: **{prod['matched_name']}** (₪{prod['unit_price']:.2f}{promo_str})")
                    elif prod.get("in_stock") is False:
                        alt_names = ", ".join(
                            f"{a['name']} (₪{a['price']:.2f})" for a in prod.get("alternatives", [])[:2]
                        )
                        alt_hint = f" — חלופות זמינות בסניף: {alt_names}" if alt_names else ""
                        st.caption(f"   ↳ ⚠️ לא נמצא בקטלוג סניף האנרגיה 77{alt_hint}")
        else:
            for idx, prod in enumerate(enriched_cart):
                urgent_tag = "🚨 **[דחוף]** " if prod.get("urgent") else ""
                qty_tag = f" ×{prod['qty']}" if prod.get("qty", 1) > 1 else ""
                price_tag = f" • 💰 ~₪{prod['line_total']:.2f}" if prod.get("unit_price") else ""
                label = f"{urgent_tag}{prod['item']}{qty_tag}{price_tag} 📅 [נוסף ב: {prod['date']}]"
                checked_map[idx] = st.checkbox(label, key=f"chk_prod_flat_{idx}")

        if estimated_total_nis > 0:
            st.info(f"💰 **אומדן עלות כולל בסניף שופרסל האנרגיה 77:** כ-**₪{estimated_total_nis:.2f}**")

        buyer_password_input = st.text_input(
            "עדכון הרשימה דורש סיסמת קניין:",
            type="password",
            key="buyer_pwd_input",
        )
        submit_update = st.form_submit_button("עדכן עגלה (מחק את מה שסומן ב-V) 🗑️")

        if submit_update:
            if buyer_password_input == BUYER_PASSWORD:
                remaining_items = []
                bought_records = []
                bought_ts = now_ist_str("%d/%m/%Y %H:%M")

                for i, prod in enumerate(enriched_cart):
                    clean_entry = {
                        k: prod[k]
                        for k in (
                            "item",
                            "base_name",
                            "emoji",
                            "note",
                            "qty",
                            "votes",
                            "urgent",
                            "date",
                            "added_ts",
                            "shufersal_code",
                            "custom_price",
                        )
                        if k in prod
                    }
                    if checked_map.get(i, False):
                        bought_records.append(
                            {
                                "item": clean_entry.get("item", ""),
                                "base_name": clean_entry.get("base_name", ""),
                                "emoji": clean_entry.get("emoji", "📦"),
                                "qty": clean_entry.get("qty", 1),
                                "bought_at": bought_ts,
                            }
                        )
                    else:
                        remaining_items.append(clean_entry)

                db_data["shopping_list"] = remaining_items
                db_data.setdefault("purchase_history", []).extend(bought_records)

                ok, save_msg = save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                if ok:
                    st.session_state["pending_toast"] = (
                        f"העגלה עודכנה! ({len(bought_records)} מוצרים נאספו) 🧹",
                        "🗑️",
                    )
                    st.rerun()
                else:
                    st.error(f"שגיאה בעדכון: {save_msg}")
            elif buyer_password_input == "":
                st.warning("נא להזין סיסמת קניין כדי לעדכן את הרשימה.")
            else:
                st.error("סיסמה שגויה! הרשימה לא התעדכנה.")
else:
    st.info("אין חוסרים כרגע — הרובוטים והצוות ב-100% אנרגיה! 🤖⚡")

st.divider()

# --- ממשק מנהל: עריכת קטלוג וקטגוריות דינמיות ---
with st.expander("⚙️ ממשק מנהל (ניהול ועריכת הקטלוג)"):
    st.markdown("### הוספה, עריכה ושחזור של קטגוריות ומוצרים")
    admin_pwd = st.text_input("סיסמת מנהל:", type="password", key="admin_password_input")

    if admin_pwd == ADMIN_PASSWORD:
        st.success("גישת מנהל אושרה!")
        tab_add_cat, tab_edit_prod, tab_restore = st.tabs(
            ["📁 ניהול קטגוריות", "📦 ניהול מוצרים בקטגוריה", "🔄 איפוס ושחזור קטלוג"]
        )

        with tab_add_cat:
            new_cat_name = st.text_input(
                "שם קטגוריה חדשה (כולל אמוג'י, למשל '🧼 מוצרי ניקיון'):",
                key="new_cat_input",
            )
            if st.button("➕ הוסף קטגוריה"):
                if new_cat_name and new_cat_name not in db_data["categories"]:
                    db_data["categories"][new_cat_name] = [{"name": "אחר", "emoji": "❓"}]
                    ok, _ = save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                    if ok:
                        st.session_state["pending_toast"] = ("קטגוריה נוספה בהצלחה!", "✅")
                        st.rerun()

            st.markdown("---")
            if db_data["categories"]:
                cat_to_del = st.selectbox(
                    "בחר קטגוריה למחיקה:",
                    list(db_data["categories"].keys()),
                    key="cat_del_sel",
                )
                if st.button("🗑️ מחק קטגוריה שלמה"):
                    if len(db_data["categories"]) > 1:
                        del db_data["categories"][cat_to_del]
                        ok, _ = save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                        if ok:
                            st.session_state["pending_toast"] = ("קטגוריה נמחקה!", "🗑️")
                            st.rerun()
                    else:
                        st.warning("לא ניתן למחוק את הקטגוריה האחרונה במערכת.")

        with tab_edit_prod:
            if db_data["categories"]:
                cat_to_edit = st.selectbox(
                    "בחר קטגוריה לעריכה:",
                    list(db_data["categories"].keys()),
                    key="cat_edit_sel",
                )
                if cat_to_edit:
                    st.markdown("**➕ הוספת מוצר חדש לקטגוריה:**")
                    c_name, c_emj, c_btn = st.columns([3, 1, 1.2])
                    new_p_name = c_name.text_input("שם המוצר:", key=f"p_name_{cat_to_edit}").strip()
                    new_p_emoji = c_emj.text_input("אמוג'י:", key=f"p_emj_{cat_to_edit}").strip()

                    if c_btn.button("הוסף מוצר"):
                        if new_p_name:
                            new_item = {"name": new_p_name, "emoji": new_p_emoji or "📦"}
                            cat_list = db_data["categories"][cat_to_edit]
                            # שמירה על 'אחר' אחרון ברשימה בצורה בטוחה
                            if cat_list and cat_list[-1].get("name") == "אחר":
                                cat_list.insert(len(cat_list) - 1, new_item)
                            else:
                                cat_list.append(new_item)
                            ok, _ = save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                            if ok:
                                st.session_state["pending_toast"] = ("מוצר חדש נוסף לקטגוריה!", "✅")
                                st.rerun()

                    st.markdown("---")
                    st.markdown("**🗑️ מוצרים קיימים בקטגוריה:**")
                    for p_idx, p in enumerate(db_data["categories"][cat_to_edit]):
                        col1, col2 = st.columns([4, 1])
                        col1.markdown(f"{p['emoji']} {p['name']}")
                        if p["name"] != "אחר":
                            if col2.button("🗑️", key=f"del_{cat_to_edit}_{p_idx}_{p['name']}"):
                                db_data["categories"][cat_to_edit].pop(p_idx)
                                save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                                st.rerun()
                        else:
                            col2.markdown("🔒 **קבוע**")

        with tab_restore:
            st.markdown("אם תרצו להחזיר את כל קטגוריות ומוצרי ברירת המחדל של משרדי CaPow:")
            if st.button("🔄 שחזר קטלוג ברירת מחדל מלא של CaPow"):
                db_data["categories"] = copy.deepcopy(DEFAULT_CATEGORIES)
                ok, _ = save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                if ok:
                    st.session_state["pending_toast"] = ("קטלוג ברירת המחדל שוחזר בהצלחה!", "✅")
                    st.rerun()
    elif admin_pwd != "":
        st.error("סיסמת מנהל שגויה.")

# --- אבחון שרת, אחסון ולוגים ---
with st.expander("🩺 אבחון שרת, סנכרון ענן ולוגים (למפתחים)"):
    st_status = get_storage_status()
    mode_label = {
        "cloud_jsonbin": "🟢 מחובר לענן JSONBin.io + גיבוי SQLite מקומי",
        "local_sqlite_fallback": "🟡 עובד ברציפות על מסד SQLite מקומי (JSONBin חרג ממכסה או לא זמין)",
        "local_sqlite": "🟢 מסד נתונים מקומי רציף (SQLite WAL)",
    }.get(st_status.get("mode", ""), st_status.get("mode", ""))

    st.markdown(f"**מצב מסד נתונים:** {mode_label}")
    if st_status.get("last_error"):
        st.caption(f"פירוט תגובת JSONBin אחרונה: `{st_status['last_error']}`")

    d_c1, d_c2 = st.columns(2)
    with d_c1:
        if st.button("🔌 בדיקת שמירה ורענון מהענן", use_container_width=True):
            refreshed = load_all_data(
                api_key=JSONBIN_API_KEY,
                bin_id=JSONBIN_BIN_ID,
                force_cloud_refresh=True,
            )
            ok, msg = save_all_data(refreshed, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
            if ok:
                st.success(f"תקין! {msg} ⚡")
            else:
                st.error(f"בדיקה נכשלה: {msg}")
    with d_c2:
        st.caption(f"סנכרון אחרון: `{st_status.get('last_sync_ist', '')}`")

    logs_txt = read_logs()
    if logs_txt:
        st.text_area("📋 לוגים אחרונים של המערכת:", logs_txt, height=150, disabled=True)
