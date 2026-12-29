from __future__ import annotations

import copy
import hmac
import html
import io
import os
import time
import urllib.parse
from typing import Any

import streamlit as st

import i18n as _i18n_mod
from i18n import (
    FAMILY_RU_META,
    SVG_FLAG_IL,
    SVG_FLAG_RU,
    normalize_search_query_bilingual,
    tr,
    translate_aisle_ru,
    translate_brand_ru,
    translate_category_title_ru,
    translate_product_name_ru,
    translate_promo_ru,
    translate_units_ru,
)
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
    build_search_index,
    classify_aisle,
    compute_smart_insights,
    count_all_families,
    extract_clean_brand,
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

_ALLOWED_IMG_HOSTS = (
    "res.cloudinary.com",
    "media.shufersal.co.il",
    "images.openfoodfacts.org",
    "static.openfoodfacts.org",
)


def is_safe_img_url(url: str) -> bool:
    if not url or not url.startswith("https://"):
        return False
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        return any(host == h or host.endswith(f".{h}") for h in _ALLOWED_IMG_HOSTS)
    except Exception:
        return False


def safe_excel_cell(val: Any) -> Any:
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{val}"
    return val


def redact_sensitive_text(text: str, secret_vals: list[str]) -> str:
    if not text:
        return ""
    cleaned = text
    for sec in secret_vals:
        if sec and len(sec) >= 4 and sec in cleaned:
            cleaned = cleaned.replace(sec, "***REDACTED***")
    return cleaned


def translate_logs_safe(logs_txt: str) -> str:
    if not logs_txt:
        return ""
    fn = getattr(_i18n_mod, "translate_logs_ru", None)
    if callable(fn):
        return fn(logs_txt)
    return translate_product_name_ru(logs_txt)


def compact_html(raw_html: str) -> str:
    """Collapse multi-line HTML into a single clean column-0 line so CommonMark never creates <pre><code>."""
    return " ".join(line.strip() for line in raw_html.splitlines() if line.strip())


# --- הגדרות עמוד ---
st.set_page_config(
    page_title="CaPow Smart Fridge 3.6 ⚡",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# --- אתחול שפה (עברית 🇮🇱 / רוסית 🇷🇺) ו-Session State ---
if "lang" not in st.session_state:
    qp_lang = ""
    try:
        qp_lang = str(st.query_params.get("lang", "")).strip().lower()
    except Exception:
        pass
    st.session_state["lang"] = "ru" if qp_lang == "ru" else "he"

for key_name, default_val in [
    ("requester_name", ""),
    ("user_note", ""),
    ("add_qty", 1),
    ("add_urgent", False),
    ("_pending_reset_inputs", False),
    ("pending_toast", None),
    ("shufersal_auto_checked_date", ""),
    ("dialog_added_count", 0),
    ("inline_selected_family", None),
    ("buyer_area_open", False),
    ("failed_pw_attempts", 0),
    ("pw_lockout_until", 0.0),
    ("last_manual_sync_ts", 0.0),
]:
    if key_name not in st.session_state:
        st.session_state[key_name] = default_val

if st.session_state.get("_pending_reset_inputs"):
    st.session_state["user_note"] = ""
    st.session_state["add_qty"] = 1
    st.session_state["add_urgent"] = False
    st.session_state["_pending_reset_inputs"] = False


def set_language(new_lang: str) -> None:
    st.session_state["lang"] = new_lang
    try:
        st.query_params["lang"] = new_lang
    except Exception:
        pass


def toggle_buyer_area() -> None:
    st.session_state["buyer_area_open"] = not bool(st.session_state.get("buyer_area_open", False))


LANG: str = st.session_state.get("lang", "he")
IS_RU: bool = LANG == "ru"
DIR_VAL: str = "ltr" if IS_RU else "rtl"
ALIGN_VAL: str = "left" if IS_RU else "right"
CLOSE_BTN_CSS: str = "right: 16px !important; left: auto !important;" if IS_RU else "left: 16px !important; right: auto !important;"
PROMO_POS_CSS: str = "left: 7px;" if IS_RU else "right: 7px;"
INCART_POS_CSS: str = "right: 7px;" if IS_RU else "left: 7px;"

APP_UI_EXTRA: dict[str, dict[str, str]] = {
    "he": {
        "top_cart_title": "🛒 מה כבר בסל הקניות של המשרד",
        "top_cart_count": "{items} מוצרים ({units} יח')",
        "top_cart_urgent": "🚨 {n} דחוף",
        "top_cart_est": "סה\"כ משוער: {price}",
        "top_cart_empty": "הסל ריק כרגע — בחרו מוצרים מהמדפים למטה והם יופיעו כאן מיד! ⚡",
        "open_buyer_btn": "🛍️ פתח אזור קניין בסופר (צ'ק-ליסט איסוף, אקסל ו-WhatsApp)",
        "close_buyer_btn": "✖️ סגור אזור קניין בסופר",
        "buyer_panel_hdr": "### 🛍️ אזור קניין בסופר — איסוף לפי מחלקות וייצוא רשימה",
        "buyer_clear_all": "🗑️ רוקן את כל הסל (סיום קנייה מלאה)",
        "toast_all_cleared": "הסל נוקה במלואו! ({n} מוצרים הועברו להיסטוריה) ⚡",
        "del_item_help": "הסר מוצר מהסל",
        "buyer_none_checked": "⚠️ לא סומן אף מוצר ב-✓! סמנו את המוצרים שנאספו או לחצו על 'רוקן את כל הסל'.",
        "pw_not_configured": "🔒 לא הוגדרה סיסמה ב-Streamlit Secrets (הגדירו ADMIN_PASSWORD או BUYER_PASSWORD בהגדרות האפליקציה).",
        "pw_locked": "🔒 יותר מדי ניסיונות שגויים — אנא המתינו {sec} שניות ונסו שוב.",
        "sync_cooldown": "⏳ סנכרון בוצע ממש עכשיו — ניתן לסנכרן שוב בעוד {sec} שניות.",
        "diag_admin_lbl": "סיסמת מנהל לבדיקות ענן וצפייה בלוגים:",
    },
    "ru": {
        "top_cart_title": "🛒 Что уже в корзине офиса",
        "top_cart_count": "{items} поз. ({units} шт.)",
        "top_cart_urgent": "🚨 {n} срочно",
        "top_cart_est": "Сумма: {price}",
        "top_cart_empty": "Корзина пока пуста — выберите товары на полках ниже, и они сразу появятся здесь! ⚡",
        "open_buyer_btn": "🛍️ Открыть зону закупщика (чек-лист по отделам, Excel и WhatsApp)",
        "close_buyer_btn": "✖️ Закрыть зону закупщика",
        "buyer_panel_hdr": "### 🛍️ Зона закупщика в супермаркете — сборка по отделам и экспорт",
        "buyer_clear_all": "🗑️ Очистить всю корзину (покупка завершена)",
        "toast_all_cleared": "Корзина полностью очищена! (Товаров куплено: {n}) ⚡",
        "del_item_help": "Удалить товар из корзины",
        "buyer_none_checked": "⚠️ Ни один товар не отмечен галочкой ✓! Отметьте собранные товары или нажмите «Очистить всю корзину».",
        "pw_not_configured": "🔒 Пароль не настроен в Streamlit Secrets (добавьте ADMIN_PASSWORD или BUYER_PASSWORD в настройках).",
        "pw_locked": "🔒 Слишком много неверных попыток — подождите {sec} сек.",
        "sync_cooldown": "⏳ Синхронизация только что выполнена — повторить можно через {sec} сек.",
        "diag_admin_lbl": "Пароль администратора для проверки облака и просмотра логов:",
    },
}


def app_tr(key: str, **kwargs: Any) -> str:
    tbl = APP_UI_EXTRA.get(LANG, APP_UI_EXTRA["he"])
    tmpl = tbl.get(key, APP_UI_EXTRA["he"].get(key, key))
    return tmpl.format(**kwargs) if kwargs else tmpl


def check_password_secure(entered: str, expected: str, empty_msg_key: str, wrong_msg_key: str) -> tuple[bool, str]:
    """Constant-time password check with session brute-force cooldown and zero hardcoded fallback secrets."""
    if not expected:
        return False, app_tr("pw_not_configured")
    now_ts = time.monotonic()
    lock_until = float(st.session_state.get("pw_lockout_until", 0.0) or 0.0)
    if now_ts < lock_until:
        rem = max(1, int(lock_until - now_ts))
        return False, app_tr("pw_locked", sec=rem)
    if not entered:
        return False, tr(LANG, empty_msg_key) if empty_msg_key else ""
    is_match = hmac.compare_digest(entered.encode("utf-8"), expected.encode("utf-8"))
    if is_match:
        st.session_state["failed_pw_attempts"] = 0
        st.session_state["pw_lockout_until"] = 0.0
        return True, ""
    fails = int(st.session_state.get("failed_pw_attempts", 0) or 0) + 1
    st.session_state["failed_pw_attempts"] = fails
    if fails >= 5:
        st.session_state["pw_lockout_until"] = now_ts + 30.0
        st.session_state["failed_pw_attempts"] = 0
        return False, app_tr("pw_locked", sec=30)
    return False, tr(LANG, wrong_msg_key)


def disp_name(text_he: str) -> str:
    return translate_product_name_ru(text_he) if IS_RU else text_he


def disp_brand(brand_he: str) -> str:
    return translate_brand_ru(brand_he) if IS_RU else brand_he


def disp_units(qty_he: str) -> str:
    return translate_units_ru(qty_he) if IS_RU else qty_he


def disp_promo(promo_he: str) -> str:
    return translate_promo_ru(promo_he) if IS_RU else promo_he


def disp_family_meta(fam: dict[str, Any]) -> tuple[str, str, list[tuple[str, str, list[str]]]]:
    if not IS_RU:
        return fam["title"], fam["subtitle"], fam.get("subtypes", [])
    ru_m = FAMILY_RU_META.get(fam["id"], {})
    t_ru = ru_m.get("title", translate_product_name_ru(fam["title"]))
    s_ru = ru_m.get("subtitle", translate_product_name_ru(fam["subtitle"]))
    sub_map = ru_m.get("subtypes", {})
    localized_subs = [
        (sid, sub_map.get(sid, lbl), kws)
        for sid, lbl, kws in fam.get("subtypes", [])
    ]
    return t_ru, s_ru, localized_subs


# CSS data-URI mini-flags for the top switcher buttons (works 100% on Windows, Mac, iOS & Android!)
IL_BG_URI = "data:image/svg+xml;utf8," + urllib.parse.quote(SVG_FLAG_IL)
RU_BG_URI = "data:image/svg+xml;utf8," + urllib.parse.quote(SVG_FLAG_RU)

# --- עיצוב דינמי (עברית RTL מלא / רוסית LTR מלא + דגלונים אמיתיים למעלה!) ---
st.markdown(
    f"""<style>
@import url('https://fonts.googleapis.com/css2?family=Heebo:wght@400;500;600;700;800;900&family=Inter:wght@400;500;600;700;800;900&display=swap');
header,
header *,
header[data-testid="stHeader"],
header[data-testid="stHeader"] *,
.stAppHeader,
.stAppHeader *,
[data-testid="stHeader"],
[data-testid="stHeader"] *,
[data-testid="stToolbar"],
[data-testid="stToolbar"] * {{
    pointer-events: none !important;
}}
header,
header[data-testid="stHeader"],
.stAppHeader,
[data-testid="stHeader"] {{
    background: transparent !important;
    height: 0px !important;
    min-height: 0px !important;
    max-height: 0px !important;
    z-index: 1 !important;
}}
[data-testid="stToolbar"] button,
[data-testid="stToolbar"] button *,
[data-testid="stToolbar"] a,
[data-testid="stToolbar"] a *,
[data-testid="stMainMenu"],
[data-testid="stMainMenu"] * {{
    pointer-events: auto !important;
}}
footer {{ visibility: hidden !important; }}

html, body, .stApp,
[data-testid="stAppViewContainer"],
[data-testid="stMain"],
[data-baseweb="modal"],
[data-testid="stDialog"],
div[role="dialog"],
[data-baseweb="popover"],
[data-testid="stToastContainer"] {{
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL};
    font-family: 'Heebo', 'Inter', sans-serif;
}}

.stApp {{
    background: linear-gradient(180deg, #f4f8ff 0%, #f8fafc 45%, #ffffff 100%);
}}
.stApp .block-container {{
    max-width: 1200px !important;
    padding-top: 4.3rem !important;
    padding-bottom: 3.5rem !important;
    direction: {DIR_VAL} !important;
}}

.stApp p, .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5,
.stApp label, .stApp input, .stApp textarea, .stApp button, .stMarkdown,
div[role="dialog"] p, div[role="dialog"] h1, div[role="dialog"] h2, div[role="dialog"] h3,
div[role="dialog"] label, div[role="dialog"] input, div[role="dialog"] button, div[role="dialog"] span {{
    font-family: 'Heebo', 'Inter', sans-serif !important;
}}
[data-testid="stIconMaterial"], .material-symbols-rounded, span[translate="no"] {{
    font-family: 'Material Symbols Rounded' !important;
    direction: ltr !important;
    text-align: center !important;
}}

/* Mini SVG language switcher flags — elevated z-index & full-surface clickability */
.st-key-lang_btn_he,
.st-key-lang_btn_ru {{
    position: relative !important;
    z-index: 99999 !important;
    pointer-events: auto !important;
}}
.st-key-lang_btn_he button,
.st-key-lang_btn_ru button {{
    min-height: 40px !important;
    height: 40px !important;
    padding: 4px 16px !important;
    border-radius: 999px !important;
    font-size: 0.88rem !important;
    font-weight: 800 !important;
    display: inline-flex !important;
    align-items: center !important;
    justify-content: center !important;
    gap: 8px !important;
    cursor: pointer !important;
    pointer-events: auto !important;
    position: relative !important;
    z-index: 99999 !important;
}}
.st-key-lang_btn_he button *,
.st-key-lang_btn_ru button * {{
    pointer-events: none !important;
    cursor: pointer !important;
}}
.st-key-lang_btn_he button[kind="secondary"],
.st-key-lang_btn_ru button[kind="secondary"] {{
    background: linear-gradient(135deg, #ffffff 0%, #dbeafe 100%) !important;
    color: #1d4ed8 !important;
    border: 2px solid #3b82f6 !important;
    box-shadow: 0 3px 10px rgba(37, 99, 235, 0.16) !important;
}}
.st-key-lang_btn_he button[kind="secondary"]:hover,
.st-key-lang_btn_ru button[kind="secondary"]:hover {{
    background: linear-gradient(135deg, #eff6ff 0%, #bfdbfe 100%) !important;
    color: #1e40af !important;
    border-color: #1d4ed8 !important;
    transform: translateY(-2px) !important;
    box-shadow: 0 6px 16px rgba(37, 99, 235, 0.28) !important;
}}
.st-key-lang_btn_he button::before {{
    content: "";
    display: inline-block;
    width: 21px;
    height: 15px;
    background-image: url("{IL_BG_URI}");
    background-size: cover;
    background-repeat: no-repeat;
    border-radius: 2px;
    box-shadow: 0 1px 2px rgba(0,0,0,0.22);
    flex-shrink: 0;
}}
.st-key-lang_btn_ru button::before {{
    content: "";
    display: inline-block;
    width: 21px;
    height: 15px;
    background-image: url("{RU_BG_URI}");
    background-size: cover;
    background-repeat: no-repeat;
    border-radius: 2px;
    box-shadow: 0 1px 2px rgba(0,0,0,0.22);
    flex-shrink: 0;
}}

div[role="dialog"] {{
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL} !important;
}}
div[role="dialog"] button[aria-label="Close"] {{
    {CLOSE_BTN_CSS}
}}
div[role="dialog"] [data-testid="stModalHeader"],
div[role="dialog"] > div > div:first-child {{
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL} !important;
}}

[data-testid="stHorizontalBlock"],
[data-testid="stVerticalBlock"] {{
    direction: {DIR_VAL} !important;
}}
[data-baseweb="tab-list"] {{
    direction: {DIR_VAL} !important;
    justify-content: flex-start !important;
    gap: 8px;
}}
[data-testid="stButtonGroup"],
[data-testid="stButtonGroup"] > div,
[data-testid="stPills"],
[role="radiogroup"] {{
    direction: {DIR_VAL} !important;
    justify-content: flex-start !important;
    text-align: {ALIGN_VAL} !important;
}}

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
[data-testid="stExpander"] summary {{
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL} !important;
    justify-content: flex-start !important;
}}

input, textarea,
div[data-baseweb="input"],
div[data-baseweb="base-input"],
div[data-baseweb="select"],
div[data-baseweb="select"] > div,
[role="listbox"], [role="option"] {{
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL} !important;
}}
input::placeholder, textarea::placeholder {{
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL} !important;
}}
div[data-baseweb="base-input"] > div, div[data-baseweb="select"] > div {{
    border-radius: 12px !important;
    border: 1.5px solid #dbe3f0 !important;
    background-color: #ffffff !important;
    transition: all 0.2s ease !important;
}}
div[data-baseweb="base-input"] > div:focus-within, div[data-baseweb="select"] > div:focus-within {{
    border-color: #2563eb !important;
    box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.14) !important;
}}

.stButton > button[kind="primary"], .stFormSubmitButton > button {{
    background: linear-gradient(135deg, #0052D4 0%, #2563eb 55%, #38bdf8 100%) !important;
    color: #ffffff !important;
    border: none !important;
    border-radius: 12px !important;
    padding: 0.48rem 0.9rem !important;
    font-weight: 800 !important;
    box-shadow: 0 4px 14px rgba(37, 99, 235, 0.22) !important;
    transition: all 0.18s ease !important;
    direction: {DIR_VAL} !important;
}}
.stButton > button[kind="primary"]:hover, .stFormSubmitButton > button:hover {{
    transform: translateY(-1px) !important;
    box-shadow: 0 7px 18px rgba(37, 99, 235, 0.32) !important;
    color: #ffffff !important;
}}
.stButton > button[kind="secondary"] {{
    background: #f8fafc !important;
    color: #1e3a8a !important;
    border: 1.5px solid #dbeafe !important;
    border-radius: 11px !important;
    padding: 0.38rem 0.75rem !important;
    font-size: 0.86rem !important;
    font-weight: 700 !important;
    transition: all 0.16s ease !important;
    direction: {DIR_VAL} !important;
}}
.stButton > button[kind="secondary"]:hover {{
    background: #eff6ff !important;
    border-color: #60a5fa !important;
    color: #1d4ed8 !important;
}}

.capow-hero {{
    background: linear-gradient(135deg, #0b192c 0%, #0f2c59 52%, #0052D4 100%);
    border-radius: 22px;
    padding: 22px 28px;
    color: #ffffff;
    box-shadow: 0 14px 34px rgba(15, 44, 89, 0.18);
    position: relative;
    overflow: hidden;
    margin-bottom: 16px;
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL} !important;
}}
.hero-badge {{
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
}}
.hero-title {{ font-size: 2.02rem; font-weight: 900; margin: 0; line-height: 1.2; color: #ffffff; text-align: {ALIGN_VAL} !important; }}
.hero-accent {{
    background: linear-gradient(90deg, #60a5fa 0%, #38bdf8 50%, #a5f3fc 100%);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
}}
.hero-sub {{ color: #cbd5e1; font-size: 0.95rem; margin-top: 6px; margin-bottom: 0; text-align: {ALIGN_VAL} !important; }}

.kpi-glass {{
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 16px;
    padding: 14px 16px;
    box-shadow: 0 4px 14px rgba(15, 23, 42, 0.04);
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL} !important;
    height: 100%;
}}
.kpi-top {{ font-size: 0.8rem; font-weight: 700; color: #64748b; margin-bottom: 4px; text-align: {ALIGN_VAL} !important; }}
.kpi-num {{ font-size: 1.4rem; font-weight: 900; color: #0f172a; line-height: 1.2; text-align: {ALIGN_VAL} !important; }}
.kpi-foot {{ font-size: 0.74rem; color: #2563eb; font-weight: 600; margin-top: 3px; text-align: {ALIGN_VAL} !important; }}

.cat-shelf-card, .cat-shelf-card * {{ text-align: center !important; direction: {DIR_VAL} !important; }}
.cat-shelf-card {{ padding: 2px 4px 4px 4px; }}
.cat-img-wrap {{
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
}}
.cat-img-wrap img {{
    max-height: 98px;
    max-width: 90%;
    object-fit: contain;
    filter: drop-shadow(0 6px 10px rgba(15, 23, 42, 0.10));
    transition: transform 0.25s ease;
}}
div[data-testid="stVerticalBlockBorderWrapper"]:hover .cat-img-wrap img {{ transform: scale(1.07); }}
.cat-title {{ font-size: 1.02rem; font-weight: 800; color: #0f172a; margin-bottom: 2px; }}
.cat-sub {{ font-size: 0.75rem; color: #64748b; min-height: 34px; line-height: 1.3; margin-bottom: 6px; }}
.cat-count-pill {{
    display: inline-block;
    background: #eff6ff;
    color: #1d4ed8;
    border: 1px solid #bfdbfe;
    border-radius: 999px;
    padding: 2px 9px;
    font-size: 0.72rem;
    font-weight: 700;
    margin-bottom: 6px;
}}

.prod-stage {{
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
}}
.prod-stage img {{
    filter: drop-shadow(0 5px 10px rgba(15, 23, 42, 0.09));
    transition: transform 0.22s ease;
}}
div[data-testid="stVerticalBlockBorderWrapper"]:hover .prod-stage img {{ transform: scale(1.06); }}
.badge-promo-top {{
    position: absolute;
    top: 7px;
    {PROMO_POS_CSS}
    background: linear-gradient(135deg, #f59e0b, #ea580c);
    color: #ffffff;
    font-size: 0.7rem;
    font-weight: 800;
    padding: 2px 8px;
    border-radius: 999px;
    box-shadow: 0 2px 6px rgba(234, 88, 12, 0.28);
    z-index: 2;
}}
.badge-incart-top {{
    position: absolute;
    top: 7px;
    {INCART_POS_CSS}
    background: #16a34a;
    color: #ffffff;
    font-size: 0.7rem;
    font-weight: 800;
    padding: 2px 8px;
    border-radius: 999px;
    box-shadow: 0 2px 6px rgba(22, 163, 74, 0.25);
    z-index: 2;
}}
.prod-brand-row {{
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL} !important;
    margin-bottom: 4px;
}}
.prod-brand-pill {{
    display: inline-block;
    background: #f1f5f9;
    color: #334155;
    font-size: 0.72rem;
    font-weight: 700;
    padding: 1px 8px;
    border-radius: 6px;
}}
.prod-title {{
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL} !important;
    font-size: 0.94rem;
    font-weight: 800;
    color: #0f172a;
    line-height: 1.28;
    min-height: 38px;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    margin-bottom: 4px;
}}
.prod-meta-row {{
    display: flex;
    flex-direction: row;
    direction: {DIR_VAL} !important;
    align-items: baseline;
    justify-content: space-between;
    margin-top: 4px;
    margin-bottom: 6px;
}}
.prod-price {{ font-size: 1.12rem; font-weight: 900; color: #0052D4; }}
.prod-weight {{ font-size: 0.75rem; color: #64748b; font-weight: 500; }}
.prod-promo-desc {{
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL} !important;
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
}}
.cart-row-flex {{ display: flex; align-items: center; gap: 12px; direction: {DIR_VAL} !important; text-align: {ALIGN_VAL} !important; }}
.cart-thumb {{
    width: 54px;
    height: 54px;
    min-width: 54px;
    border-radius: 12px;
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 4px;
    overflow: hidden;
}}
.top-cart-header {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    background: linear-gradient(135deg, #eff6ff 0%, #dbeafe 100%);
    border: 1.5px solid #93c5fd;
    border-radius: 16px;
    padding: 12px 18px;
    margin-bottom: 10px;
    direction: {DIR_VAL} !important;
    text-align: {ALIGN_VAL} !important;
}}
.top-cart-title {{
    font-size: 1.18rem;
    font-weight: 900;
    color: #0f172a;
    display: inline-flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
}}
.top-cart-pill {{
    background: #1d4ed8;
    color: #ffffff;
    font-size: 0.8rem;
    font-weight: 800;
    padding: 3px 11px;
    border-radius: 999px;
}}
.top-cart-urgent-pill {{
    background: #dc2626;
    color: #ffffff;
    font-size: 0.78rem;
    font-weight: 800;
    padding: 3px 10px;
    border-radius: 999px;
}}
.top-cart-total {{
    background: #ffffff;
    color: #0f2c59;
    border: 1.5px solid #60a5fa;
    font-size: 0.92rem;
    font-weight: 900;
    padding: 5px 14px;
    border-radius: 999px;
    box-shadow: 0 2px 8px rgba(37, 99, 235, 0.10);
}}
.top-cart-empty {{
    background: #f8fafc;
    border: 1.5px dashed #cbd5e1;
    border-radius: 14px;
    padding: 12px 16px;
    color: #475569;
    font-size: 0.9rem;
    font-weight: 600;
    text-align: center !important;
    direction: {DIR_VAL} !important;
    margin-bottom: 12px;
}}
[class*="st-key-top_dec_"] button[kind="secondary"],
[class*="st-key-top_inc_"] button[kind="secondary"],
[class*="st-key-top_del_"] button[kind="secondary"],
[class*="st-key-dec_c_"] button[kind="secondary"],
[class*="st-key-inc_c_"] button[kind="secondary"],
[class*="st-key-top_dec_"] button,
[class*="st-key-top_inc_"] button,
[class*="st-key-top_del_"] button,
[class*="st-key-dec_c_"] button,
[class*="st-key-inc_c_"] button {{
    min-height: 28px !important;
    height: 28px !important;
    width: 28px !important;
    min-width: 28px !important;
    max-width: 28px !important;
    padding: 0 !important;
    margin: 11px auto 0 auto !important;
    border-radius: 8px !important;
    font-size: 0.94rem !important;
    font-weight: 800 !important;
    line-height: 1 !important;
    display: flex !important;
    align-items: center !important;
    justify-content: center !important;
    background: #f1f5f9 !important;
    color: #1e3a8a !important;
    border: 1px solid #cbd5e1 !important;
    box-shadow: none !important;
}}
[class*="st-key-top_dec_"] button p,
[class*="st-key-top_inc_"] button p,
[class*="st-key-dec_c_"] button p,
[class*="st-key-inc_c_"] button p {{
    font-size: 0.96rem !important;
    font-weight: 800 !important;
    line-height: 1 !important;
    margin: 0 !important;
    padding: 0 !important;
}}
[class*="st-key-top_dec_"] button:hover,
[class*="st-key-top_inc_"] button:hover,
[class*="st-key-dec_c_"] button:hover,
[class*="st-key-inc_c_"] button:hover {{
    background: #dbeafe !important;
    border-color: #60a5fa !important;
    color: #1d4ed8 !important;
}}
[class*="st-key-top_del_"] button[kind="secondary"],
[class*="st-key-top_del_"] button {{
    background: #fff5f5 !important;
    color: #dc2626 !important;
    border: 1px solid #fecaca !important;
    font-size: 0.78rem !important;
}}
[class*="st-key-top_del_"] button p {{
    font-size: 0.78rem !important;
    font-weight: 800 !important;
    line-height: 1 !important;
    color: #dc2626 !important;
    margin: 0 !important;
    padding: 0 !important;
}}
[class*="st-key-top_del_"] button:hover {{
    background: #fee2e2 !important;
    border-color: #f87171 !important;
    color: #b91c1c !important;
}}
div[data-testid="stVerticalBlockBorderWrapper"] {{
    border-radius: 16px !important;
    border: 1px solid #e2e8f0 !important;
    background: #ffffff !important;
    box-shadow: 0 2px 10px rgba(15, 23, 42, 0.03) !important;
    transition: border-color 0.2s ease, box-shadow 0.2s ease !important;
    direction: {DIR_VAL} !important;
}}
div[data-testid="stVerticalBlockBorderWrapper"]:hover {{
    border-color: #bfdbfe !important;
    box-shadow: 0 8px 22px rgba(37, 99, 235, 0.08) !important;
}}
div[data-testid="stAlert"] {{ direction: {DIR_VAL} !important; text-align: {ALIGN_VAL} !important; border-radius: 14px !important; }}
@media (max-width: 768px) {{
    .stApp .block-container {{
        padding-top: 3.4rem !important;
        padding-left: 0.7rem !important;
        padding-right: 0.7rem !important;
    }}
    .capow-hero {{ padding: 16px 18px; border-radius: 18px; }}
    .hero-title {{ font-size: 1.48rem; }}
    .hero-sub {{ font-size: 0.85rem; }}
    .top-cart-header {{ padding: 10px 12px; }}
    .top-cart-title {{ font-size: 1.02rem; }}
    .top-cart-total {{ width: 100%; text-align: center !important; }}
    [class*="st-key-top_dec_"] button,
    [class*="st-key-top_inc_"] button,
    [class*="st-key-top_del_"] button,
    [class*="st-key-dec_c_"] button,
    [class*="st-key-inc_c_"] button {{
        margin-top: 4px !important;
    }}
}}
</style>""",
    unsafe_allow_html=True,
)

if st.session_state["pending_toast"]:
    msg, icn = st.session_state["pending_toast"]
    st.toast(msg, icon=icn)
    st.session_state["pending_toast"] = None

# --- קריאת סודות בצורה מאובטחת (ללא סיסמאות קשיחות בקוד פומבי!) ---
JSONBIN_API_KEY = get_secret_safe(st, "JSONBIN_API_KEY", "")
JSONBIN_BIN_ID = get_secret_safe(st, "JSONBIN_BIN_ID", "")
ADMIN_PASSWORD = get_secret_safe(st, "ADMIN_PASSWORD", "")
BUYER_PASSWORD = get_secret_safe(st, "BUYER_PASSWORD", "") or ADMIN_PASSWORD
_SENSITIVE_SECRETS = [s for s in (JSONBIN_API_KEY, JSONBIN_BIN_ID, ADMIN_PASSWORD, BUYER_PASSWORD) if s]

INDEX_SCHEMA_VERSION = "v3.6_qa_hardened"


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


# --- פונקציית הוספה חכמה לעגלה (שומרת בבסיס בעברית לעקביות משותפת ומציגה הודעות בשפת המשתמש!) ---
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
    cur_lang = st.session_state.get("lang", "he")
    note = (explicit_note if explicit_note is not None else st.session_state.get("user_note", "")).strip()
    qty = int(explicit_qty if explicit_qty is not None else st.session_state.get("add_qty", 1) or 1)
    urgent = bool(explicit_urgent if explicit_urgent is not None else st.session_state.get("add_urgent", False))
    requester = str(st.session_state.get("requester_name", "") or "").strip()

    if name == "אחר" and not note:
        st.toast(tr(cur_lang, "toast_need_note"), icon="⚠️")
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

    localized_base = translate_product_name_ru(base_name) if cur_lang == "ru" else base_name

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
        toast_text = tr(cur_lang, "toast_updated", name=localized_base, qty=matched_existing["qty"])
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
        toast_text = tr(cur_lang, "toast_added", name=localized_base)

    req_stats = fresh_db.setdefault("request_stats", {})
    req_stats[base_name] = int(req_stats.get(base_name, 0)) + 1

    fresh_db["shopping_list"] = cur_list
    ok, _ = save_all_data(fresh_db, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
    if ok:
        st.session_state["_pending_reset_inputs"] = True
        st.session_state["pending_toast"] = (toast_text, "✅")
        if from_dialog:
            st.session_state["dialog_added_count"] = int(st.session_state.get("dialog_added_count", 0)) + max(1, qty)
        return True

    st.toast("⚠️ Error", icon="❌")
    return False


def adjust_cart_item_qty(item_idx: int, delta: int) -> None:
    cur_lang = st.session_state.get("lang", "he")
    fresh_db = load_all_data(api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
    cur_list: list[dict[str, Any]] = fresh_db.get("shopping_list", [])
    if 0 <= item_idx < len(cur_list):
        b_raw = cur_list[item_idx].get("base_name", "")
        b_loc = translate_product_name_ru(b_raw) if cur_lang == "ru" else b_raw
        new_q = int(cur_list[item_idx].get("qty", 1)) + delta
        if new_q <= 0:
            cur_list.pop(item_idx)
            msg = tr(cur_lang, "toast_removed", name=b_loc)
        else:
            cur_list[item_idx]["qty"] = new_q
            msg = tr(cur_lang, "toast_qty", name=b_loc, qty=new_q)
        fresh_db["shopping_list"] = cur_list
        save_all_data(fresh_db, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
        st.session_state["pending_toast"] = (msg, "🛒")


def remove_cart_item(item_idx: int) -> None:
    cur_lang = st.session_state.get("lang", "he")
    fresh_db = load_all_data(api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
    cur_list: list[dict[str, Any]] = fresh_db.get("shopping_list", [])
    if 0 <= item_idx < len(cur_list):
        b_raw = cur_list[item_idx].get("base_name", "")
        b_loc = translate_product_name_ru(b_raw) if cur_lang == "ru" else b_raw
        cur_list.pop(item_idx)
        fresh_db["shopping_list"] = cur_list
        save_all_data(fresh_db, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
        st.session_state["pending_toast"] = (tr(cur_lang, "toast_removed", name=b_loc), "🗑️")


def safe_format_whatsapp_summary(
    enriched_rows: list[dict[str, Any]],
    total_estimated: float,
    store_name: str,
    lang_code: str = "he",
) -> str:
    is_ru_mode = lang_code == "ru"
    ts_now = now_ist_str("%d/%m/%Y %H:%M")
    if is_ru_mode:
        lines = [
            "⚡ *Список покупок — Умный холодильник CaPow*",
            f"📍 Филиал: {tr('ru', 'store_name_disp')}",
            f"🗓️ Создано: {ts_now}",
            "",
        ]
    else:
        lines = [
            "⚡ *רשימת קניות — המקרר החכם של CaPow*",
            f"📍 סניף יעד: {store_name}",
            f"🗓️ הופק ב: {ts_now}",
            "",
        ]

    by_aisle: dict[str, list[dict[str, Any]]] = {}
    for row in enriched_rows:
        by_aisle.setdefault(row["aisle"], []).append(row)

    for aisle, a_items in by_aisle.items():
        aisle_disp = translate_aisle_ru(aisle) if is_ru_mode else aisle
        lines.append(f"*{aisle_disp}:*")
        for r in a_items:
            urgent_prefix = "🚨 " if r.get("urgent") else "• "
            qty_txt = f" ×{r['qty']}" if r.get("qty", 1) > 1 else ""
            price_txt = f" (~₪{r['line_total']:.2f})" if r.get("unit_price") else ""
            reqs = r.get("requesters") or []
            if is_ru_mode:
                item_disp = translate_product_name_ru(r.get("item", ""))
                ru_reqs = [translate_product_name_ru(str(x)) for x in reqs]
                req_txt = f" [просили: {', '.join(ru_reqs)}]" if ru_reqs else ""
                stock_warn = " ⚠️ [нет в каталоге филиала]" if r.get("in_stock") is False else ""
            else:
                item_disp = r.get("item", "")
                req_txt = f" [ביקשו: {', '.join(reqs)}]" if reqs else ""
                stock_warn = " ⚠️ [לא נמצא בקטלוג הסניף]" if r.get("in_stock") is False else ""
            lines.append(f"{urgent_prefix}{item_disp}{qty_txt}{price_txt}{req_txt}{stock_warn}")
        lines.append("")

    if total_estimated > 0:
        if is_ru_mode:
            lines.append(f"💰 *Ориентировочная сумма в филиале: ₪{total_estimated:.2f}*")
        else:
            lines.append(f"💰 *סה\"כ אומדן משוער בסניף: ₪{total_estimated:.2f}*")
    return "\n".join(lines)


def safe_build_cart_excel_bytes(
    enriched_rows: list[dict[str, Any]],
    store_name: str,
    lang_code: str = "he",
) -> bytes:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    _ = store_name
    is_ru_mode = lang_code == "ru"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Список покупок CaPow" if is_ru_mode else "רשימת קניות CaPow"
    ws.sheet_view.rightToLeft = not is_ru_mode

    headers = (
        [
            "Отдел супермаркета",
            "Товар для офиса",
            "Кол-во",
            "Срочность",
            "Кто просил",
            "Наличие в Shufersal 90",
            "Товар в филиале",
            "Штрихкод",
            "Цена за ед. (₪)",
            "Сумма (₪)",
            "Акция в филиале",
        ]
        if is_ru_mode
        else [
            "מחלקה בסופר",
            "מוצר מבוקש במשרד",
            "כמות",
            "דחוף",
            "מבקשים בצוות",
            "קיים בשופרסל האנרגיה 77",
            "מוצר תואם בסניף",
            "ברקוד",
            "מחיר יחידה (₪)",
            "סה\"כ משוער (₪)",
            "מבצע פעיל בסניף",
        ]
    )
    ws.append(headers)

    header_fill = PatternFill(start_color="0052D4", end_color="0052D4", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", name="Arial", size=11)
    align_dir = "left" if is_ru_mode else "right"
    for col_i in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col_i)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal=align_dir, vertical="center")

    for row in enriched_rows:
        if is_ru_mode:
            stock_str = (
                "Да"
                if row.get("in_stock") is True
                else ("Нет в филиале" if row.get("in_stock") is False else "Не синхр.")
            )
            ru_reqs = [translate_product_name_ru(str(x)) for x in (row.get("requesters") or [])]
            ws.append(
                [
                    safe_excel_cell(translate_aisle_ru(row.get("aisle", ""))),
                    safe_excel_cell(translate_product_name_ru(row.get("item", ""))),
                    int(row.get("qty", 1)),
                    "Срочно 🚨" if row.get("urgent") else "Обычно",
                    safe_excel_cell(", ".join(ru_reqs)),
                    stock_str,
                    safe_excel_cell(translate_product_name_ru(row.get("matched_name", ""))),
                    safe_excel_cell(row.get("matched_code", "")),
                    row.get("unit_price") or "",
                    round(row["line_total"], 2) if row.get("line_total") else "",
                    safe_excel_cell(translate_promo_ru(row.get("promo_text", ""))),
                ]
            )
        else:
            stock_str = (
                "כן"
                if row.get("in_stock") is True
                else ("לא נמצא בסניף" if row.get("in_stock") is False else "לא סונכרן")
            )
            ws.append(
                [
                    safe_excel_cell(row.get("aisle", "")),
                    safe_excel_cell(row.get("item", "")),
                    int(row.get("qty", 1)),
                    "דחוף 🚨" if row.get("urgent") else "רגיל",
                    safe_excel_cell(", ".join(row.get("requesters") or [])),
                    stock_str,
                    safe_excel_cell(row.get("matched_name", "")),
                    safe_excel_cell(row.get("matched_code", "")),
                    row.get("unit_price") or "",
                    round(row["line_total"], 2) if row.get("line_total") else "",
                    safe_excel_cell(row.get("promo_text", "")),
                ]
            )

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --- רכיב בחירת פילטרים עם תמיכה אוטומטית ב-st.pills ---
def render_pill_selector(label: str, options: list[str], key: str, default_val: str | None = None) -> str:
    if not options:
        return ""
    default_pick = default_val if default_val in options else options[0]
    if hasattr(st, "pills"):
        picked = st.pills(label, options=options, default=default_pick, key=key)
        return picked if picked in options else default_pick
    return st.radio(label, options=options, horizontal=True, key=key)


# --- רינדור גריד כרטיסי מוצר ויזואליים (תומך עברית ורוסית ב-100%) ---
def render_visual_product_grid(
    products: list[dict[str, Any]],
    key_prefix: str,
    context_query: str = "",
    emoji_default: str = "🛒",
    cols_count: int = 3,
    inside_dialog: bool = False,
) -> None:
    if not products:
        st.info(tr(LANG, "no_filter_hits"))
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
        p_name_he = str(prod.get("name") or "").strip()
        brand_he = prod.get("clean_brand") or extract_clean_brand(prod)
        price = float(prod.get("price") or 0.0)
        qty_raw = f"{prod.get('quantity', '')} {prod.get('unit_qty', '')}".strip()
        promos = prod.get("promos") or []

        p_name_disp = disp_name(p_name_he)
        brand_disp = disp_brand(brand_he)
        qty_disp = disp_units(qty_raw)

        img_url = resolved_map.get(code) or prod.get("image_url") or ""
        if not img_url or not img_url.startswith("https://"):
            img_url, _ = get_product_image_fast(
                code=code,
                name=p_name_he,
                manufacturer=brand_he,
                emoji=emoji_default,
            )

        in_cart_qty = live_by_code.get(code, 0) or live_by_norm.get(normalize_hebrew(p_name_he), 0)

        safe_name = html.escape(p_name_disp)
        safe_brand = html.escape(brand_disp)
        safe_qty = html.escape(qty_disp)
        visual_inner = render_product_visual_html(
            img_url=img_url,
            alt_text=p_name_disp,
            emoji=emoji_default,
            brand_or_label=brand_disp,
            max_h=114,
        )

        promo_top_html = f'<span class="badge-promo-top">{tr(LANG, "badge_promo")}</span>' if promos else ""
        incart_top_html = (
            f'<span class="badge-incart-top">{tr(LANG, "badge_incart", n=in_cart_qty)}</span>' if in_cart_qty else ""
        )
        promo_first_disp = disp_promo(promos[0]) if promos else ""
        promo_line_html = (
            f'<div class="prod-promo-desc" title="{html.escape(promo_first_disp)}">🏷️ {html.escape(promo_first_disp)}</div>'
            if promo_first_disp
            else '<div style="height:27px;"></div>'
        )
        price_str = f"₪{price:.2f}" if price > 0 else tr(LANG, "in_stock_lbl")

        with cols[idx % cols_count]:
            with st.container(border=True):
                st.markdown(
                    compact_html(
                        f"""
                        <div dir="{DIR_VAL}" style="direction:{DIR_VAL};text-align:{ALIGN_VAL};">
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
                btn_txt = tr(LANG, "add_more_btn", n=in_cart_qty) if in_cart_qty else tr(LANG, "add_btn")
                if st.button(
                    btn_txt,
                    key=f"{key_prefix}_{idx}_{code}_{p_name_he[:10]}",
                    type="primary" if not in_cart_qty else "secondary",
                    use_container_width=True,
                ):
                    stored_he_name = (
                        f"{p_name_he} ({brand_he})"
                        if brand_he not in p_name_he and brand_he != "מותגים נוספים"
                        else p_name_he
                    )
                    add_product_to_list(
                        name=stored_he_name,
                        emoji=emoji_default,
                        shufersal_code=code,
                        custom_price=price if price > 0 else None,
                        image_url=img_url if is_safe_img_url(img_url) else "",
                        from_dialog=inside_dialog,
                    )
                    if inside_dialog:
                        try:
                            st.rerun(scope="fragment")
                        except Exception:
                            st.rerun()
                    else:
                        st.rerun()


def _increment_shelf_limit(limit_state_key: str) -> None:
    st.session_state[limit_state_key] = int(st.session_state.get(limit_state_key, 18)) + 18


# --- חווית המדף הוויזואלי (תומך עברית RTL ורוסית LTR ב-100%) ---
def render_family_shelf_explorer(
    family_id: str,
    preset_search: str = "",
    inside_dialog: bool = False,
) -> None:
    fam = FAMILY_BY_ID.get(family_id, SMART_FAMILIES[0])
    fam_title_disp, _fam_sub_disp, localized_subtypes = disp_family_meta(fam)
    scope_prefix = f"dlg_{LANG}_{family_id}" if inside_dialog else f"inl_{LANG}_{family_id}"

    search_key = f"{scope_prefix}_q"
    forced_preset = st.session_state.pop("_force_shelf_preset", None)
    if forced_preset and forced_preset[0] == family_id:
        st.session_state[search_key] = forced_preset[1]
        st.session_state.pop(f"{scope_prefix}_brand", None)
        st.session_state.pop(f"{scope_prefix}_sub", None)
        st.session_state[f"{scope_prefix}_limit"] = 18
    elif preset_search and search_key not in st.session_state:
        st.session_state[search_key] = preset_search

    base_scan = browse_family_inventory(family_id=family_id, indexed_catalog=shufersal_index)

    if inside_dialog:
        st.markdown(
            compact_html(
                f"""
                <style>
                div[role="dialog"], [data-testid="stDialog"], [data-baseweb="modal"] {{ direction: {DIR_VAL} !important; text-align: {ALIGN_VAL} !important; }}
                div[role="dialog"] button[aria-label="Close"] {{ {CLOSE_BTN_CSS} }}
                div[role="dialog"] [data-testid="stHorizontalBlock"] {{ direction: {DIR_VAL} !important; }}
                div[role="dialog"] [data-testid="stButtonGroup"], div[role="dialog"] [data-testid="stButtonGroup"] > div {{ direction: {DIR_VAL} !important; justify-content: flex-start !important; }}
                div[role="dialog"] [data-testid="stWidgetLabel"], div[role="dialog"] [data-testid="stWidgetLabel"] p, div[role="dialog"] [data-testid="stCaptionContainer"] p {{ direction: {DIR_VAL} !important; text-align: {ALIGN_VAL} !important; width: 100%; }}
                div[role="dialog"] input {{ direction: {DIR_VAL} !important; text-align: {ALIGN_VAL} !important; }}
                </style>
                """
            ),
            unsafe_allow_html=True,
        )
        top_c1, top_c2 = st.columns([3.2, 1.3])
        with top_c1:
            added_now = int(st.session_state.get("dialog_added_count", 0))
            live_total = len(load_all_data(api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID).get("shopping_list", []))
            status_md = tr(
                LANG,
                "modal_status",
                emoji=fam["emoji"],
                title=fam_title_disp,
                total=base_scan["total_in_family"],
                cart=live_total,
            )
            if added_now:
                status_md += tr(LANG, "modal_added_now", n=added_now)
            st.markdown(status_md)
        with top_c2:
            if st.button(tr(LANG, "modal_finish"), key=f"{scope_prefix}_finish", type="primary", use_container_width=True):
                st.session_state["dialog_added_count"] = 0
                st.rerun()

    brand_label_to_val: dict[str, str] = {
        f"{tr(LANG, 'all_brands')} ({base_scan['total_in_family']})": "all"
    }
    for b_he, b_cnt in base_scan["brands"][:12]:
        brand_label_to_val[f"{disp_brand(b_he)} ({b_cnt})"] = b_he

    picked_brand_lbl = render_pill_selector(
        tr(LANG, "pick_brand"),
        options=list(brand_label_to_val.keys()),
        key=f"{scope_prefix}_brand",
    )
    selected_brand_he = brand_label_to_val.get(picked_brand_lbl, "all")

    selected_subtype = "all"
    if len(localized_subtypes) > 1:
        sub_lbl_map = {lbl: sid for sid, lbl, _kws in localized_subtypes}
        picked_sub_lbl = render_pill_selector(
            tr(LANG, "pick_subtype"),
            options=list(sub_lbl_map.keys()),
            key=f"{scope_prefix}_sub",
        )
        selected_subtype = sub_lbl_map.get(picked_sub_lbl, "all")

    f_c1, f_c2, f_c3 = st.columns([2.4, 1.3, 1.1])
    with f_c1:
        within_q_raw = st.text_input(
            tr(LANG, "within_lbl"),
            placeholder=tr(LANG, "within_ph"),
            max_chars=60,
            key=search_key,
        )
        within_q = normalize_search_query_bilingual(within_q_raw)
    with f_c2:
        sort_label_map = {
            tr(LANG, "sort_rec"): "recommended",
            tr(LANG, "sort_promo"): "promos_first",
            tr(LANG, "sort_asc"): "price_asc",
            tr(LANG, "sort_desc"): "price_desc",
        }
        picked_sort_lbl = st.selectbox(tr(LANG, "sort_lbl"), list(sort_label_map.keys()), key=f"{scope_prefix}_sort")
        sort_mode = sort_label_map[picked_sort_lbl]
    with f_c3:
        st.write("")
        st.write("")
        only_promos = st.checkbox(tr(LANG, "only_promo_short"), key=f"{scope_prefix}_promo")

    filtered_res = browse_family_inventory(
        family_id=family_id,
        indexed_catalog=shufersal_index,
        brand_filter=selected_brand_he,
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

    st.caption(tr(LANG, "showing_x_of_y", shown=min(len(items_matched), show_n), total=len(items_matched)))

    harvest_ctx = f"{fam['harvest_query']} {selected_brand_he if selected_brand_he != 'all' else ''} {within_q}".strip()
    render_visual_product_grid(
        products=items_matched[:show_n],
        key_prefix=f"{scope_prefix}_grid",
        context_query=harvest_ctx,
        emoji_default=fam["emoji"],
        cols_count=3,
        inside_dialog=inside_dialog,
    )

    if len(items_matched) > show_n:
        st.button(
            tr(LANG, "load_more", rem=len(items_matched) - show_n),
            key=f"{scope_prefix}_more",
            type="secondary",
            on_click=_increment_shelf_limit,
            args=(limit_key,),
            use_container_width=True,
        )


_frag_decorator = getattr(st, "fragment", lambda fn: fn)


@_frag_decorator
def _render_modal_fragment_body(family_id: str, preset_search: str = "") -> None:
    render_family_shelf_explorer(family_id=family_id, preset_search=preset_search, inside_dialog=True)


if hasattr(st, "dialog"):

    @st.dialog(tr(LANG, "modal_title"), width="large")
    def open_visual_shelf_modal(family_id: str, preset_search: str = "") -> None:
        _render_modal_fragment_body(family_id=family_id, preset_search=preset_search)

else:

    def open_visual_shelf_modal(family_id: str, preset_search: str = "") -> None:
        st.session_state["inline_selected_family"] = (family_id, preset_search)


# --- העשרת עגלת הקניות הנוכחית ---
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
    if not is_safe_img_url(thumb_url):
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

# --- סרגל דגלונים קטנים למעלה במרכז (🇮🇱 עברית | 🇷🇺 Русский) ---
lang_bar_cols = st.columns([2.7, 1.3, 1.3, 2.7])
with lang_bar_cols[1]:
    if st.button(
        "✓ עברית" if not IS_RU else "עברית",
        key="lang_btn_he",
        type="primary" if not IS_RU else "secondary",
        on_click=set_language,
        args=("he",),
        use_container_width=True,
    ):
        if IS_RU:
            set_language("he")
            st.rerun()
with lang_bar_cols[2]:
    if st.button(
        "✓ Русский" if IS_RU else "Русский",
        key="lang_btn_ru",
        type="primary" if IS_RU else "secondary",
        on_click=set_language,
        args=("ru",),
        use_container_width=True,
    ):
        if not IS_RU:
            set_language("ru")
            st.rerun()

# --- באנר Hero עליון ---
sync_badge_txt = (
    f"{tr(LANG, 'sync_ok')} {shufersal_catalog.get('synced_at_ist', '')[:16]}"
    if shufersal_catalog
    else tr(LANG, "sync_preview")
)
st.markdown(
    compact_html(
        f"""
        <div class="capow-hero" dir="{DIR_VAL}">
            <div class="hero-badge">{html.escape(sync_badge_txt)}</div>
            <h1 class="hero-title">{html.escape(tr(LANG, 'page_title'))} <span class="hero-accent">CaPow 3.6</span> ⚡</h1>
            <p class="hero-sub">{html.escape(tr(LANG, 'hero_sub'))}</p>
        </div>
        """
    ),
    unsafe_allow_html=True,
)

# --- סל הקניות החי בראש העמוד (כדי לראות מיד מה כבר בסל!) ---
urgent_count = sum(1 for x in shopping_list if x.get("urgent"))
price_disp = f"₪{estimated_total_nis:,.2f}" if estimated_total_nis > 0 else "₪0.00"
urgent_hdr_pill = (
    f'<span class="top-cart-urgent-pill">{html.escape(app_tr("top_cart_urgent", n=urgent_count))}</span>'
    if urgent_count
    else ""
)

with st.container(border=True):
    st.markdown(
        compact_html(
            f"""
            <div class="top-cart-header" dir="{DIR_VAL}">
                <div class="top-cart-title">
                    <span>{html.escape(app_tr('top_cart_title'))}</span>
                    <span class="top-cart-pill">{html.escape(app_tr('top_cart_count', items=len(shopping_list), units=total_units_in_cart))}</span>
                    {urgent_hdr_pill}
                </div>
                <div class="top-cart-total">💰 {html.escape(app_tr('top_cart_est', price=price_disp))}</div>
            </div>
            """
        ),
        unsafe_allow_html=True,
    )

    if not enriched_cart:
        st.markdown(
            compact_html(f'<div class="top-cart-empty" dir="{DIR_VAL}">{html.escape(app_tr("top_cart_empty"))}</div>'),
            unsafe_allow_html=True,
        )
    else:
        top_cart_cols = st.columns(2)
        for c_pos, prod in enumerate(enriched_cart):
            orig_i = prod["_orig_idx"]
            item_disp = disp_name(prod["item"])
            thumb_inner = render_product_visual_html(
                img_url=prod.get("thumb_url", ""),
                alt_text=item_disp,
                emoji=prod.get("emoji", "🛒"),
                max_h=48,
            )
            urgent_badge = (
                f'<span style="background:#fee2e2;color:#b91c1c;padding:2px 7px;border-radius:6px;font-size:0.73rem;font-weight:800;margin-inline-end:6px;">{tr(LANG, "urgent_pill")}</span>'
                if prod.get("urgent")
                else ""
            )
            reqs_raw = prod.get("requesters") or []
            reqs_disp = [disp_name(str(x)) for x in reqs_raw]
            req_html = (
                f' • <span style="color:#1d4ed8;font-weight:700;">{html.escape(tr(LANG, "req_by", names=", ".join(reqs_disp)))}</span>'
                if reqs_disp
                else (f' • {tr(LANG, "votes_by", n=prod["votes"])}' if prod.get("votes", 1) > 1 else "")
            )
            price_html = (
                f'<span style="color:#0052D4;font-weight:800;">₪{prod["line_total"]:.2f}</span> '
                f'<span style="color:#64748b;font-size:0.76rem;">(₪{prod["unit_price"]:.2f} {tr(LANG, "per_unit")})</span>'
                if prod.get("unit_price")
                else f'<span style="color:#64748b;font-size:0.76rem;">{tr(LANG, "unpriced")}</span>'
            )
            promo_loc = disp_promo(prod["promo_text"]) if prod.get("promo_text") else ""
            promo_sub = (
                f' • <span style="background:#fef3c7;color:#92400e;padding:1px 6px;border-radius:6px;font-weight:700;">🏷️ {html.escape(promo_loc)}</span>'
                if promo_loc
                else ""
            )

            with top_cart_cols[c_pos % 2]:
                with st.container(border=True):
                    tc_info, tc_ctrl = st.columns([3.85, 1.0])
                    with tc_info:
                        st.markdown(
                            compact_html(
                                f"""
                                <div class="cart-row-flex" dir="{DIR_VAL}">
                                    <div class="cart-thumb">{thumb_inner}</div>
                                    <div style="flex:1;min-width:0;">
                                        <div style="font-size:0.95rem;font-weight:800;color:#0f172a;line-height:1.25;">
                                            {urgent_badge}{html.escape(item_disp)} <span style="color:#2563eb;">×{prod['qty']}</span>
                                        </div>
                                        <div style="font-size:0.78rem;color:#475569;margin-top:3px;">
                                            {price_html}{promo_sub}{req_html}
                                        </div>
                                    </div>
                                </div>
                                """
                            ),
                            unsafe_allow_html=True,
                        )
                    with tc_ctrl:
                        b_dec, b_inc, b_del = st.columns(3)
                        with b_dec:
                            st.button(
                                "−",
                                key=f"top_dec_{orig_i}",
                                type="secondary",
                                on_click=adjust_cart_item_qty,
                                args=(orig_i, -1),
                            )
                        with b_inc:
                            st.button(
                                "+",
                                key=f"top_inc_{orig_i}",
                                type="secondary",
                                on_click=adjust_cart_item_qty,
                                args=(orig_i, 1),
                            )
                        with b_del:
                            st.button(
                                "✕",
                                key=f"top_del_{orig_i}",
                                type="secondary",
                                help=app_tr("del_item_help"),
                                on_click=remove_cart_item,
                                args=(orig_i,),
                            )

        deal_tips = analyze_cart_deals(enriched_cart)
        for t_idx, tip in enumerate(deal_tips[:2]):
            row_for_tip = enriched_cart[tip["cart_idx"]]
            tip_name_disp = disp_name(tip["item_name"])
            tip_promo_disp = disp_promo(tip["promo_text"])
            d_c1, d_c2 = st.columns([4, 1.2])
            with d_c1:
                st.info(
                    tr(
                        LANG,
                        "deal_opt_prefix",
                        name=tip_name_disp,
                        qty=row_for_tip.get("qty", 1),
                        promo=tip_promo_disp,
                        need=tip["need_more"],
                    )
                )
            with d_c2:
                st.write("")
                st.button(
                    tr(LANG, "deal_opt_btn", n=tip["need_more"]),
                    key=f"deal_boost_{t_idx}_{tip['cart_idx']}",
                    type="primary",
                    on_click=adjust_cart_item_qty,
                    args=(row_for_tip["_orig_idx"], tip["need_more"]),
                    use_container_width=True,
                )

    # --- כפתור פתיחה/סגירה של אזור קניין בסופר (סגור כברירת מחדל!) ---
    buyer_is_open = bool(st.session_state.get("buyer_area_open", False))
    st.button(
        app_tr("close_buyer_btn") if buyer_is_open else app_tr("open_buyer_btn"),
        key="toggle_buyer_area_btn",
        type="primary" if buyer_is_open else "secondary",
        on_click=toggle_buyer_area,
        use_container_width=True,
    )

    if buyer_is_open:
        with st.container(border=True):
            st.markdown(app_tr("buyer_panel_hdr"))
            if not enriched_cart:
                st.info(tr(LANG, "cart_empty"))
            else:
                if missing_in_branch_count > 0:
                    st.warning(tr(LANG, "missing_warn", n=missing_in_branch_count))

                tool_c1, tool_c2, tool_c3 = st.columns([1.5, 1.5, 1.4])
                with tool_c1:
                    cart_xlsx_bytes = safe_build_cart_excel_bytes(
                        enriched_cart,
                        store_name=(shufersal_catalog or {}).get("store_name", DEFAULT_STORE_NAME),
                        lang_code=LANG,
                    )
                    st.download_button(
                        tr(LANG, "dl_cart_xlsx"),
                        data=cart_xlsx_bytes,
                        file_name=f"capow_shopping_list_{LANG}_{now_ist_str('%Y%m%d')}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                    )
                with tool_c2:
                    wa_text = safe_format_whatsapp_summary(
                        enriched_cart,
                        total_estimated=estimated_total_nis,
                        store_name=(shufersal_catalog or {}).get("store_name", DEFAULT_STORE_NAME),
                        lang_code=LANG,
                    )
                    if hasattr(st, "popover"):
                        with st.popover(tr(LANG, "wa_popover"), use_container_width=True):
                            st.code(wa_text, language="markdown")
                    else:
                        with st.expander(tr(LANG, "wa_popover")):
                            st.code(wa_text, language="markdown")
                with tool_c3:
                    group_by_aisle = st.toggle(tr(LANG, "buyer_toggle"), value=True, key="buyer_group_toggle")

                st.caption(tr(LANG, "buyer_tip"))

                checked_by_orig_idx: dict[int, bool] = {}
                if group_by_aisle:
                    grouped_dict: dict[str, list[dict[str, Any]]] = {}
                    for row in enriched_cart:
                        aisle_disp = translate_aisle_ru(row["aisle"]) if IS_RU else row["aisle"]
                        grouped_dict.setdefault(aisle_disp, []).append(row)
                    aisle_buckets = list(grouped_dict.items())
                else:
                    aisle_buckets = [(tr(LANG, "all_items_flat"), enriched_cart)]

                for aisle_name, rows in aisle_buckets:
                    st.markdown(f"##### {aisle_name}")
                    for prod in rows:
                        orig_i = prod["_orig_idx"]
                        item_disp = disp_name(prod["item"])
                        thumb_inner = render_product_visual_html(
                            img_url=prod.get("thumb_url", ""),
                            alt_text=item_disp,
                            emoji=prod.get("emoji", "🛒"),
                            max_h=46,
                        )
                        with st.container(border=True):
                            r_chk, r_card, r_ctrl = st.columns([0.45, 3.6, 1.15])
                            with r_chk:
                                st.write("")
                                checked_by_orig_idx[orig_i] = st.checkbox(
                                    "✓",
                                    key=f"buyer_chk_{orig_i}",
                                    label_visibility="collapsed",
                                )
                            with r_card:
                                urgent_badge = (
                                    f'<span style="background:#fee2e2;color:#b91c1c;padding:2px 7px;border-radius:6px;font-size:0.74rem;font-weight:800;margin-inline-end:6px;">{tr(LANG, "urgent_pill")}</span>'
                                    if prod.get("urgent")
                                    else ""
                                )
                                reqs_raw = prod.get("requesters") or []
                                reqs_disp = [disp_name(str(x)) for x in reqs_raw]
                                req_html = (
                                    f' • <span style="color:#1d4ed8;font-weight:700;">{html.escape(tr(LANG, "req_by", names=", ".join(reqs_disp)))}</span>'
                                    if reqs_disp
                                    else (f' • {tr(LANG, "votes_by", n=prod["votes"])}' if prod.get("votes", 1) > 1 else "")
                                )
                                price_html = (
                                    f'<span style="color:#0052D4;font-weight:800;">₪{prod["line_total"]:.2f}</span> '
                                    f'<span style="color:#64748b;font-size:0.78rem;">(₪{prod["unit_price"]:.2f} {tr(LANG, "per_unit")})</span>'
                                    if prod.get("unit_price")
                                    else f'<span style="color:#64748b;font-size:0.78rem;">{tr(LANG, "unpriced")}</span>'
                                )
                                promo_loc = disp_promo(prod["promo_text"]) if prod.get("promo_text") else ""
                                promo_sub = (
                                    f' • <span style="background:#fef3c7;color:#92400e;padding:1px 6px;border-radius:6px;font-weight:700;">🏷️ {html.escape(promo_loc)}</span>'
                                    if promo_loc
                                    else ""
                                )
                                alt_sub = ""
                                if prod.get("in_stock") is False and prod.get("alternatives"):
                                    alts_str = ", ".join(
                                        f"{disp_name(a['name'])} (₪{a['price']:.2f})" for a in prod["alternatives"][:2]
                                    )
                                    alt_sub = f'<div style="font-size:0.76rem;color:#b45309;margin-top:2px;">{html.escape(tr(LANG, "alts_avail", alts=alts_str))}</div>'

                                st.markdown(
                                    compact_html(
                                        f"""
                                        <div class="cart-row-flex" dir="{DIR_VAL}">
                                            <div class="cart-thumb">{thumb_inner}</div>
                                            <div style="flex:1;">
                                                <div style="font-size:1rem;font-weight:800;color:#0f172a;">
                                                    {urgent_badge}{html.escape(item_disp)} <span style="color:#2563eb;">×{prod['qty']}</span>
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
                                m_col, p_col = st.columns(2)
                                with m_col:
                                    st.button(
                                        "−",
                                        key=f"dec_c_{orig_i}",
                                        type="secondary",
                                        on_click=adjust_cart_item_qty,
                                        args=(orig_i, -1),
                                    )
                                with p_col:
                                    st.button(
                                        "+",
                                        key=f"inc_c_{orig_i}",
                                        type="secondary",
                                        on_click=adjust_cart_item_qty,
                                        args=(orig_i, 1),
                                    )

                checked_count = sum(1 for v in checked_by_orig_idx.values() if v)
                if checked_count > 0:
                    st.progress(
                        checked_count / max(1, len(enriched_cart)),
                        text=tr(LANG, "collected_prog", done=checked_count, total=len(enriched_cart)),
                    )

                with st.container(border=True):
                    b_col1, b_col2, b_col3 = st.columns([1.9, 1.35, 1.35])
                    with b_col1:
                        buyer_password_input = st.text_input(
                            tr(LANG, "buyer_pwd_lbl"),
                            type="password",
                            max_chars=64,
                            key="buyer_pwd_input",
                        )
                    with b_col2:
                        st.write("")
                        st.write("")
                        if st.button(tr(LANG, "buyer_submit"), key="buyer_clean_checked_btn", type="primary", use_container_width=True):
                            pw_ok, pw_err = check_password_secure(
                                buyer_password_input, BUYER_PASSWORD, "buyer_pwd_empty", "buyer_pwd_wrong"
                            )
                            if not pw_ok:
                                st.warning(pw_err) if buyer_password_input == "" or not BUYER_PASSWORD else st.error(pw_err)
                            elif checked_count == 0:
                                st.warning(app_tr("buyer_none_checked"))
                            else:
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
                                        tr(LANG, "toast_cart_cleaned", n=len(bought_records)),
                                        "✅",
                                    )
                                    st.rerun()
                                else:
                                    st.error(redact_sensitive_text(save_msg, _SENSITIVE_SECRETS))
                    with b_col3:
                        st.write("")
                        st.write("")
                        if st.button(app_tr("buyer_clear_all"), key="buyer_clear_all_btn", type="secondary", use_container_width=True):
                            pw_ok, pw_err = check_password_secure(
                                buyer_password_input, BUYER_PASSWORD, "buyer_pwd_empty", "buyer_pwd_wrong"
                            )
                            if not pw_ok:
                                st.warning(pw_err) if buyer_password_input == "" or not BUYER_PASSWORD else st.error(pw_err)
                            else:
                                bought_ts = now_ist_str("%d/%m/%Y %H:%M")
                                bought_records = [
                                    {
                                        "item": raw_prod.get("item", ""),
                                        "base_name": raw_prod.get("base_name", ""),
                                        "emoji": raw_prod.get("emoji", "📦"),
                                        "qty": raw_prod.get("qty", 1),
                                        "bought_at": bought_ts,
                                    }
                                    for raw_prod in shopping_list
                                ]
                                db_data["shopping_list"] = []
                                db_data.setdefault("purchase_history", []).extend(bought_records)
                                ok, save_msg = save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                                if ok:
                                    st.session_state["buyer_area_open"] = False
                                    st.session_state["pending_toast"] = (
                                        app_tr("toast_all_cleared", n=len(bought_records)),
                                        "✅",
                                    )
                                    st.rerun()
                                else:
                                    st.error(redact_sensitive_text(save_msg, _SENSITIVE_SECRETS))

st.write("")

# --- סרגל פרסונליזציה ואפשרויות הוספה ---
with st.container(border=True):
    p_c1, p_c2, p_c3, p_c4 = st.columns([1.6, 2.5, 0.9, 1.3])
    with p_c1:
        st.text_input(
            tr(LANG, "req_label"),
            key="requester_name",
            max_chars=40,
            placeholder=tr(LANG, "req_ph"),
        )
    with p_c2:
        st.text_input(
            tr(LANG, "note_label"),
            key="user_note",
            max_chars=120,
            placeholder=tr(LANG, "note_ph"),
        )
    with p_c3:
        st.number_input(tr(LANG, "qty_label"), min_value=1, max_value=20, step=1, key="add_qty")
    with p_c4:
        st.write("")
        st.write("")
        st.checkbox(tr(LANG, "urgent_label"), key="add_urgent")

# --- לשוניות חוויית הסופר הוויזואלית ---
tab_supermarket, tab_office_quick, tab_smart_deals = st.tabs(
    [
        tr(LANG, "tab_super"),
        tr(LANG, "tab_quick"),
        tr(LANG, "tab_deals"),
    ]
)

with tab_supermarket:
    s_bar1, s_bar2 = st.columns([3.8, 1.2])
    with s_bar1:
        global_visual_q_raw = st.text_input(
            tr(LANG, "search_lbl"),
            placeholder=tr(LANG, "search_ph"),
            max_chars=80,
            key="global_visual_search",
        ).strip()
        global_visual_q = normalize_search_query_bilingual(global_visual_q_raw)
    with s_bar2:
        st.write("")
        st.write("")
        global_only_promo = st.checkbox(tr(LANG, "only_promo"), key="global_visual_promo")

    if global_visual_q or global_only_promo:
        raw_hits = search_branch_products(
            global_visual_q,
            shufersal_index,
            only_promos=global_only_promo,
            limit=60,
        )
        if not raw_hits:
            st.warning(tr(LANG, "no_search_res", q=global_visual_q_raw))
        else:
            hit_brands: dict[str, int] = {}
            for h in raw_hits:
                b = h.get("clean_brand") or extract_clean_brand(h)
                hit_brands[b] = hit_brands.get(b, 0) + 1
            sorted_hit_brands = sorted(hit_brands.items(), key=lambda kv: (kv[0] == "מותגים נוספים", -kv[1]))
            b_map = {f"{tr(LANG, 'all_brands')} ({len(raw_hits)})": "all"}
            for bn_he, bc in sorted_hit_brands[:10]:
                b_map[f"{disp_brand(bn_he)} ({bc})"] = bn_he

            picked_search_b = render_pill_selector(
                tr(LANG, "filter_brand_search"),
                options=list(b_map.keys()),
                key=f"search_brand_pills_{LANG}",
            )
            chosen_b_he = b_map.get(picked_search_b, "all")
            shown_hits = [
                h for h in raw_hits if chosen_b_he == "all" or (h.get("clean_brand") or extract_clean_brand(h)) == chosen_b_he
            ]
            st.caption(tr(LANG, "found_n", n=len(shown_hits)))
            render_visual_product_grid(
                products=shown_hits[:24],
                key_prefix=f"glob_vis_{LANG}",
                context_query=global_visual_q,
                cols_count=4,
                inside_dialog=False,
            )
        st.divider()

    st.markdown(tr(LANG, "choose_dept"))

    if st.session_state.get("inline_selected_family"):
        inl_fam_id, inl_preset = st.session_state["inline_selected_family"]
        with st.container(border=True):
            if st.button(tr(LANG, "close_shelf"), key="close_inl_shelf", type="secondary"):
                st.session_state["inline_selected_family"] = None
                st.rerun()
            render_family_shelf_explorer(inl_fam_id, preset_search=inl_preset, inside_dialog=False)

    shelf_cols = st.columns(4)
    for f_idx, fam in enumerate(SMART_FAMILIES):
        fid = fam["id"]
        f_title_disp, f_sub_disp, _ = disp_family_meta(fam)
        safe_fam_emoji = html.escape(str(fam["emoji"]))
        hero_img = FAMILY_HERO_IMAGES.get(fid, "")
        cat_vis_html = render_product_visual_html(
            img_url=hero_img,
            alt_text=f_title_disp,
            emoji=fam["emoji"],
            brand_or_label=f_title_disp,
            max_h=96,
        )

        with shelf_cols[f_idx % 4]:
            with st.container(border=True):
                st.markdown(
                    compact_html(
                        f"""
                        <div class="cat-shelf-card" dir="{DIR_VAL}">
                            <div class="cat-img-wrap">{cat_vis_html}</div>
                            <div class="cat-title">{safe_fam_emoji} {html.escape(f_title_disp)}</div>
                            <div class="cat-sub">{html.escape(f_sub_disp)}</div>
                        </div>
                        """
                    ),
                    unsafe_allow_html=True,
                )
                if st.button(
                    tr(LANG, "open_shelf_btn"),
                    key=f"open_shelf_{fid}",
                    type="primary",
                    use_container_width=True,
                ):
                    st.session_state["dialog_added_count"] = 0
                    open_visual_shelf_modal(fid)

with tab_office_quick:
    st.markdown(tr(LANG, "quick_hdr"))
    cat_keys_he = list(CATEGORIES.keys())
    cat_labels_disp = [translate_category_title_ru(c) if IS_RU else c for c in cat_keys_he]
    cat_tabs = st.tabs(cat_labels_disp)
    for c_tab, cat_name_he in zip(cat_tabs, cat_keys_he):
        items = CATEGORIES[cat_name_he]
        with c_tab:
            q_cols = st.columns(4)
            for idx, item in enumerate(items):
                p_name_he = item["name"]
                p_emj = item.get("emoji", "📦")
                safe_p_emj = html.escape(str(p_emj))
                in_c = cart_qty_by_norm.get(normalize_hebrew(p_name_he), 0)

                with q_cols[idx % 4]:
                    with st.container(border=True):
                        if p_name_he == "אחר":
                            svg_other = render_inline_svg_illustration("✍️", tr(LANG, "other_svg_lbl"), size_px=100)
                            st.markdown(
                                compact_html(
                                    f"""
                                    <div dir="{DIR_VAL}">
                                        <div class="prod-stage">{svg_other}</div>
                                        <div class="prod-title" style="text-align:center !important;">{html.escape(tr(LANG, 'other_card_title'))}</div>
                                        <div style="text-align:center;font-size:0.77rem;color:#64748b;margin-bottom:14px;">
                                            {html.escape(tr(LANG, 'other_card_sub'))}
                                        </div>
                                    </div>
                                    """
                                ),
                                unsafe_allow_html=True,
                            )
                            st.button(
                                tr(LANG, "other_btn"),
                                key=f"q_other_{cat_name_he}_{idx}",
                                type="secondary",
                                on_click=add_product_to_list,
                                args=("אחר", "❓"),
                                use_container_width=True,
                            )
                        else:
                            p_name_loc = disp_name(p_name_he)
                            m_info = match_product_in_branch(p_name_he, shufersal_index)
                            best_m = m_info.get("best_match")
                            matched_code = best_m.get("code", "") if best_m else ""
                            img_u = (best_m or {}).get("image_url", "")
                            if not img_u or not is_safe_img_url(img_u):
                                img_u, _ = get_product_image_fast(
                                    code=matched_code,
                                    name=best_m.get("name", p_name_he) if best_m else p_name_he,
                                    emoji=p_emj,
                                    staple_alias=p_name_he,
                                )
                            if not img_u and best_m and matched_code:
                                live_map = resolve_images_for_items(
                                    [best_m], context_query=p_name_he, max_network_skus=2
                                )
                                img_u = live_map.get(matched_code, "")
                            vis_html = render_product_visual_html(
                                img_url=img_u,
                                alt_text=p_name_loc,
                                emoji=p_emj,
                                brand_or_label=p_name_loc,
                                max_h=112,
                            )
                            price_lbl = (
                                f"₪{best_m['price']:.2f}"
                                if best_m and best_m.get("price")
                                else tr(LANG, "office_cat_lbl")
                            )
                            promo_badge = (
                                f'<span class="badge-promo-top">{tr(LANG, "badge_promo")}</span>'
                                if best_m and best_m.get("promos")
                                else ""
                            )
                            incart_badge = (
                                f'<span class="badge-incart-top">{tr(LANG, "badge_incart", n=in_c)}</span>'
                                if in_c
                                else ""
                            )

                            st.markdown(
                                compact_html(
                                    f"""
                                    <div dir="{DIR_VAL}" style="direction:{DIR_VAL};text-align:{ALIGN_VAL};">
                                        <div class="prod-stage">{promo_badge}{incart_badge}{vis_html}</div>
                                        <div class="prod-title">{safe_p_emj} {html.escape(p_name_loc)}</div>
                                        <div class="prod-meta-row">
                                            <span class="prod-price">{price_lbl}</span>
                                            <span class="prod-weight">{tr(LANG, 'branch_short')}</span>
                                        </div>
                                    </div>
                                    """
                                ),
                                unsafe_allow_html=True,
                            )
                            st.button(
                                tr(LANG, "add_more_btn", n=in_c) if in_c else tr(LANG, "add_btn"),
                                key=f"q_add_{cat_name_he}_{idx}_{p_name_he}",
                                type="primary",
                                on_click=add_product_to_list,
                                kwargs={
                                    "name": p_name_he,
                                    "emoji": p_emj,
                                    "shufersal_code": matched_code,
                                    "image_url": img_u if is_safe_img_url(img_u) else "",
                                },
                                use_container_width=True,
                            )
                            target_fam = map_office_item_to_family_id(p_name_he, cat_name_he)
                            _staple_q_map = {
                                "חלב שיבולת שועל אלפרו": "שיבולת שועל",
                                "חלב סויה תנובה": "סויה",
                                "נס קפה טסטרס צ'ויס": "קפה נמס",
                                "קפה שחור עלית": "קפה טורקי",
                                "פחית קוקה קולה": "קולה",
                                "מים מינרלים (שישייה)": "מים",
                                "סודה קרה": "סודה",
                                "כרוב סגול": "כרוב",
                                "מלפפונים במלח": "במלח",
                                "ממרח פלפלים": "פלפל",
                                "נייר סופג": "מגבות נייר",
                                "נייר טואלט": "טואלט",
                                "סבון כלים": "כלים",
                            }
                            preset_q = _staple_q_map.get(p_name_he, p_name_he.split(" ")[0])
                            if IS_RU:
                                _ru_q_map = {
                                    "חלב": "молоко",
                                    "שיבולת שועל": "овсяное",
                                    "סויה": "соевое",
                                    "קוטג'": "коттедж",
                                    "גבינה": "сыр",
                                    "יוגורט": "йогурт",
                                    "מעדן": "десерт",
                                    "קולה": "кола",
                                    "ספרייט": "спрайт",
                                    "מים": "вода",
                                    "סודה": "содовая",
                                    "קפה טורקי": "черный кофе",
                                    "קפה נמס": "растворимый",
                                    "קפסולות": "капсулы",
                                    "לחם": "хлеб",
                                    "פיתות": "питы",
                                    "פסטרמה": "пастрама",
                                    "סלמי": "салями",
                                    "קבנוס": "кабанос",
                                    "עגבניות": "помидоры",
                                    "מלפפונים": "огурцы",
                                    "כרוב": "капуста",
                                    "חציל": "חומוס" if False else "",
                                    "מיונז": "майонез",
                                    "פלפל": "перец",
                                    "במלח": "соленые",
                                    "טחינה": "тхина",
                                    "במבה": "бамба",
                                    "ביסלי": "бисли",
                                    "תפוצ'יפס": "чипсы",
                                    "שוקולד": "шоколад",
                                    "בננות": "бананы",
                                    "תפוחים": "яблоки",
                                    "מגבות נייר": "полотенца",
                                    "טואלט": "туалетная",
                                    "כלים": "посуды",
                                }
                                preset_q = _ru_q_map.get(preset_q, "")
                            if st.button(
                                tr(LANG, "pick_brand_type_btn"),
                                key=f"q_var_{cat_name_he}_{idx}_{p_name_he}",
                                type="secondary",
                                use_container_width=True,
                            ):
                                st.session_state["dialog_added_count"] = 0
                                st.session_state["_force_shelf_preset"] = (target_fam, preset_q)
                                open_visual_shelf_modal(target_fam, preset_search=preset_q)

with tab_smart_deals:
    insights = compute_smart_insights(db_data)
    if insights["restock_suggestions"]:
        st.markdown(tr(LANG, "restock_hdr"))
        sug_cols = st.columns(min(4, max(2, len(insights["restock_suggestions"]))))
        for s_idx, sug in enumerate(insights["restock_suggestions"]):
            em = sug.get("emoji", "⚡")
            safe_em = html.escape(str(em))
            sug_he = sug["name"]
            sug_disp = disp_name(sug_he)
            m_info = match_product_in_branch(sug_he, shufersal_index)
            best_m = m_info.get("best_match")
            img_u, _ = get_product_image_fast(
                code=(best_m or {}).get("code", ""),
                name=sug_he,
                emoji=em,
                staple_alias=sug_he,
            )
            sug_vis = render_product_visual_html(img_u, sug_disp, emoji=em, max_h=88)
            with sug_cols[s_idx % len(sug_cols)]:
                with st.container(border=True):
                    st.markdown(
                        compact_html(
                            f"""
                            <div dir="{DIR_VAL}" style="direction:{DIR_VAL};text-align:{ALIGN_VAL};">
                                <div class="prod-stage" style="height:105px;">{sug_vis}</div>
                                <div class="prod-title">{safe_em} {html.escape(sug_disp)}</div>
                                <div style="font-size:0.76rem;color:#64748b;margin-bottom:6px;">
                                    {html.escape(tr(LANG, 'ordered_n_times', n=sug['count']))}
                                </div>
                            </div>
                            """
                        ),
                        unsafe_allow_html=True,
                    )
                    st.button(
                        tr(LANG, "restock_btn"),
                        key=f"restock_{s_idx}_{sug_he}",
                        type="primary",
                        on_click=add_product_to_list,
                        args=(sug_he, em),
                        use_container_width=True,
                    )
        st.divider()

    st.markdown(tr(LANG, "hot_promos_hdr"))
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
            key_prefix=f"hot_promos_{LANG}",
            context_query="מבצע יוגורט קפה חטיפים",
            cols_count=4,
            inside_dialog=False,
        )
    else:
        st.info(tr(LANG, "hot_promos_empty"))

    if insights["top_favorites"]:
        st.markdown(tr(LANG, "top_fav_hdr"))
        st.markdown(
            "  •  ".join(
                f"**{html.escape(disp_name(f['name']))}** ({int(f['count'])} {tr(LANG, 'orders_word')})"
                for f in insights["top_favorites"]
            )
        )

st.divider()

# --- תיבת סנכרון ואקסל מלא של שופרסל רחוב האנרגיה 77 ---
with st.expander(tr(LANG, "sync_exp"), expanded=False):
    if shufersal_catalog:
        st.markdown(
            tr(
                LANG,
                "sync_info",
                store=tr(LANG, "store_name_disp"),
                sid=shufersal_catalog.get("store_id", 90),
                ts=shufersal_catalog.get("synced_at_ist", ""),
                total=f"{shufersal_catalog.get('total_items', 0):,}",
                promos=f"{shufersal_catalog.get('items_on_promo', 0):,}",
            )
        )
    else:
        st.warning(tr(LANG, "sync_missing"))

    b_sync_col, b_xlsx_col = st.columns(2)
    with b_sync_col:
        if st.button(tr(LANG, "sync_now_btn"), type="primary", use_container_width=True):
            now_mono = time.monotonic()
            last_sync_mono = float(st.session_state.get("last_manual_sync_ts", 0.0) or 0.0)
            if (now_mono - last_sync_mono) < 60.0:
                st.warning(app_tr("sync_cooldown", sec=max(1, int(60.0 - (now_mono - last_sync_mono)))))
            else:
                st.session_state["last_manual_sync_ts"] = now_mono
                with st.spinner(tr(LANG, "sync_spinner")):
                    try:
                        updated = sync_branch_catalog(
                            store_id=DEFAULT_STORE_ID,
                            json_path=JSON_OUTPUT_PATH,
                            excel_path=EXCEL_OUTPUT_PATH,
                        )
                        st.cache_resource.clear()
                        st.session_state["pending_toast"] = (
                            f"✅ {updated['total_items']:,}",
                            "🏪",
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(redact_sensitive_text(str(exc), _SENSITIVE_SECRETS))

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
                        label=tr(LANG, "dl_branch_xlsx"),
                        data=xf.read(),
                        file_name=f"shufersal_haenergia_90_{shufersal_catalog.get('synced_date_ist', 'latest')}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                    )

# --- ממשק מנהל + פוסטר QR להדפסה על דלת המקרר ---
with st.expander(tr(LANG, "admin_exp")):
    adm_tab_qr, adm_tab_edit = st.tabs([tr(LANG, "adm_tab_qr"), tr(LANG, "adm_tab_edit")])

    with adm_tab_qr:
        app_url = "https://capow-fridge.streamlit.app/"
        qr_img_src = f"https://api.qrserver.com/v1/create-qr-code/?size=220x220&margin=8&data={urllib.parse.quote(app_url)}"
        st.markdown(
            compact_html(
                f"""
                <div dir="{DIR_VAL}" style="background:linear-gradient(135deg,#0f2c59,#0052D4);color:white;border-radius:20px;padding:24px;text-align:center;max-width:440px;margin:0 auto;">
                    <div style="font-size:1.45rem;font-weight:900;margin-bottom:6px;text-align:center;">{html.escape(tr(LANG, 'qr_title'))}</div>
                    <div style="font-size:0.93rem;color:#dbeafe;margin-bottom:16px;text-align:center;">{html.escape(tr(LANG, 'qr_sub'))}</div>
                    <div style="background:white;display:inline-block;padding:12px;border-radius:16px;box-shadow:0 8px 24px rgba(0,0,0,0.2);">
                        <img src="{qr_img_src}" alt="QR Code" width="190" height="190" />
                    </div>
                    <div style="font-size:0.82rem;color:#bfdbfe;margin-top:12px;direction:ltr;text-align:center;">capow-fridge.streamlit.app</div>
                </div>
                """
            ),
            unsafe_allow_html=True,
        )
        st.caption(tr(LANG, "qr_tip"))

    with adm_tab_edit:
        admin_pwd = st.text_input(
            tr(LANG, "adm_pwd_lbl"),
            type="password",
            max_chars=64,
            key="admin_password_input",
        )
        if admin_pwd:
            adm_ok, adm_err = check_password_secure(admin_pwd, ADMIN_PASSWORD, "", "adm_wrong")
        else:
            adm_ok, adm_err = False, ""

        if adm_ok:
            st.success(tr(LANG, "adm_ok"))
            tab_add_cat, tab_edit_prod, tab_restore = st.tabs(
                [tr(LANG, "adm_t1"), tr(LANG, "adm_t2"), tr(LANG, "adm_t3")]
            )

            with tab_add_cat:
                new_cat_name = st.text_input(tr(LANG, "new_cat_lbl"), max_chars=50, key="new_cat_input").strip()
                if st.button(tr(LANG, "add_cat_btn"), type="primary"):
                    if new_cat_name and new_cat_name not in db_data["categories"]:
                        db_data["categories"][new_cat_name] = [{"name": "אחר", "emoji": "❓"}]
                        ok, _ = save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                        if ok:
                            st.rerun()

                st.markdown("---")
                if db_data["categories"]:
                    cat_del_map = {
                        (translate_category_title_ru(c) if IS_RU else c): c for c in db_data["categories"].keys()
                    }
                    picked_del = st.selectbox(tr(LANG, "del_cat_lbl"), list(cat_del_map.keys()), key="cat_del_sel")
                    cat_to_del = cat_del_map[picked_del]
                    if st.button(tr(LANG, "del_cat_btn"), type="secondary"):
                        if len(db_data["categories"]) > 1:
                            del db_data["categories"][cat_to_del]
                            ok, _ = save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                            if ok:
                                st.rerun()
                        else:
                            st.warning(tr(LANG, "last_cat_warn"))

            with tab_edit_prod:
                if db_data["categories"]:
                    cat_edit_map = {
                        (translate_category_title_ru(c) if IS_RU else c): c for c in db_data["categories"].keys()
                    }
                    picked_ed = st.selectbox(tr(LANG, "edit_cat_lbl"), list(cat_edit_map.keys()), key="cat_edit_sel")
                    cat_to_edit = cat_edit_map[picked_ed]
                    if cat_to_edit:
                        st.markdown(tr(LANG, "add_prod_hdr"))
                        c_name, c_emj, c_btn = st.columns([3, 1, 1.2])
                        new_p_name = c_name.text_input(
                            tr(LANG, "prod_name_lbl"), max_chars=60, key=f"p_name_{cat_to_edit}"
                        ).strip()
                        new_p_emoji = c_emj.text_input(
                            tr(LANG, "prod_emj_lbl"), max_chars=8, key=f"p_emj_{cat_to_edit}"
                        ).strip()

                        if c_btn.button(tr(LANG, "add_prod_btn"), type="primary"):
                            if new_p_name:
                                new_item = {"name": new_p_name, "emoji": new_p_emoji or "📦"}
                                cat_list = db_data["categories"][cat_to_edit]
                                if cat_list and cat_list[-1].get("name") == "אחר":
                                    cat_list.insert(len(cat_list) - 1, new_item)
                                else:
                                    cat_list.append(new_item)
                                ok, _ = save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                                if ok:
                                    st.rerun()

                        st.markdown("---")
                        st.markdown(tr(LANG, "existing_prods_hdr"))
                        for p_idx, p in enumerate(db_data["categories"][cat_to_edit]):
                            col1, col2 = st.columns([4, 1])
                            col1.text(f"{p['emoji']} {disp_name(p['name'])}")
                            if p["name"] != "אחר":
                                if col2.button("🗑️", key=f"del_{cat_to_edit}_{p_idx}_{p['name']}", type="secondary"):
                                    db_data["categories"][cat_to_edit].pop(p_idx)
                                    save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                                    st.rerun()
                            else:
                                col2.markdown(tr(LANG, "fixed_lbl"))

            with tab_restore:
                st.markdown(tr(LANG, "restore_desc"))
                if st.button(tr(LANG, "restore_btn"), type="secondary"):
                    db_data["categories"] = copy.deepcopy(DEFAULT_CATEGORIES)
                    ok, _ = save_all_data(db_data, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                    if ok:
                        st.rerun()
        elif adm_err:
            st.error(adm_err)

# --- אבחון שרת, אחסון ולוגים (מוגן בסיסמת מנהל למניעת דליפת לוגים ושריפת מכסת ענן) ---
with st.expander(tr(LANG, "diag_exp")):
    st_status = get_storage_status()
    mode_label = {
        "cloud_jsonbin": tr(LANG, "mode_cloud"),
        "local_sqlite_fallback": tr(LANG, "mode_fallback"),
        "local_sqlite": tr(LANG, "mode_local"),
    }.get(st_status.get("mode", ""), st_status.get("mode", ""))

    st.markdown(f"{tr(LANG, 'db_mode_lbl')} {mode_label}")
    st.caption(f"{tr(LANG, 'last_sync_lbl')} `{st_status.get('last_sync_ist', '')}`")

    diag_pwd = st.text_input(
        app_tr("diag_admin_lbl"),
        type="password",
        max_chars=64,
        key="diag_admin_pwd_input",
    )
    if diag_pwd:
        diag_ok, diag_err = check_password_secure(diag_pwd, ADMIN_PASSWORD, "", "adm_wrong")
        if diag_ok:
            if st_status.get("last_error"):
                safe_err = redact_sensitive_text(str(st_status["last_error"]), _SENSITIVE_SECRETS)
                st.caption(f"{tr(LANG, 'last_err_lbl')} `{safe_err}`")

            if st.button(tr(LANG, "test_cloud_btn"), type="secondary", use_container_width=True):
                refreshed = load_all_data(
                    api_key=JSONBIN_API_KEY,
                    bin_id=JSONBIN_BIN_ID,
                    force_cloud_refresh=True,
                )
                ok, msg = save_all_data(refreshed, api_key=JSONBIN_API_KEY, bin_id=JSONBIN_BIN_ID)
                if ok:
                    st.success("OK ⚡")
                else:
                    st.error(redact_sensitive_text(msg, _SENSITIVE_SECRETS))

            logs_txt = redact_sensitive_text(read_logs(), _SENSITIVE_SECRETS)
            if logs_txt:
                disp_logs = translate_logs_safe(logs_txt) if IS_RU else logs_txt
                st.text_area(tr(LANG, "logs_lbl"), disp_logs, height=140, disabled=True)
        elif diag_err:
            st.error(diag_err)
