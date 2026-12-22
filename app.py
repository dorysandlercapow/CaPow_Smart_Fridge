from __future__ import annotations

import copy
import html
import os
import urllib.parse
from typing import Any

import streamlit as st

from image_resolver import (
    FAMILY_HERO_IMAGES,
    get_product_image_fast,
    render_inline_svg_illustration,
    render_product_visual_html,
    resolve_images_for_items,
)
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
    FAMILY_BY_ID,
    SMART_FAMILIES,
    analyze_cart_deals,
    browse_family_inventory,
    build_cart_excel_bytes,
    build_search_index,
    classify_aisle,
    compute_smart_insights,
    count_all_families,
    extract_clean_brand,
    format_whatsapp_summary,
    map_office_item_to_family_id,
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


def compact_html(raw_html: str) -> str:
    """
    Collapse multi-line indented HTML into a single clean HTML block starting at column 0.
    Prevents CommonMark from EVER misinterpreting 4-space indented HTML lines as <pre><code> blocks!
    """
    return " ".join(line.strip() for line in raw_html.splitlines() if line.strip())


# --- הגדרות עמוד ---
st.set_page_config(
    page_title="CaPow Smart Fridge 3.0 ⚡",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# --- עיצוב Ultra-Visual Supermarket UX (100% עברית מימין לשמאל RTL בכל הדפים והחלונות הקופצים!) ---
st.markdown(
    """<style>
@import url('https://fonts.googleapis.com/css2?family=Heebo:wght@400;500;600;700;800;900&display=swap');
[data-testid="stHeader"] { background: transparent !important; }
footer { visibility: hidden !important; }

/* RTL גורף לכל האתר כולל חלונות קופצים (st.dialog / BaseWeb Modal Portal מחוץ ל-stApp) */
html, body, .stApp,
[data-testid="stAppViewContainer"],
[data-testid="stMain"],
[data-baseweb="modal"],
[data-testid="stDialog"],
div[role="dialog"],
[data-baseweb="popover"],
[data-testid="stToastContainer"] {
    direction: rtl !important;
    text-align: right;
    font-family: 'Heebo', sans-serif;
}

.stApp {
    background: linear-gradient(180deg, #f4f8ff 0%, #f8fafc 45%, #ffffff 100%);
}
.stApp .block-container {
    max-width: 1200px !important;
    padding-top: 1.4rem !important;
    padding-bottom: 3.5rem !important;
    direction: rtl !important;
}

/* פונט Heebo בכל הטקסטים מבלי לפגוע באייקוני Material Symbols */
.stApp p, .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5,
.stApp label, .stApp input, .stApp textarea, .stApp button, .stMarkdown,
div[role="dialog"] p, div[role="dialog"] h1, div[role="dialog"] h2, div[role="dialog"] h3,
div[role="dialog"] label, div[role="dialog"] input, div[role="dialog"] button, div[role="dialog"] span {
    font-family: 'Heebo', sans-serif !important;
}
[data-testid="stIconMaterial"], .material-symbols-rounded, span[translate="no"] {
    font-family: 'Material Symbols Rounded' !important;
    direction: ltr !important;
    text-align: center !important;
}

/* כותרת וכפתור X של החלון הקופץ (כותרת בימין, כפתור סגירה X בשמאל!) */
div[role="dialog"] {
    direction: rtl !important;
    text-align: right !important;
}
div[role="dialog"] button[aria-label="Close"] {
    left: 16px !important;
    right: auto !important;
}
div[role="dialog"] [data-testid="stModalHeader"],
div[role="dialog"] > div > div:first-child {
    direction: rtl !important;
    text-align: right !important;
}

/* כיוון עמודות, טאבים וכפתורי סינון (Pills) מימין לשמאל */
[data-testid="stHorizontalBlock"],
[data-testid="stVerticalBlock"] {
    direction: rtl !important;
}
[data-baseweb="tab-list"] {
    direction: rtl !important;
    justify-content: flex-start !important;
    gap: 8px;
}
[data-testid="stButtonGroup"],
[data-testid="stButtonGroup"] > div,
[data-testid="stPills"],
[role="radiogroup"] {
    direction: rtl !important;
    justify-content: flex-start !important;
    text-align: right !important;
}

/* יישור תוויות, כותרות, טקסטים, כיתובים והתראות לימין (מונע ':מיון' הפוך!) */
[data-testid="stMarkdownContainer"],
[data-testid="stMarkdownContainer"] h1,
[data-testid="stMarkdownContainer"] h2,
[data-testid="stMarkdownContainer"] h3,
[data-testid="stMarkdownContainer"] h4,
[data-testid="stMarkdownContainer"] h5,
[data-testid="stWidgetLabel"],
[data-testid="stWidgetLabel"] p,
[data-testid="stCaptionContainer"],
[data-testid="stCaptionContainer"] p,
[data-testid="stCheckbox"] label,
[data-testid="stExpander"] summary {
    direction: rtl !important;
    text-align: right !important;
    justify-content: flex-start !important;
}

/* שדות קלט, חיפוש, Placeholder ותיבות בחירה (Selectbox) מימין לשמאל */
input, textarea,
div[data-baseweb="input"],
div[data-baseweb="base-input"],
div[data-baseweb="select"],
div[data-baseweb="select"] > div,
[role="listbox"], [role="option"] {
    direction: rtl !important;
    text-align: right !important;
}
input::placeholder, textarea::placeholder {
    direction: rtl !important;
    text-align: right !important;
}
div[data-baseweb="base-input"] > div, div[data-baseweb="select"] > div {
    border-radius: 12px !important;
    border: 1.5px solid #dbe3f0 !important;
    background-color: #ffffff !important;
    transition: all 0.2s ease !important;
}
div[data-baseweb="base-input"] > div:focus-within, div[data-baseweb="select"] > div:focus-within {
    border-color: #2563eb !important;
    box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.14) !important;
}

/* כפתורים */
.stButton > button[kind="primary"], .stFormSubmitButton > button {
    background: linear-gradient(135deg, #0052D4 0%, #2563eb 55%, #38bdf8 100%) !important;
    color: #ffffff !important;
    border: none !important;
    border-radius: 12px !important;
    padding: 0.48rem 0.9rem !important;
    font-weight: 800 !important;
    box-shadow: 0 4px 14px rgba(37, 99, 235, 0.22) !important;
    transition: all 0.18s ease !important;
    direction: rtl !important;
}
.stButton > button[kind="primary"]:hover, .stFormSubmitButton > button:hover {
    transform: translateY(-1px) !important;
    box-shadow: 0 7px 18px rgba(37, 99, 235, 0.32) !important;
    color: #ffffff !important;
}
.stButton > button[kind="secondary"] {
    background: #f8fafc !important;
    color: #1e3a8a !important;
    border: 1.5px solid #dbeafe !important;
    border-radius: 11px !important;
    padding: 0.38rem 0.75rem !important;
    font-size: 0.86rem !important;
    font-weight: 700 !important;
    transition: all 0.16s ease !important;
    direction: rtl !important;
}
.stButton > button[kind="secondary"]:hover {
    background: #eff6ff !important;
    border-color: #60a5fa !important;
    color: #1d4ed8 !important;
}

/* באנר עליון ממותג CaPow */
.capow-hero {
    background: linear-gradient(135deg, #0b192c 0%, #0f2c59 52%, #0052D4 100%);
    border-radius: 22px;
    padding: 24px 28px;
    color: #ffffff;
    box-shadow: 0 14px 34px rgba(15, 44, 89, 0.18);
    position: relative;
    overflow: hidden;
    margin-bottom: 16px;
    direction: rtl !important;
    text-align: right !important;
}
.hero-badge {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(255, 255, 255, 0.14);
    border: 1px solid rgba(255, 255, 255, 0.22);
    color: #e0f2fe;
    border-radius: 999px;
    padding: 4px 12px;
    font-size: 0.8rem;
    font-weight: 700;
    margin-bottom: 8px;
}
.hero-title { font-size: 2.05rem; font-weight: 900; margin: 0; line-height: 1.2; color: #ffffff; text-align: right !important; }
.hero-accent {
    background: linear-gradient(90deg, #60a5fa 0%, #38bdf8 50%, #a5f3fc 100%);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
}
.hero-sub { color: #cbd5e1; font-size: 0.96rem; margin-top: 6px; margin-bottom: 0; text-align: right !important; }

/* כרטיסי מדדים */
.kpi-glass {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 16px;
    padding: 14px 16px;
    box-shadow: 0 4px 14px rgba(15, 23, 42, 0.04);
    direction: rtl !important;
    text-align: right !important;
    height: 100%;
}
.kpi-top { font-size: 0.8rem; font-weight: 700; color: #64748b; margin-bottom: 4px; text-align: right !important; }
.kpi-num { font-size: 1.42rem; font-weight: 900; color: #0f172a; line-height: 1.2; text-align: right !important; }
.kpi-foot { font-size: 0.74rem; color: #2563eb; font-weight: 600; margin-top: 3px; text-align: right !important; }

/* כרטיסי מחלקות ומדפים */
.cat-shelf-card, .cat-shelf-card * { text-align: center !important; direction: rtl !important; }
.cat-shelf-card { padding: 2px 4px 4px 4px; }
.cat-img-wrap {
    height: 116px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: radial-gradient(circle at 50% 45%, #ffffff 50%, #eff6ff 100%);
    border-radius: 14px;
    margin-bottom: 10px;
    padding: 8px;
    position: relative;
    overflow: hidden;
}
.cat-img-wrap img {
    max-height: 98px;
    max-width: 90%;
    object-fit: contain;
    filter: drop-shadow(0 6px 10px rgba(15, 23, 42, 0.10));
    transition: transform 0.25s ease;
}
div[data-testid="stVerticalBlockBorderWrapper"]:hover .cat-img-wrap img { transform: scale(1.07); }
.cat-title { font-size: 1.04rem; font-weight: 800; color: #0f172a; margin-bottom: 2px; }
.cat-sub { font-size: 0.76rem; color: #64748b; min-height: 32px; line-height: 1.3; margin-bottom: 6px; }
.cat-count-pill {
    display: inline-block;
    background: #eff6ff;
    color: #1d4ed8;
    border: 1px solid #bfdbfe;
    border-radius: 999px;
    padding: 2px 9px;
    font-size: 0.73rem;
    font-weight: 700;
    margin-bottom: 6px;
}

/* כרטיסי מוצר — 100% יישור לימין */
.prod-stage {
    height: 134px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: radial-gradient(circle at 50% 45%, #ffffff 58%, #f1f5f9 100%);
    border-radius: 14px;
    padding: 10px;
    margin-bottom: 8px;
    position: relative;
    overflow: hidden;
}
.prod-stage img {
    filter: drop-shadow(0 5px 10px rgba(15, 23, 42, 0.09));
    transition: transform 0.22s ease;
}
div[data-testid="stVerticalBlockBorderWrapper"]:hover .prod-stage img { transform: scale(1.06); }
.badge-promo-top {
    position: absolute;
    top: 7px;
    right: 7px;
    background: linear-gradient(135deg, #f59e0b, #ea580c);
    color: #ffffff;
    font-size: 0.7rem;
    font-weight: 800;
    padding: 2px 8px;
    border-radius: 999px;
    box-shadow: 0 2px 6px rgba(234, 88, 12, 0.28);
    z-index: 2;
}
.badge-incart-top {
    position: absolute;
    top: 7px;
    left: 7px;
    background: #16a34a;
    color: #ffffff;
    font-size: 0.7rem;
    font-weight: 800;
    padding: 2px 8px;
    border-radius: 999px;
    box-shadow: 0 2px 6px rgba(22, 163, 74, 0.25);
    z-index: 2;
}
.prod-brand-row {
    direction: rtl !important;
    text-align: right !important;
    margin-bottom: 4px;
}
.prod-brand-pill {
    display: inline-block;
    background: #f1f5f9;
    color: #334155;
    font-size: 0.72rem;
    font-weight: 700;
    padding: 1px 8px;
    border-radius: 6px;
}
.prod-title {
    direction: rtl !important;
    text-align: right !important;
    font-size: 0.95rem;
    font-weight: 800;
    color: #0f172a;
    line-height: 1.28;
    min-height: 38px;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    margin-bottom: 4px;
}
.prod-meta-row {
    display: flex;
    flex-direction: row;
    direction: rtl !important;
    align-items: baseline;
    justify-content: space-between;
    margin-top: 4px;
    margin-bottom: 6px;
}
.prod-price { font-size: 1.12rem; font-weight: 900; color: #0052D4; }
.prod-weight { font-size: 0.75rem; color: #64748b; font-weight: 500; }
.prod-promo-desc {
    direction: rtl !important;
    text-align: right !important;
    background: #fffbeb;
    border: 1px solid #fde68a;
    color: #92400e;
    border-radius: 8px;
    padding: 3px 7px;
    font-size: 0.72rem;
    font-weight: 700;
    margin-bottom: 6px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.cart-row-flex { display: flex; align-items: center; gap: 14px; direction: rtl !important; text-align: right !important; }
.cart-thumb {
    width: 62px;
    height: 62px;
    min-width: 62px;
    border-radius: 12px;
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 4px;
    overflow: hidden;
}
div[data-testid="stVerticalBlockBorderWrapper"] {
    border-radius: 16px !important;
    border: 1px solid #e2e8f0 !important;
    background: #ffffff !important;
    box-shadow: 0 2px 10px rgba(15, 23, 42, 0.03) !important;
    transition: border-color 0.2s ease, box-shadow 0.2s ease !important;
    direction: rtl !important;
}
div[data-testid="stVerticalBlockBorderWrapper"]:hover {
    border-color: #bfdbfe !important;
    box-shadow: 0 8px 22px rgba(37, 99, 235, 0.08) !important;
}
div[data-testid="stAlert"] { direction: rtl !important; text-align: right !important; border-radius: 14px !important; }
</style>""",
    unsafe_allow_html=True,
)

# --- אתחול Session State ---
for key_name, default_val in [
    ("requester_name", ""),
    ("user_note", ""),
    ("add_qty", 1),
    ("add_urgent", False),
    ("pending_toast", None),
    ("shufersal_auto_checked_date", ""),
    ("dialog_added_count", 0),
    ("inline_selected_family", None),
]:
    if key_name not in st.session_state:
        st.session_state[key_name] = default_val

if st.session_state["pending_toast"]:
    msg, icn = st.session_state["pending_toast"]
    st.toast(msg, icon=icn)
    st.session_state["pending_toast"] = None

# --- קריאת סודות בצורה בטוחה ---
JSONBIN_API_KEY = get_secret_safe(st, "JSONBIN_API_KEY", "")
JSONBIN_BIN_ID = get_secret_safe(st, "JSONBIN_BIN_ID", "")
ADMIN_PASSWORD = get_secret_safe(st, "ADMIN_PASSWORD", "capow2026")
BUYER_PASSWORD = get_secret_safe(st, "BUYER_PASSWORD", "1234")

INDEX_SCHEMA_VERSION = "v3.3_rtl_clean"


# --- טעינה חכמה וסינכרון יומי ב-06:00 של מלאי שופרסל רחוב האנרגיה 77 (סניף 90) ---
@st.cache_resource(show_spinner=False)
def get_indexed_shufersal_state(
    cache_buster: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, dict[str, int]]]:
    _ = cache_buster
    cat = load_cached_branch_catalog(JSON_OUTPUT_PATH)
    idx = build_search_index(cat)
    fam_stats = count_all_families(idx)
    return cat, idx, fam_stats


def ensure_shufersal_daily_6am() -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, dict[str, int]]]:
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

    buster = f"{INDEX_SCHEMA_VERSION}_{(cached or {}).get('synced_at_ist', 'seed_preview')}"
    return get_indexed_shufersal_state(buster)


shufersal_catalog, shufersal_index, family_stats = ensure_shufersal_daily_6am()

# --- טעינת נתוני המקרר ---
db_data = load_all_data(api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
shopping_list: list[dict[str, Any]] = db_data.get("shopping_list", [])
CATEGORIES: dict[str, list[dict[str, str]]] = db_data.get("categories", {})


def get_cart_maps(cur_list: list[dict[str, Any]]) -> tuple[dict[str, int], dict[str, int]]:
    by_code: dict[str, int] = {}
    by_norm: dict[str, int] = {}
    for c_item in cur_list:
        q = int(c_item.get("qty", 1) or 1)
        sc = str(c_item.get("shufersal_code") or "").strip()
        if sc:
            by_code[sc] = by_code.get(sc, 0) + q
        nm = normalize_hebrew(c_item.get("base_name") or c_item.get("item", ""))
        if nm:
            by_norm[nm] = by_norm.get(nm, 0) + q
    return by_code, by_norm


cart_qty_by_code, cart_qty_by_norm = get_cart_maps(shopping_list)


# --- פונקציית הוספה חכמה לעגלה (תומכת בתמונת מוצר, ברקוד, מותג ושם המבקש) ---
def add_product_to_list(
    name: str,
    emoji: str = "🛒",
    shufersal_code: str = "",
    custom_price: float | None = None,
    image_url: str = "",
    explicit_qty: int | None = None,
    explicit_urgent: bool | None = None,
    explicit_note: str | None = None,
    from_dialog: bool = False,
) -> bool:
    note = (explicit_note if explicit_note is not None else st.session_state.get("user_note", "")).strip()
    qty = int(explicit_qty if explicit_qty is not None else st.session_state.get("add_qty", 1) or 1)
    urgent = bool(explicit_urgent if explicit_urgent is not None else st.session_state.get("add_urgent", False))
    requester = str(st.session_state.get("requester_name", "") or "").strip()

    if name == "אחר" and not note:
        st.toast("⚠️ חובה להקליד הערה מה חסר לפני שמוסיפים 'אחר'!", icon="⚠️")
        return False

    base_name = name if name != "אחר" else note
    display_item = f"{emoji} {name}" if name != "אחר" else f"{emoji} {note}"
    if note and name != "אחר":
        display_item += f" ({note})"

    if not image_url and base_name:
        resolved_img, is_real = get_product_image_fast(
            code=shufersal_code,
            name=base_name,
            emoji=emoji,
            staple_alias=base_name,
        )
        if is_real:
            image_url = resolved_img

    fresh_db = load_all_data(api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
    cur_list: list[dict[str, Any]] = fresh_db.get("shopping_list", [])

    norm_target = normalize_hebrew(base_name)
    matched_existing = None
    for existing in cur_list:
        ex_base = normalize_hebrew(existing.get("base_name") or existing.get("item", ""))
        if (shufersal_code and existing.get("shufersal_code") == shufersal_code and existing.get("note", "") == note) or (
            norm_target and ex_base == norm_target and existing.get("note", "") == note
        ):
            matched_existing = existing
            break

    if matched_existing is not None:
        matched_existing["qty"] = int(matched_existing.get("qty", 1)) + max(1, qty)
        matched_existing["votes"] = int(matched_existing.get("votes", 1)) + 1
        if urgent:
            matched_existing["urgent"] = True
        if image_url and not matched_existing.get("image_url"):
            matched_existing["image_url"] = image_url
        if requester:
            reqs = matched_existing.setdefault("requesters", [])
            if requester not in reqs:
                reqs.append(requester)
        toast_text = f"עודכן בעגלה: {matched_existing['base_name']} (×{matched_existing['qty']}) 🔥"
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
                "image_url": image_url,
                "requesters": [requester] if requester else [],
            }
        )
        toast_text = f"נוסף למקרר: {base_name} ⚡"

    req_stats = fresh_db.setdefault("request_stats", {})
    req_stats[base_name] = int(req_stats.get(base_name, 0)) + 1

    fresh_db["shopping_list"] = cur_list
    ok, _ = save_all_data(fresh_db, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
    if ok:
        if from_dialog:
            st.session_state["dialog_added_count"] = int(st.session_state.get("dialog_added_count", 0)) + max(1, qty)
            st.toast(toast_text, icon="✅")
        else:
            st.session_state["user_note"] = ""
            st.session_state["add_qty"] = 1
            st.session_state["add_urgent"] = False
            st.session_state["pending_toast"] = (toast_text, "✅")
        return True

    st.toast("⚠️ שגיאה בשמירת הפריט.", icon="❌")
    return False


def adjust_cart_item_qty(item_idx: int, delta: int) -> None:
    fresh_db = load_all_data(api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
    cur_list: list[dict[str, Any]] = fresh_db.get("shopping_list", [])
    if 0 <= item_idx < len(cur_list):
        new_q = int(cur_list[item_idx].get("qty", 1)) + delta
        if new_q <= 0:
            removed = cur_list.pop(item_idx)
            msg = f"הוסר מהעגלה: {removed.get('base_name', '')}"
        else:
            cur_list[item_idx]["qty"] = new_q
            msg = f"עודכנה כמות: {cur_list[item_idx].get('base_name', '')} (×{new_q})"
        fresh_db["shopping_list"] = cur_list
        save_all_data(fresh_db, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
        st.session_state["pending_toast"] = (msg, "🛒")


# --- רכיב בחירת פילטרים עם תמיכה אוטומטית ב-st.pills וב-fallback ---
def render_pill_selector(label: str, options: list[str], key: str, default_val: str | None = None) -> str:
    if not options:
        return ""
    default_pick = default_val if default_val in options else options[0]
    if hasattr(st, "pills"):
        picked = st.pills(label, options=options, default=default_pick, key=key)
        return picked if picked in options else default_pick
    return st.radio(label, options=options, horizontal=True, key=key)


# --- רינדור גריד כרטיסי מוצר ויזואליים אמיתיים משופרסל ---
def render_visual_product_grid(
    products: list[dict[str, Any]],
    key_prefix: str,
    context_query: str = "",
    emoji_default: str = "🛒",
    cols_count: int = 3,
    inside_dialog: bool = False,
) -> None:
    if not products:
        st.info("לא נמצאו מוצרים תואמים לסינון הנוכחי — נסו לבחור 'כל החברות' או לנקות את שדה החיפוש.")
        return

    resolved_map = resolve_images_for_items(
        products[:24],
        context_query=context_query,
        max_network_skus=8,
    )

    live_db = load_all_data(api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID) if inside_dialog else db_data
    live_by_code, live_by_norm = get_cart_maps(live_db.get("shopping_list", []))

    cols = st.columns(cols_count)
    for idx, prod in enumerate(products):
        code = str(prod.get("code") or "").strip()
        p_name = str(prod.get("name") or "").strip()
        brand = prod.get("clean_brand") or extract_clean_brand(prod)
        price = float(prod.get("price") or 0.0)
        qty_str = f"{prod.get('quantity', '')} {prod.get('unit_qty', '')}".strip()
        promos = prod.get("promos") or []

        img_url = resolved_map.get(code) or prod.get("image_url") or ""
        if not img_url or not img_url.startswith("https://"):
            img_url, _ = get_product_image_fast(
                code=code,
                name=p_name,
                manufacturer=brand,
                emoji=emoji_default,
            )

        in_cart_qty = live_by_code.get(code, 0) or live_by_norm.get(normalize_hebrew(p_name), 0)

        safe_name = html.escape(p_name)
        safe_brand = html.escape(brand)
        safe_qty = html.escape(qty_str)
        visual_inner = render_product_visual_html(
            img_url=img_url,
            alt_text=p_name,
            emoji=emoji_default,
            brand_or_label=brand,
            max_h=114,
        )

        promo_top_html = '<span class="badge-promo-top">🏷️ מבצע</span>' if promos else ""
        incart_top_html = f'<span class="badge-incart-top">בעגלה ×{in_cart_qty} ✓</span>' if in_cart_qty else ""
        promo_line_html = (
            f'<div class="prod-promo-desc" title="{html.escape(promos[0])}">🏷️ {html.escape(promos[0])}</div>'
            if promos
            else '<div style="height:27px;"></div>'
        )
        price_str = f"₪{price:.2f}" if price > 0 else "במלאי"

        with cols[idx % cols_count]:
            with st.container(border=True):
                st.markdown(
                    compact_html(
                        f"""
                        <div dir="rtl" style="direction:rtl;text-align:right;">
                            <div class="prod-stage">{promo_top_html}{incart_top_html}{visual_inner}</div>
                            <div class="prod-brand-row"><span class="prod-brand-pill">{safe_brand}</span></div>
                            <div class="prod-title" title="{safe_name}">{safe_name}</div>
                            <div class="prod-meta-row">
                                <span class="prod-price">{price_str}</span>
                                <span class="prod-weight">{safe_qty}</span>
                            </div>
                            {promo_line_html}
                        </div>
                        """
                    ),
                    unsafe_allow_html=True,
                )
                btn_txt = f"הוסף עוד +1 (בעגלה ×{in_cart_qty}) ⚡" if in_cart_qty else "הוסף למקרר ⚡"
                if st.button(
                    btn_txt,
                    key=f"{key_prefix}_{idx}_{code}_{p_name[:10]}",
                    type="primary" if not in_cart_qty else "secondary",
                    use_container_width=True,
                ):
                    add_product_to_list(
                        name=f"{p_name} ({brand})" if brand not in p_name and brand != "מותגים נוספים" else p_name,
                        emoji=emoji_default,
                        shufersal_code=code,
                        custom_price=price if price > 0 else None,
                        image_url=img_url if img_url.startswith("https://") else "",
                        from_dialog=inside_dialog,
                    )
                    if not inside_dialog:
                        st.rerun()


# --- חווית המדף הוויזואלי (תוך-דיאלוג או Inline): סינון לפי חברות, תתי-סוגים, מחירים ותמונות אמיתיות ---
def render_family_shelf_explorer(
    family_id: str,
    preset_search: str = "",
    inside_dialog: bool = False,
) -> None:
    fam = FAMILY_BY_ID.get(family_id, SMART_FAMILIES[0])
    scope_prefix = f"dlg_{family_id}" if inside_dialog else f"inl_{family_id}"

    search_key = f"{scope_prefix}_q"
    if preset_search and search_key not in st.session_state:
        st.session_state[search_key] = preset_search

    base_scan = browse_family_inventory(family_id=family_id, indexed_catalog=shufersal_index)

    if inside_dialog:
        st.markdown(
            compact_html(
                """
                <style>
                div[role="dialog"], [data-testid="stDialog"], [data-baseweb="modal"] { direction: rtl !important; text-align: right !important; }
                div[role="dialog"] button[aria-label="Close"] { left: 16px !important; right: auto !important; }
                div[role="dialog"] [data-testid="stHorizontalBlock"] { direction: rtl !important; }
                div[role="dialog"] [data-testid="stButtonGroup"], div[role="dialog"] [data-testid="stButtonGroup"] > div { direction: rtl !important; justify-content: flex-start !important; }
                div[role="dialog"] [data-testid="stWidgetLabel"], div[role="dialog"] [data-testid="stWidgetLabel"] p, div[role="dialog"] [data-testid="stCaptionContainer"] p { direction: rtl !important; text-align: right !important; width: 100%; }
                div[role="dialog"] input { direction: rtl !important; text-align: right !important; }
                </style>
                """
            ),
            unsafe_allow_html=True,
        )
        top_c1, top_c2 = st.columns([3.2, 1.3])
        with top_c1:
            added_now = int(st.session_state.get("dialog_added_count", 0))
            live_total = len(load_all_data(api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID).get("shopping_list", []))
            st.markdown(
                f"**{fam['emoji']} {fam['title']}** — נמצאו **{base_scan['total_in_family']}** מוצרים במלאי "
                f"| 🛒 בעגלה כרגע: **{live_total}** פריטים"
                + (f" *(+{added_now} נוספו כעת!)*" if added_now else "")
            )
        with top_c2:
            if st.button("✅ סיום בחירה וחזרה לעגלה", key=f"{scope_prefix}_finish", type="primary", use_container_width=True):
                st.session_state["dialog_added_count"] = 0
                st.rerun()

    brand_label_to_val: dict[str, str] = {f"כל החברות ({base_scan['total_in_family']})": "all"}
    for b_name, b_cnt in base_scan["brands"][:12]:
        brand_label_to_val[f"{b_name} ({b_cnt})"] = b_name

    picked_brand_lbl = render_pill_selector(
        "🏢 בחרו חברה / מותג:",
        options=list(brand_label_to_val.keys()),
        key=f"{scope_prefix}_brand",
    )
    selected_brand = brand_label_to_val.get(picked_brand_lbl, "all")

    subtypes = fam.get("subtypes", [])
    selected_subtype = "all"
    if len(subtypes) > 1:
        sub_lbl_map = {lbl: sid for sid, lbl, _kws in subtypes}
        picked_sub_lbl = render_pill_selector(
            "✨ סינון לפי סוג:",
            options=list(sub_lbl_map.keys()),
            key=f"{scope_prefix}_sub",
        )
        selected_subtype = sub_lbl_map.get(picked_sub_lbl, "all")

    f_c1, f_c2, f_c3 = st.columns([2.4, 1.3, 1.1])
    with f_c1:
        within_q = st.text_input(
            "🔎 חיפוש ממוקד במדף זה:",
            placeholder="למשל: וניל, תות, 5%, ללא סוכר, מארז...",
            key=search_key,
        )
    with f_c2:
        sort_label_map = {
            "⭐ מומלץ ופופולרי": "recommended",
            "🏷️ מבצעים תחילה": "promos_first",
            "💰 מחיר: מהזול ליקר": "price_asc",
            "💎 מחיר: מהיקר לזול": "price_desc",
        }
        picked_sort_lbl = st.selectbox("מיון:", list(sort_label_map.keys()), key=f"{scope_prefix}_sort")
        sort_mode = sort_label_map[picked_sort_lbl]
    with f_c3:
        st.write("")
        st.write("")
        only_promos = st.checkbox("🏷️ רק במבצע", key=f"{scope_prefix}_promo")

    filtered_res = browse_family_inventory(
        family_id=family_id,
        indexed_catalog=shufersal_index,
        brand_filter=selected_brand,
        subtype_id=selected_subtype,
        search_within=within_q,
        only_promos=only_promos,
        sort_by=sort_mode,
    )

    items_matched = filtered_res["items"]
    limit_key = f"{scope_prefix}_limit"
    if limit_key not in st.session_state:
        st.session_state[limit_key] = 18
    show_n = int(st.session_state[limit_key])

    st.caption(
        f"מציג **{min(len(items_matched), show_n)}** מתוך **{len(items_matched)}** מוצרים זמינים בסניף שופרסל האנרגיה 77:"
    )

    harvest_ctx = f"{fam['harvest_query']} {selected_brand if selected_brand != 'all' else ''} {within_q}".strip()
    render_visual_product_grid(
        products=items_matched[:show_n],
        key_prefix=f"{scope_prefix}_grid",
        context_query=harvest_ctx,
        emoji_default=fam["emoji"],
        cols_count=3,
        inside_dialog=inside_dialog,
    )

    if len(items_matched) > show_n:
        if st.button(
            f"👇 הצג עוד מוצרים ({len(items_matched) - show_n} נוספים במדף)",
            key=f"{scope_prefix}_more",
            type="secondary",
            use_container_width=True,
        ):
            st.session_state[limit_key] = show_n + 18


if hasattr(st, "dialog"):

    @st.dialog("🏪 מדף הסופר הוויזואלי — שופרסל האנרגיה 77", width="large")
    def open_visual_shelf_modal(family_id: str, preset_search: str = "") -> None:
        render_family_shelf_explorer(family_id=family_id, preset_search=preset_search, inside_dialog=True)

else:

    def open_visual_shelf_modal(family_id: str, preset_search: str = "") -> None:
        st.session_state["inline_selected_family"] = (family_id, preset_search)


# --- העשרת עגלת הקניות הנוכחית מול מלאי, תמונות ומחירי שופרסל האנרגיה 77 ---
enriched_cart: list[dict[str, Any]] = []
estimated_total_nis = 0.0
missing_in_branch_count = 0
total_units_in_cart = 0

for orig_idx, cart_item in enumerate(shopping_list):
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
    matched_code = cart_item.get("shufersal_code", "")

    if best:
        unit_price = best.get("price") or 0.0
        matched_name = best.get("name", "")
        matched_code = best.get("code", "") or matched_code
        if best.get("promos"):
            promo_text = best["promos"][0]
    elif cart_item.get("custom_price"):
        unit_price = float(cart_item["custom_price"])

    qty_val = max(1, int(cart_item.get("qty", 1) or 1))
    total_units_in_cart += qty_val
    line_total = round((unit_price or 0.0) * qty_val, 2)
    estimated_total_nis += line_total
    if shufersal_catalog and match_res.get("in_stock") is False:
        missing_in_branch_count += 1

    thumb_url = cart_item.get("image_url") or ""
    if not thumb_url or not thumb_url.startswith("https://"):
        thumb_url, _ = get_product_image_fast(
            code=matched_code,
            name=matched_name or b_name,
            emoji=cart_item.get("emoji", "🛒"),
            staple_alias=b_name,
        )

    enriched_cart.append(
        {
            **cart_item,
            "_orig_idx": orig_idx,
            "aisle": classify_aisle(b_name),
            "in_stock": match_res.get("in_stock") if shufersal_catalog else True,
            "matched_name": matched_name,
            "matched_code": matched_code,
            "unit_price": unit_price,
            "line_total": line_total,
            "promo_text": promo_text,
            "thumb_url": thumb_url,
            "alternatives": match_res.get("alternatives", []),
        }
    )

enriched_cart.sort(key=lambda x: (not x.get("urgent", False), x.get("aisle", "")))

# --- באנר Hero עליון בסגנון Super-App ---
sync_badge_txt = (
    f"🟢 מחובר למלאי שופרסל האנרגיה 77 • עודכן {shufersal_catalog.get('synced_at_ist', '')[:16]}"
    if shufersal_catalog
    else "⚡ מצב קטלוג ויזואלי מהיר • לחצו למטה לסנכרון מלא מול סניף 90"
)
st.markdown(
    compact_html(
        f"""
        <div class="capow-hero">
            <div class="hero-badge">{html.escape(sync_badge_txt)}</div>
            <h1 class="hero-title">המקרר החכם של <span class="hero-accent">CaPow 3.0</span> ⚡</h1>
            <p class="hero-sub">100% Uptime for our team's energy! • בוחרים מוצר לפי תמונה אמיתית, חברה ומלאי חי בסניף שופרסל רחוב האנרגיה 77</p>
        </div>
        """
    ),
    unsafe_allow_html=True,
)

# --- 4 כרטיסי KPI מזכוכית ---
urgent_count = sum(1 for x in shopping_list if x.get("urgent"))
k1, k2, k3, k4 = st.columns(4)
with k1:
    st.markdown(
        compact_html(
            f"""
            <div class="kpi-glass">
                <div class="kpi-top">🛒 עגלת המשרד</div>
                <div class="kpi-num">{len(shopping_list)} מוצרים ({total_units_in_cart} יח')</div>
                <div class="kpi-foot">{f"🚨 {urgent_count} מסומנים דחוף!" if urgent_count else "מוכן לקנייה הבאה"}</div>
            </div>
            """
        ),
        unsafe_allow_html=True,
    )
with k2:
    price_disp = f"₪{estimated_total_nis:,.2f}" if estimated_total_nis > 0 else "₪0.00"
    st.markdown(
        compact_html(
            f"""
            <div class="kpi-glass">
                <div class="kpi-top">💰 אומדן בסניף האנרגיה</div>
                <div class="kpi-num">{price_disp}</div>
                <div class="kpi-foot">לפי מחירי סניף 90 העדכניים</div>
            </div>
            """
        ),
        unsafe_allow_html=True,
    )
with k3:
    promo_total = (shufersal_catalog or {}).get("items_on_promo", 0)
    st.markdown(
        compact_html(
            f"""
            <div class="kpi-glass">
                <div class="kpi-top">🏷️ מבצעים חמים בסניף</div>
                <div class="kpi-num">{promo_total:,} מבצעים</div>
                <div class="kpi-foot">מסומנים אוטומטית על המוצרים</div>
            </div>
            """
        ),
        unsafe_allow_html=True,
    )
with k4:
    branch_total = (shufersal_catalog or {}).get("total_items", len(shufersal_index))
    st.markdown(
        compact_html(
            f"""
            <div class="kpi-glass">
                <div class="kpi-top">🏪 קטלוג האנרגיה 77</div>
                <div class="kpi-num">{branch_total:,} פריטים</div>
                <div class="kpi-foot">מתעדכן אוטומטית כל בוקר ב-06:00</div>
            </div>
            """
        ),
        unsafe_allow_html=True,
    )

st.write("")

# --- סרגל פרסונליזציה ואפשרויות הוספה ---
with st.container(border=True):
    p_c1, p_c2, p_c3, p_c4 = st.columns([1.6, 2.5, 0.9, 1.2])
    with p_c1:
        st.text_input(
            "👋 מי מוסיף? (אופציונלי):",
            key="requester_name",
            placeholder="למשל: דורי (יוצג ליד המוצר)",
        )
    with p_c2:
        st.text_input(
            "✍️ הערה מיוחדת / בקשה למוצר 'אחר':",
            key="user_note",
            placeholder="למשל: 'בננות ירוקות', 'ללא לקטוז', או פירוט ל'אחר'...",
        )
    with p_c3:
        st.number_input("🔢 כמות:", min_value=1, max_value=20, step=1, key="add_qty")
    with p_c4:
        st.write("")
        st.write("")
        st.checkbox("🚨 נגמר לגמרי! (דחוף)", key="add_urgent")

# --- לשוניות חוויית הסופר הוויזואלית ---
tab_supermarket, tab_office_quick, tab_smart_deals = st.tabs(
    [
        "🏪 מדפי הסופר הוויזואליים (בחירה לפי סוג, חברה ותמונה)",
        "⚡ הקבועים של CaPow (הזמנה בלחיצה)",
        "🔥 מבצעים חמים והמלצות חכמות",
    ]
)

with tab_supermarket:
    s_bar1, s_bar2 = st.columns([3.8, 1.2])
    with s_bar1:
        global_visual_q = st.text_input(
            "🔎 חיפוש ויזואלי מהיר בכל סניף שופרסל האנרגיה 77 (עם תמונות ומותגים):",
            placeholder="הקלידו למשל: יוגורט, דנונה פרו, מולר, קוטג', קולה זירו, אלפרו, במבה, קפסולות...",
            key="global_visual_search",
        ).strip()
    with s_bar2:
        st.write("")
        st.write("")
        global_only_promo = st.checkbox("🏷️ רק מוצרים במבצע", key="global_visual_promo")

    if global_visual_q or global_only_promo:
        raw_hits = search_branch_products(
            global_visual_q,
            shufersal_index,
            only_promos=global_only_promo,
            limit=60,
        )
        if not raw_hits:
            st.warning(
                f"לא נמצאו מוצרים עבור '{global_visual_q}' בקטלוג סניף האנרגיה 77. ניתן להוסיף בקשה חופשית בלשונית 'הקבועים של CaPow'!"
            )
        else:
            hit_brands: dict[str, int] = {}
            for h in raw_hits:
                b = h.get("clean_brand") or extract_clean_brand(h)
                hit_brands[b] = hit_brands.get(b, 0) + 1
            sorted_hit_brands = sorted(hit_brands.items(), key=lambda kv: (kv[0] == "מותגים נוספים", -kv[1]))
            b_map = {f"כל החברות ({len(raw_hits)})": "all"}
            for bn, bc in sorted_hit_brands[:10]:
                b_map[f"{bn} ({bc})"] = bn

            picked_search_b = render_pill_selector(
                "🏢 סינון תוצאות לפי חברה:",
                options=list(b_map.keys()),
                key="search_brand_pills",
            )
            chosen_b = b_map.get(picked_search_b, "all")
            shown_hits = [
                h for h in raw_hits if chosen_b == "all" or (h.get("clean_brand") or extract_clean_brand(h)) == chosen_b
            ]
            st.caption(f"נמצאו **{len(shown_hits)}** מוצרים תואמים בסניף האנרגיה 77:")
            render_visual_product_grid(
                products=shown_hits[:24],
                key_prefix="glob_vis",
                context_query=global_visual_q,
                cols_count=4,
                inside_dialog=False,
            )
        st.divider()

    st.markdown("#### 🛍️ בחרו מחלקה כדי לראות את כל הסוגים, החברות והתמונות בסניף האנרגיה 77:")

    if st.session_state.get("inline_selected_family"):
        inl_fam_id, inl_preset = st.session_state["inline_selected_family"]
        with st.container(border=True):
            if st.button("✖️ סגור מדף פתוח", key="close_inl_shelf", type="secondary"):
                st.session_state["inline_selected_family"] = None
                st.rerun()
            render_family_shelf_explorer(inl_fam_id, preset_search=inl_preset, inside_dialog=False)

    shelf_cols = st.columns(4)
    for f_idx, fam in enumerate(SMART_FAMILIES):
        fid = fam["id"]
        f_stat = family_stats.get(fid, {"total": 0, "promos": 0, "brands": 0})
        hero_img = FAMILY_HERO_IMAGES.get(fid, "")
        cat_vis_html = render_product_visual_html(
            img_url=hero_img,
            alt_text=fam["title"],
            emoji=fam["emoji"],
            brand_or_label=fam["title"],
            max_h=96,
        )
        promo_chip = (
            f' • <span style="color:#ea580c;">🏷️ {f_stat["promos"]} במבצע</span>'
            if f_stat.get("promos", 0) > 0
            else ""
        )

        with shelf_cols[f_idx % 4]:
            with st.container(border=True):
                st.markdown(
                    compact_html(
                        f"""
                        <div class="cat-shelf-card">
                            <div class="cat-img-wrap">{cat_vis_html}</div>
                            <div class="cat-title">{fam['emoji']} {html.escape(fam['title'])}</div>
                            <div class="cat-sub">{html.escape(fam['subtitle'])}</div>
                            <div class="cat-count-pill">{f_stat['total']} מוצרים • {f_stat['brands']} חברות{promo_chip}</div>
                        </div>
                        """
                    ),
                    unsafe_allow_html=True,
                )
                if st.button(
                    "בחרו סוג ומותג 📸",
                    key=f"open_shelf_{fid}",
                    type="primary",
                    use_container_width=True,
                ):
                    st.session_state["dialog_added_count"] = 0
                    open_visual_shelf_modal(fid)

with tab_office_quick:
    st.markdown("#### ⚡ הזמנה מהירה מתוך קטלוג הקבועים של המשרד (כולל בקשת 'אחר')")
    cat_tabs = st.tabs(list(CATEGORIES.keys()))
    for c_tab, (cat_name, items) in zip(cat_tabs, CATEGORIES.items()):
        with c_tab:
            q_cols = st.columns(4)
            for idx, item in enumerate(items):
                p_name = item["name"]
                p_emj = item.get("emoji", "📦")
                in_c = cart_qty_by_norm.get(normalize_hebrew(p_name), 0)

                with q_cols[idx % 4]:
                    with st.container(border=True):
                        if p_name == "אחר":
                            svg_other = render_inline_svg_illustration("✍️", "בקשה חופשית", size_px=100)
                            st.markdown(
                                compact_html(
                                    f"""
                                    <div class="prod-stage">{svg_other}</div>
                                    <div class="prod-title" style="text-align:center;">❓ מוצר אחר (הקלידו למעלה)</div>
                                    <div style="text-align:center;font-size:0.77rem;color:#64748b;margin-bottom:14px;">
                                        רשמו בשדה 'הערה מיוחדת' למעלה ולחצו הוסף
                                    </div>
                                    """
                                ),
                                unsafe_allow_html=True,
                            )
                            st.button(
                                "הוסף בקשה חופשית ➕",
                                key=f"q_other_{cat_name}_{idx}",
                                type="secondary",
                                on_click=add_product_to_list,
                                args=("אחר", "❓"),
                                use_container_width=True,
                            )
                        else:
                            m_info = match_product_in_branch(p_name, shufersal_index)
                            best_m = m_info.get("best_match")
                            matched_code = best_m.get("code", "") if best_m else ""
                            img_u, _ = get_product_image_fast(
                                code=matched_code,
                                name=best_m.get("name", p_name) if best_m else p_name,
                                emoji=p_emj,
                                staple_alias=p_name,
                            )
                            vis_html = render_product_visual_html(
                                img_url=img_u,
                                alt_text=p_name,
                                emoji=p_emj,
                                brand_or_label=p_name,
                                max_h=112,
                            )
                            price_lbl = f"₪{best_m['price']:.2f}" if best_m and best_m.get("price") else "קטלוג משרד"
                            promo_badge = (
                                '<span class="badge-promo-top">🏷️ מבצע</span>'
                                if best_m and best_m.get("promos")
                                else ""
                            )
                            incart_badge = (
                                f'<span class="badge-incart-top">בעגלה ×{in_c} ✓</span>' if in_c else ""
                            )

                            st.markdown(
                                compact_html(
                                    f"""
                                    <div dir="rtl" style="direction:rtl;text-align:right;">
                                        <div class="prod-stage">{promo_badge}{incart_badge}{vis_html}</div>
                                        <div class="prod-title">{p_emj} {html.escape(p_name)}</div>
                                        <div class="prod-meta-row">
                                            <span class="prod-price">{price_lbl}</span>
                                            <span class="prod-weight">האנרגיה 77</span>
                                        </div>
                                    </div>
                                    """
                                ),
                                unsafe_allow_html=True,
                            )
                            st.button(
                                f"הוסף עוד +1 (×{in_c}) ⚡" if in_c else "הוסף למקרר ⚡",
                                key=f"q_add_{cat_name}_{idx}_{p_name}",
                                type="primary",
                                on_click=add_product_to_list,
                                kwargs={
                                    "name": p_name,
                                    "emoji": p_emj,
                                    "shufersal_code": matched_code,
                                    "image_url": img_u if img_u.startswith("https://") else "",
                                },
                                use_container_width=True,
                            )
                            target_fam = map_office_item_to_family_id(p_name, cat_name)
                            head_word = p_name.split(" ")[0]
                            if st.button(
                                "בחירת חברה / סוג 🔍",
                                key=f"q_var_{cat_name}_{idx}_{p_name}",
                                type="secondary",
                                use_container_width=True,
                            ):
                                st.session_state["dialog_added_count"] = 0
                                open_visual_shelf_modal(target_fam, preset_search=head_word)

with tab_smart_deals:
    insights = compute_smart_insights(db_data)
    if insights["restock_suggestions"]:
        st.markdown("#### 🔄 מוצרים שהצוות מזמין קבוע ואינם כרגע בעגלה:")
        sug_cols = st.columns(min(4, max(2, len(insights["restock_suggestions"]))))
        for s_idx, sug in enumerate(insights["restock_suggestions"]):
            em = sug.get("emoji", "⚡")
            m_info = match_product_in_branch(sug["name"], shufersal_index)
            best_m = m_info.get("best_match")
            img_u, _ = get_product_image_fast(
                code=(best_m or {}).get("code", ""),
                name=sug["name"],
                emoji=em,
                staple_alias=sug["name"],
            )
            sug_vis = render_product_visual_html(img_u, sug["name"], emoji=em, max_h=88)
            with sug_cols[s_idx % len(sug_cols)]:
                with st.container(border=True):
                    st.markdown(
                        compact_html(
                            f"""
                            <div class="prod-stage" style="height:105px;">{sug_vis}</div>
                            <div class="prod-title">{em} {html.escape(sug['name'])}</div>
                            <div style="font-size:0.76rem;color:#64748b;margin-bottom:6px;">הוזמן {sug['count']} פעמים בצוות</div>
                            """
                        ),
                        unsafe_allow_html=True,
                    )
                    st.button(
                        "השלם לעגלה ⚡",
                        key=f"restock_{s_idx}_{sug['name']}",
                        type="primary",
                        on_click=add_product_to_list,
                        args=(sug["name"], em),
                        use_container_width=True,
                    )
        st.divider()

    st.markdown("#### 🔥 מבצעים בולטים עכשיו בשופרסל אקספרס האנרגיה 77:")
    promo_showcase: list[dict[str, Any]] = []
    seen_promo_codes: set[str] = set()
    for fid in ("yogurt", "cheese", "soft_drinks", "coffee_tea", "salty_snacks", "sweets_bars"):
        res_p = browse_family_inventory(fid, shufersal_index, only_promos=True, sort_by="recommended")
        for it in res_p["items"][:3]:
            if it["code"] not in seen_promo_codes:
                seen_promo_codes.add(it["code"])
                promo_showcase.append(it)
    if promo_showcase:
        render_visual_product_grid(
            products=promo_showcase[:12],
            key_prefix="hot_promos",
            context_query="מבצע יוגורט קפה חטיפים",
            cols_count=4,
            inside_dialog=False,
        )
    else:
        st.info("לחצו על 'סנכרן עכשיו משופרסל' בתיבת המלאי למטה כדי לטעון את המבצעים היומיים החיים של סניף 90.")

    if insights["top_favorites"]:
        st.markdown("#### 🏆 מצעד המבוקשים של צוות CaPow:")
        st.markdown("  •  ".join(f"**{f['name']}** ({f['count']} הזמנות)" for f in insights["top_favorites"]))

st.divider()

# --- אזור עגלת הקניות הוויזואלית + מצב קניין בסופר ---
c_hdr1, c_hdr2 = st.columns([2.6, 1.4])
with c_hdr1:
    st.markdown("### 🛒 עגלת הקניות החכמה ומצב קניין בסופר")
with c_hdr2:
    group_by_aisle = st.toggle("🧭 סידור לפי מחלקות בסופר (מצב קניין)", value=True)

if enriched_cart:
    deal_tips = analyze_cart_deals(enriched_cart)
    for t_idx, tip in enumerate(deal_tips[:3]):
        d_c1, d_c2 = st.columns([4, 1.2])
        with d_c1:
            st.info(f"💡 **אופטימיזציית מבצע בסניף האנרגיה 77 — {tip['item_name']}:** {tip['message']}")
        with d_c2:
            st.write("")
            st.button(
                f"הוסף +{tip['need_more']} למבצע ⚡",
                key=f"deal_boost_{t_idx}_{tip['cart_idx']}",
                type="primary",
                on_click=adjust_cart_item_qty,
                args=(enriched_cart[tip["cart_idx"]]["_orig_idx"], tip["need_more"]),
                use_container_width=True,
            )

    if missing_in_branch_count > 0:
        st.warning(
            f"⚠️ **{missing_in_branch_count}** פריטים לא זוהו במלאי הישיר של סניף האנרגיה 77 — מוצגות חלופות זמינות מתחת לפריט."
        )

    tool_c1, tool_c2 = st.columns(2)
    with tool_c1:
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
    with tool_c2:
        with st.popover("📲 העתק רשימה מוכנה לוואטסאפ / Slack", use_container_width=True):
            wa_text = format_whatsapp_summary(
                enriched_cart,
                total_estimated=estimated_total_nis,
                store_name=(shufersal_catalog or {}).get("store_name", DEFAULT_STORE_NAME),
            )
            st.code(wa_text, language="markdown")

    st.caption("טיפ לקניין: סמנו ב-V את המוצרים שכבר אספתם לעגלה בסופר, והזינו סיסמת קניין למטה לעדכון הרשימה.")

    checked_by_orig_idx: dict[int, bool] = {}
    aisle_buckets: list[tuple[str, list[dict[str, Any]]]] = []
    if group_by_aisle:
        grouped_dict: dict[str, list[dict[str, Any]]] = {}
        for row in enriched_cart:
            grouped_dict.setdefault(row["aisle"], []).append(row)
        aisle_buckets = list(grouped_dict.items())
    else:
        aisle_buckets = [("📋 כל המוצרים ברשימה", enriched_cart)]

    for aisle_name, rows in aisle_buckets:
        st.markdown(f"##### {aisle_name}")
        for prod in rows:
            orig_i = prod["_orig_idx"]
            thumb_inner = render_product_visual_html(
                img_url=prod.get("thumb_url", ""),
                alt_text=prod.get("item", ""),
                emoji=prod.get("emoji", "🛒"),
                max_h=50,
            )

            with st.container(border=True):
                r_chk, r_card, r_ctrl = st.columns([0.45, 3.6, 1.15])
                with r_chk:
                    st.write("")
                    checked_by_orig_idx[orig_i] = st.checkbox(
                        "נאסף",
                        key=f"buyer_chk_{orig_i}",
                        label_visibility="collapsed",
                    )
                with r_card:
                    urgent_badge = (
                        '<span style="background:#fee2e2;color:#b91c1c;padding:2px 7px;border-radius:6px;font-size:0.74rem;font-weight:800;margin-left:6px;">🚨 דחוף</span>'
                        if prod.get("urgent")
                        else ""
                    )
                    reqs = prod.get("requesters") or []
                    req_html = (
                        f' • <span style="color:#1d4ed8;font-weight:700;">👤 ביקשו: {html.escape(", ".join(reqs))}</span>'
                        if reqs
                        else (f' • 🔥 {prod["votes"]} ביקשו' if prod.get("votes", 1) > 1 else "")
                    )
                    price_html = (
                        f'<span style="color:#0052D4;font-weight:800;">₪{prod["line_total"]:.2f}</span> '
                        f'<span style="color:#64748b;font-size:0.78rem;">(₪{prod["unit_price"]:.2f} ליח\')</span>'
                        if prod.get("unit_price")
                        else '<span style="color:#64748b;font-size:0.78rem;">ללא תמחור</span>'
                    )
                    promo_sub = (
                        f' • <span style="background:#fef3c7;color:#92400e;padding:1px 6px;border-radius:6px;font-weight:700;">🏷️ {html.escape(prod["promo_text"])}</span>'
                        if prod.get("promo_text")
                        else ""
                    )
                    alt_sub = ""
                    if prod.get("in_stock") is False and prod.get("alternatives"):
                        alts_str = ", ".join(f"{a['name']} (₪{a['price']:.2f})" for a in prod["alternatives"][:2])
                        alt_sub = f'<div style="font-size:0.76rem;color:#b45309;margin-top:2px;">⚠️ חלופות זמינות בסניף: {html.escape(alts_str)}</div>'

                    st.markdown(
                        compact_html(
                            f"""
                            <div class="cart-row-flex">
                                <div class="cart-thumb">{thumb_inner}</div>
                                <div style="flex:1;">
                                    <div style="font-size:1rem;font-weight:800;color:#0f172a;">
                                        {urgent_badge}{html.escape(prod['item'])} <span style="color:#2563eb;">×{prod['qty']}</span>
                                    </div>
                                    <div style="font-size:0.81rem;color:#475569;margin-top:2px;">
                                        {price_html}{promo_sub}{req_html} • 📅 {html.escape(prod.get('date', ''))}
                                    </div>
                                    {alt_sub}
                                </div>
                            </div>
                            """
                        ),
                        unsafe_allow_html=True,
                    )
                with r_ctrl:
                    st.write("")
                    m_col, p_col = st.columns(2)
                    with m_col:
                        st.button(
                            "➖",
                            key=f"dec_c_{orig_i}",
                            type="secondary",
                            on_click=adjust_cart_item_qty,
                            args=(orig_i, -1),
                            use_container_width=True,
                        )
                    with p_col:
                        st.button(
                            "➕",
                            key=f"inc_c_{orig_i}",
                            type="secondary",
                            on_click=adjust_cart_item_qty,
                            args=(orig_i, 1),
                            use_container_width=True,
                        )

    checked_count = sum(1 for v in checked_by_orig_idx.values() if v)
    if checked_count > 0:
        st.progress(
            checked_count / max(1, len(enriched_cart)),
            text=f"🛍️ נאספו {checked_count} מתוך {len(enriched_cart)} שורות מוצרים!",
        )

    with st.container(border=True):
        b_col1, b_col2 = st.columns([2.2, 1.4])
        with b_col1:
            buyer_password_input = st.text_input(
                "🔐 סיסמת קניין (לסיום קנייה והסרת המוצרים שסומנו ב-V):",
                type="password",
                key="buyer_pwd_input",
            )
        with b_col2:
            st.write("")
            st.write("")
            if st.button("עדכן עגלה (הסר מה שסומן ב-V) 🧹", type="primary", use_container_width=True):
                if buyer_password_input == BUYER_PASSWORD:
                    remaining_items = []
                    bought_records = []
                    bought_ts = now_ist_str("%d/%m/%Y %H:%M")

                    for orig_idx, raw_prod in enumerate(shopping_list):
                        if checked_by_orig_idx.get(orig_idx, False):
                            bought_records.append(
                                {
                                    "item": raw_prod.get("item", ""),
                                    "base_name": raw_prod.get("base_name", ""),
                                    "emoji": raw_prod.get("emoji", "📦"),
                                    "qty": raw_prod.get("qty", 1),
                                    "bought_at": bought_ts,
                                }
                            )
                        else:
                            remaining_items.append(raw_prod)

                    db_data["shopping_list"] = remaining_items
                    db_data.setdefault("purchase_history", []).extend(bought_records)
                    ok, save_msg = save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                    if ok:
                        st.session_state["pending_toast"] = (
                            f"העגלה עודכנה! ({len(bought_records)} מוצרים נאספו למקרר) ⚡",
                            "✅",
                        )
                        st.rerun()
                    else:
                        st.error(f"שגיאה בעדכון: {save_msg}")
                elif buyer_password_input == "":
                    st.warning("נא להזין סיסמת קניין כדי לעדכן את הרשימה.")
                else:
                    st.error("סיסמת קניין שגויה!")
else:
    st.info("✨ העגלה ריקה כרגע — הרובוטים והצוות של CaPow ב-100% אנרגיה! לחצו על כל מחלקה למעלה כדי לבחור מוצרים עם תמונות.")

st.divider()

# --- תיבת סנכרון ואקסל מלא של שופרסל רחוב האנרגיה 77 ---
with st.expander("🏪 סנכרון מלאי והורדת קובץ אקסל — שופרסל אקספרס רחוב האנרגיה 77 (סניף 90)", expanded=False):
    if shufersal_catalog:
        st.markdown(
            f"**סניף מחובר:** `{shufersal_catalog.get('store_name', DEFAULT_STORE_NAME)}` (קוד סניף `{shufersal_catalog.get('store_id', 90)}`)  \n"
            f"**עדכון אוטומטי:** מדי בוקר ב-**06:00** (שעון ישראל) מתוך מאגר השקיפות הרשמי של שופרסל (`PriceFull` + `PromoFull` + תמונות אונליין).  \n"
            f"**סנכרון אחרון:** `{shufersal_catalog.get('synced_at_ist', '')}` | **מוצרים פעילים:** `{shufersal_catalog.get('total_items', 0):,}` | **במבצע:** `{shufersal_catalog.get('items_on_promo', 0):,}`"
        )
    else:
        st.warning("קטלוג הסניף המלא טרם נשמר בשרת זה — לחצו על 'סנכרן עכשיו משופרסל' למשיכת כל ~3,072 המוצרים החיים של סניף 90.")

    b_sync_col, b_xlsx_col = st.columns(2)
    with b_sync_col:
        if st.button("🔄 סנכרן עכשיו משופרסל (האנרגיה 77)", type="primary", use_container_width=True):
            with st.spinner("מושך קובץ PriceFull, PromoFull ותמונות מוצרים מסניף 90 (האנרגיה 77)..."):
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

# --- ממשק מנהל + פוסטר QR להדפסה על דלת המקרר ---
with st.expander("⚙️ ממשק מנהל, עריכת קטלוג ופוסטר QR לדלת המקרר"):
    adm_tab_qr, adm_tab_edit = st.tabs(["📱 פוסטר QR לדלת המקרר במשרד", "🔐 עריכת קטלוג קבועים (מנהל)"])

    with adm_tab_qr:
        app_url = "https://capow-fridge.streamlit.app/"
        qr_img_src = f"https://api.qrserver.com/v1/create-qr-code/?size=220x220&margin=8&data={urllib.parse.quote(app_url)}"
        st.markdown(
            compact_html(
                f"""
                <div style="background:linear-gradient(135deg,#0f2c59,#0052D4);color:white;border-radius:20px;padding:24px;text-align:center;max-width:440px;margin:0 auto;">
                    <div style="font-size:1.5rem;font-weight:900;margin-bottom:6px;">נגמר החלב או היוגורט? ⚡</div>
                    <div style="font-size:0.95rem;color:#dbeafe;margin-bottom:16px;">סרקו מהטלפון מול המקרר ובחרו בדיוק את המוצר והמותג שבא לכם!</div>
                    <div style="background:white;display:inline-block;padding:12px;border-radius:16px;box-shadow:0 8px 24px rgba(0,0,0,0.2);">
                        <img src="{qr_img_src}" alt="QR Code" width="190" height="190" />
                    </div>
                    <div style="font-size:0.82rem;color:#bfdbfe;margin-top:12px;direction:ltr;">capow-fridge.streamlit.app</div>
                </div>
                """
            ),
            unsafe_allow_html=True,
        )
        st.caption("💡 טיפ: אפשר לצלם מסך או להדפיס ולהצמיד עם מגנט לדלת המקרר ב-CaPow!")

    with adm_tab_edit:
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
                if st.button("➕ הוסף קטגוריה", type="primary"):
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
                    if st.button("🗑️ מחק קטגוריה שלמה", type="secondary"):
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

                        if c_btn.button("הוסף מוצר", type="primary"):
                            if new_p_name:
                                new_item = {"name": new_p_name, "emoji": new_p_emoji or "📦"}
                                cat_list = db_data["categories"][cat_to_edit]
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
                                if col2.button("🗑️", key=f"del_{cat_to_edit}_{p_idx}_{p['name']}", type="secondary"):
                                    db_data["categories"][cat_to_edit].pop(p_idx)
                                    save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                                    st.rerun()
                            else:
                                col2.markdown("🔒 **קבוע**")

            with tab_restore:
                st.markdown("שחזור כל קטגוריות ומוצרי ברירת המחדל של משרדי CaPow:")
                if st.button("🔄 שחזר קטלוג ברירת מחדל מלא של CaPow", type="secondary"):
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
        if st.button("🔌 בדיקת שמירה ורענון מהענן", type="secondary", use_container_width=True):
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
        st.text_area("📋 לוגים אחרונים של המערכת:", logs_txt, height=140, disabled=True)
