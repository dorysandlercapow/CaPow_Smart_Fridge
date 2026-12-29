"""
Hybrid Real Product Image Resolver for CaPow Smart Fridge v3.1.

Combines:
  1. Pre-seeded 567 real Shufersal Online Cloudinary product images (`shufersal_images_seed.py`)
     with 100% deterministic 13-digit GS1 <-> Shufersal SKU mapping + 100% staple coverage.
  2. Persistent SQLite cache (`kv_store` key `shufersal_image_cache`) so resolved URLs survive restarts.
  3. Live concurrent Shufersal Online SSR search resolver (`ThreadPoolExecutor(max_workers=6)`)
     supporting both 1-shot category/brand page harvesting (30+ SKUs per request) and exact SKU lookup,
     plus OpenFoodFacts barcode fallback.
  4. Pure inline <svg> fallback (never base64 data:image/svg+xml which DOMPurify strips, and never
     indented multi-line HTML which CommonMark turns into <pre><code> blocks).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import html
import json
import re
import sqlite3
import ssl
import threading
import time
import urllib.parse
import urllib.request
from typing import Any

from shufersal_images_seed import SEED_IMAGE_BY_CODE, SEED_PRODUCTS
from storage import SQLITE_DB_PATH, now_ist_str

_CACHE_LOCK = threading.Lock()
_LOADED_FROM_DB = False
_DYNAMIC_SKU_CACHE: dict[str, str] = {}
_NEGATIVE_SKU_TS: dict[str, float] = {}
_HARVESTED_QUERIES: set[str] = set()

NEGATIVE_TTL_SEC = 86_400.0  # 24 hours

SHUFERSAL_IMG_RE = re.compile(
    r"(https://(?:res\.cloudinary\.com/shufersal/image/upload/[^\s\"'<>)\]]*product_images/[^\s\"'<>)\]]+"
    r"|media\.shufersal\.co\.il/product_images/[^\s\"'<>)\]]+))",
    re.IGNORECASE,
)
SKU_FROM_URL_RE = re.compile(r"_P_(\d+)_1\.(?:png|jpg|jpeg|webp)", re.IGNORECASE)

# Curated hero product photos from Shufersal Online for visual category cards
FAMILY_HERO_IMAGES: dict[str, str] = {
    "yogurt": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/ZTY60_L_P_7290119374953_1.png",
    "milk": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/FBI28_L_P_56845_1.png",
    "alt_milk": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/QFA60_L_P_5411188127697_1.png",
    "cheese": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/SGG26_L_P_48185_1.png",
    "soft_drinks": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/EFZ40_L_P_7290110115418_1.png",
    "water_soda": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/DKI44_L_P_7290110114855_1.png",
    "coffee_tea": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/HLL52_L_P_4607001774556_1.png",
    "bakery": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/QZY42_L_P_7290018500361_1.png",
    "deli": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/OTX32_L_P_6742292_1.png",
    "salads_spreads": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/ITA64_L_P_7296073725565_1.png",
    "produce": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/WWC30_L_P_965253_1.png",
    "salty_snacks": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/AIZ46_L_P_7290118426240_1.png",
    "sweets_bars": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/OJN56_L_P_7290119384822_1.png",
    "cleaning": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/GCC60_L_P_7290111346989_1.png",
}

STAPLE_EXACT_IMAGES: dict[str, str] = {
    "חלב רגיל 3%": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/FBI28_L_P_56845_1.png",
    "חלב דל שומן 1%": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/JTC18_L_P_42435_1.png",
    "חלב שיבולת שועל אלפרו": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/QFA60_L_P_5411188127697_1.png",
    "חלב סויה תנובה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/RXB32_L_P_4125578_1.png",
    "קוטג 5%": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/UMK28_L_P_4127329_1.png",
    "גבינה לבנה 5%": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/SGG26_L_P_48185_1.png",
    "גבינה צהובה עמק": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/BSC62_L_P_7296073527473_1.png",
    "יוגורט פרו": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/OEJ44_L_P_7290112336712_1.png",
    "יוגורט מולר": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/AFH40_L_P_7290114313360_1.png",
    "מעדן שוקולד": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/OUB48_L_P_7290104726712_1.png",
    "קולה זירו": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/EFZ40_L_P_7290110115418_1.png",
    "פחית קוקה קולה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/YFR48_L_P_7290011017866_1.png",
    "ספרייט זירו": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/ADM54_L_P_7290013585257_1.png",
    "מים מינרלים שישייה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/DKI44_L_P_7290110114855_1.png",
    "סודה קרה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/FDZ34_L_P_8757034_1.png",
    "קפה שחור עלית": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/ZKP22_L_P_176062_1.png",
    "נס קפה טסטרס צויס": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/CPE24_L_P_72753_1.png",
    "קפסולות קפה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/APS40_L_P_8711000371183_1.png",
    "לחם מחיטה מלאה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/QOC54_L_P_7290017304885_1.png",
    "לחם לבן פרוס": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/QZY42_L_P_7290018500361_1.png",
    "פיתות טריות": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/ODR42_L_P_4685478_1.png",
    "פסטרמה חזה הודו": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/OTX32_L_P_6742292_1.png",
    "סלמי": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/CJU32_L_P_318677_1.png",
    "קבנוס": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/ROZ34_L_P_7290012226120_1.png",
    "עגבניות": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/CTV50_L_P_7296073440314_1.png",
    "מלפפונים": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/CVY60_L_P_7296073440369_1.png",
    "סלט כרוב אדום": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/WRU54_L_P_7290106577541_1.png",
    "חציל במיונז": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/INC54_L_P_7296073725411_1.png",
    "מיונז": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/VSN20_L_P_120836_1.png",
    "ממרח פלפלים": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/WSZ58_L_P_7290106577572_1.png",
    "טחינה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/WHV56_L_P_7290106577282_1.png",
    "במבה אסם": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/TBR24_L_P_66318_1.png",
    "ביסלי גריל": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/SUW18_L_P_66141_1.png",
    "תפוציפס": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/XGO52_L_P_7290119373253_1.png",
    "שוקולד פרה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/XCU52_L_P_7290119390731_1.png",
    "בננות": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/WWC30_L_P_965253_1.png",
    "תפוחים": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/UHJ32_L_P_963518_1.png",
    "נייר סופג": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/GCC60_L_P_7290111346989_1.png",
    "נייר טואלט": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/OLT52_L_P_7290103707088_1.png",
    "סבון כלים": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/QYC50_L_P_4084500853553_1.png",
}

XML_ABBREV_MAP: list[tuple[str, str]] = [
    ("גב.לבנה", "גבינה לבנה"),
    ("גב.צהובה", "גבינה צהובה"),
    ("ר.עגבניות", "רסק עגבניות "),
    ("נ.כלים", "נוזל כלים "),
    ("שבולת", "שיבולת"),
    ("שוקו.", "שוקולד "),
    ("יוגור.", "יוגורט "),
    ("גב.", "גבינה "),
    ("יוג.", "יוגורט "),
    ("מעד.", "מעדן "),
    ("מש.", "משקה "),
    ("ש.שועל", "שיבולת שועל"),
    ("שוק.", "שוקולד "),
    ("שו.לבן", "שוקולד לבן"),
    ("מלפ.", "מלפפון "),
    ("עגב.", "עגבניות "),
    ("עוג.", "עוגיות "),
    ("ביסק.", "ביסקוויט "),
    ("חטי.", "חטיף "),
    ("חט.", "חטיף "),
]


def gs1_valid_ean13(ean13: str) -> bool:
    if len(ean13) != 13 or not ean13.isdigit():
        return False
    digits = [int(d) for d in ean13]
    total = sum(d * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits[:12]))
    return digits[12] == (10 - (total % 10)) % 10


def shufersal_sku_candidates(code: str) -> list[str]:
    """
    Generate ordered Shufersal Online SKU & barcode candidates for a Branch 90 ItemCode.
    Handles Israeli 729000xxxxxxx barcodes (which Shufersal Online stores without '729000' + leading zeros).
    """
    clean = str(code or "").strip()
    if not clean:
        return []
    out: list[str] = []

    def _add(val: str) -> None:
        if val and val not in out:
            out.append(val)

    _add(clean)
    stripped = clean.lstrip("0")
    _add(stripped)

    if len(clean) == 13 and clean.isdigit():
        if clean.startswith("729000"):
            _add(clean[6:].lstrip("0"))
            _add(clean[6:])
        elif clean.startswith("72900"):
            _add(clean[5:].lstrip("0"))
    elif clean.isdigit() and len(clean) <= 7:
        padded_ean = "729000" + clean.zfill(7)
        if gs1_valid_ean13(padded_ean):
            _add(padded_ean)

    return out


PRODUCT_LINE_FALLBACKS: list[tuple[list[str], str]] = [
    (["מילקי"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/OUB48_L_P_7290104726712_1.png"),
    (["דני"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/ZSO46_L_P_72993637_1.png"),
    (["דנונה", "פרו"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/ZTY60_L_P_7290119374953_1.png"),
    (["דנונה"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/EZL22_L_P_408316_1.png"),
    (["מולר"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/AFH40_L_P_7290114313360_1.png"),
    (["יופלה"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/IJX44_L_P_7290110329136_1.png"),
    (["אקטימל"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/IPH56_L_P_7290119380916_1.png"),
    (["קוטג"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/YVA46_L_P_7290116931241_1.png"),
    (["גבינה", "לבנה"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/SGG26_L_P_48185_1.png"),
    (["גבינה", "צהובה"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/NPS26_L_P_4122683_1.png"),
    (["עמק"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/NPS26_L_P_4122683_1.png"),
    (["אלפרו"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/QFA60_L_P_5411188127697_1.png"),
    (["קוקה", "קולה"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/EFZ40_L_P_7290110115418_1.png"),
    (["נביעות"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/DKI44_L_P_7290110114855_1.png"),
    (["מי", "עדן"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/DKI44_L_P_7290110114855_1.png"),
    (["במבה"], "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/AIZ46_L_P_7290118426240_1.png"),
]


def _norm_simple(text: str) -> str:
    if not text:
        return ""
    t = text.lower()
    for abbr, full in XML_ABBREV_MAP:
        t = t.replace(abbr, full)
    t = t.replace('"', "").replace("״", "").replace("'", "").replace("׳", "")
    # Split Hebrew<->Latin, %<->letter, and letter<->digit boundaries + POS dots
    t = re.sub(r"(%)([\u0590-\u05ffa-z])", r"\1 \2", t)
    t = re.sub(r"([\u0590-\u05ff])([a-z])", r"\1 \2", t)
    t = re.sub(r"([a-z])([\u0590-\u05ff])", r"\1 \2", t)
    t = re.sub(r"([\u0590-\u05ffa-z])(\d)", r"\1 \2", t)
    t = re.sub(r"(\d)([\u0590-\u05ffa-z])", r"\1 \2", t)
    t = re.sub(r"\.(?!\d)|(?<!\d)\.", " ", t)
    # Strip POS weight/volume tokens (but keep fat percentages like 3%, 5%)
    t = re.sub(r"\b\d+(?:\.\d+)?\s*(?:גרם|גר|ג|מל|מ|ליטר|ל|קג|יח)\b", " ", t)
    t = re.sub(r"[^\u0590-\u05ffa-z0-9% ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_NORM_STAPLE_IMAGES: dict[str, str] = {_norm_simple(k): v for k, v in STAPLE_EXACT_IMAGES.items()}

# Pre-index SEED_PRODUCTS for ultra-fast fuzzy product name fallback
_SEED_NAME_INDEX: list[tuple[set[str], str, str, str]] = []
for _sp in SEED_PRODUCTS:
    _full = _norm_simple(f"{_sp.get('name', '')} {_sp.get('manufacturer', '')}")
    _name_only = _norm_simple(_sp.get("name", ""))
    _toks = {w for w in _full.split(" ") if len(w) >= 2}
    if _toks and _sp.get("image_url"):
        _SEED_NAME_INDEX.append((_toks, _name_only, _full, _sp["image_url"]))


def _ensure_db_cache_loaded() -> None:
    global _LOADED_FROM_DB
    if _LOADED_FROM_DB:
        return
    with _CACHE_LOCK:
        if _LOADED_FROM_DB:
            return
        _LOADED_FROM_DB = True
        try:
            with sqlite3.connect(SQLITE_DB_PATH, timeout=8) as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS kv_store (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                row = conn.execute("SELECT value FROM kv_store WHERE key = 'shufersal_image_cache'").fetchone()
                if row and row[0]:
                    parsed = json.loads(row[0])
                    if isinstance(parsed, dict):
                        _DYNAMIC_SKU_CACHE.update({str(k): str(v) for k, v in parsed.items() if v})
        except Exception:
            pass


def _persist_db_cache() -> None:
    try:
        with _CACHE_LOCK:
            snapshot = dict(_DYNAMIC_SKU_CACHE)
        serialized = json.dumps(snapshot, ensure_ascii=False)
        with sqlite3.connect(SQLITE_DB_PATH, timeout=8) as conn:
            conn.execute(
                """
                INSERT INTO kv_store (key, value, updated_at)
                VALUES ('shufersal_image_cache', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (serialized, now_ist_str()),
            )
            conn.commit()
    except Exception:
        pass


def render_inline_svg_illustration(emoji: str = "🛒", title: str = "", size_px: int = 108) -> str:
    """
    Pure single-line inline <svg> markup (100% allowed by Streamlit DOMPurify —
    unlike `data:image/svg+xml;base64,...` which DOMPurify strips!).
    """
    safe_emoji = html.escape((emoji or "🛒")[:2])
    short_lbl = html.escape(re.sub(r"\s+", " ", (title or "").strip())[:15])
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size_px}" height="{size_px}" viewBox="0 0 160 160" style="display:block;margin:0 auto;">'
        f'<circle cx="80" cy="72" r="52" fill="#ffffff" stroke="#bfdbfe" stroke-width="2"/>'
        f'<text x="80" y="76" font-size="44" text-anchor="middle" dominant-baseline="central">{safe_emoji}</text>'
        f'<text x="80" y="144" font-family="Heebo, sans-serif" font-size="12" font-weight="700" fill="#1e3a8a" text-anchor="middle">{short_lbl}</text>'
        f"</svg>"
    )


TRUSTED_IMAGE_HOSTS: tuple[str, ...] = (
    "res.cloudinary.com",
    "media.shufersal.co.il",
    "images.openfoodfacts.org",
    "static.openfoodfacts.org",
)


def is_trusted_image_url(url: str) -> bool:
    if not url or not url.startswith("https://"):
        return False
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        return any(host == h or host.endswith(f".{h}") for h in TRUSTED_IMAGE_HOSTS)
    except Exception:
        return False


def render_product_visual_html(
    img_url: str,
    alt_text: str,
    emoji: str = "🛒",
    brand_or_label: str = "",
    max_h: int = 114,
) -> str:
    """
    Return guaranteed-safe, single-line HTML for an image stage:
    - If `img_url` is a verified trusted HTTPS URL, renders `<img>` cleanly.
    - Otherwise renders a crisp inline `<svg>` badge (never base64 text, never untrusted external URL).
    """
    if is_trusted_image_url(img_url):
        safe_u = html.escape(img_url, quote=True)
        safe_alt = html.escape(alt_text or emoji, quote=True)
        return f'<img src="{safe_u}" alt="{safe_alt}" loading="lazy" style="max-height:{max_h}px;max-width:90%;object-fit:contain;" />'
    return render_inline_svg_illustration(emoji=emoji, title=brand_or_label or alt_text, size_px=min(max_h, 108))


def lookup_exact_code_image(code: str) -> str | None:
    """Instant O(1) lookup by barcode/SKU in dynamic cache + pre-seeded Shufersal dictionary."""
    if not code:
        return None
    _ensure_db_cache_loaded()
    for cand in shufersal_sku_candidates(code):
        if cand in _DYNAMIC_SKU_CACHE:
            return _DYNAMIC_SKU_CACHE[cand]
        if cand in SEED_IMAGE_BY_CODE:
            return SEED_IMAGE_BY_CODE[cand]
    return None


_HEB_FINAL_MAP: dict[str, str] = {"כ": "ך", "מ": "ם", "נ": "ן", "פ": "ף", "צ": "ץ"}


def _stem_final_heb(stem: str) -> str:
    if stem and stem[-1] in _HEB_FINAL_MAP:
        return stem[:-1] + _HEB_FINAL_MAP[stem[-1]]
    return stem


def lookup_fuzzy_seed_image(name: str, manufacturer: str = "", staple_alias: str = "") -> str | None:
    """Fast local fallback matching product name & brand against the 640+ pre-seeded Shufersal products."""
    for candidate_name in (staple_alias, name):
        cn = _norm_simple(candidate_name)
        if cn and cn in _NORM_STAPLE_IMAGES:
            return _NORM_STAPLE_IMAGES[cn]

    q_name = _norm_simple(name) or _norm_simple(staple_alias)
    if not q_name:
        return None
    # Ignore composite multi-brand labels (e.g. 'ברמן / לחם הארץ') so they don't pollute token scoring
    clean_mfg = "" if "/" in (manufacturer or "") else manufacturer
    norm_q = _norm_simple(f"{name} {clean_mfg} {staple_alias}")
    pack_words = {"מארז", "שישיית", "שישיה", "רביעיית", "זוג", "יחידת"}
    q_parts = [w for w in q_name.split(" ") if len(w) >= 2 and w not in ("בטעם", "טעם", "ללא", "סוכר") and w not in pack_words]
    if not q_parts:
        return None
    head = q_parts[0]
    head_stems = {head}
    if len(head) >= 5 and (head.endswith("ים") or head.endswith("ות")):
        raw_st = head[:-2]
        head_stems.add(raw_st)
        head_stems.add(_stem_final_heb(raw_st))
    q_set = set(norm_q.split(" ")) - {"", "בטעם", "טעם"}

    dairy_cup_words = {"יוגורט", "מעדן", "מילקי", "דני", "דנונה", "מולר", "יופלה", "גמדים", "אקטימל"}
    q_is_dairy_cup = bool(q_set & dairy_cup_words)
    signature_brands = (
        "אוראו", "לוטוס", "מילקה", "קינדר", "נוטלה", "לואקר", "פתיבר", "ערגליות", "קרמבו",
        "ביסלי", "במבה", "דוריטוס", "תפוציפס", "ציטוס", "מילקי", "מקופלת",
        "רד", "בול", "מונסטר", "לינדט", "פפה", "פרה", "עלית", "זוגלובק", "יחיעם",
        "סימפוניה", "נפוליאון", "לאבנה", "חלומי", "בולגרית", "גבע", "כנען",
        "סודה", "קפוצינו", "נטול", "טסטרס", "טודיי", "פנגיאה", "מרקש",
    )

    best_score = 0.0
    best_url: str | None = None
    for s_toks, s_name, s_full, url in _SEED_NAME_INDEX:
        # Single-word queries (e.g. 'לימון') may only match exact single-word seed items
        if len(q_parts) == 1 and s_name != q_name:
            continue

        s_name_parts = [w for w in s_name.split(" ") if w and not w.isdigit() and w not in pack_words]
        s_head = s_name_parts[0] if s_name_parts else ""
        if s_head not in head_stems:
            continue

        if any(sig in s_toks and sig not in q_set for sig in signature_brands):
            continue

        # Block cross-category collisions (e.g. fresh lemon -> lemon yogurt, cookies -> yogurt, bread -> pita)
        if (s_toks & dairy_cup_words) and not q_is_dairy_cup:
            continue
        if q_is_dairy_cup and not (s_toks & dairy_cup_words):
            continue
        if ("שקדים" in q_set or "שקד" in q_set) and not ({"שקדים", "שקד"} & s_toks):
            continue
        if "סויה" in s_toks and "סויה" not in q_set:
            continue
        if "שיבולת" in s_toks and "שיבולת" not in q_set:
            continue
        if head == "לחם" and ({"פיתות", "פיתה", "לחמניות", "לחמניה"} & s_toks):
            continue
        if "חלבון" in s_toks and not ({"חלבון", "פרו", "pro", "פרוטאין"} & q_set):
            continue
        if head == "שוקולד" and not ({"עוגיות", "ביסקוויט", "אוראו", "לוטוס"} & q_set) and (
            {"אוראו", "לוטוס", "עוגיות", "ביסקוויט"} & s_toks
        ):
            continue
        if ({"ציפס", "חטיף", "מיץ", "נקטר", "סירופ", "במלח", "חמוץ"} & q_set) and not (
            {"ציפס", "חטיף", "מיץ", "נקטר", "סירופ", "במלח", "חמוץ", "במבה", "ביסלי", "תפוציפס"} & s_toks
        ):
            continue

        overlap = len(q_set & s_toks)
        if overlap == 0:
            continue
        score = overlap / max(1, len(q_parts))
        if s_head in head_stems:
            score += 0.18
        if q_name in s_full or s_name in norm_q:
            score += 0.25
        if score > best_score:
            best_score = score
            best_url = url

    if best_score >= 0.78 and best_url:
        return best_url

    # Product-line fallback (only when actual product line matches, never cross-category!)
    all_words = set(norm_q.split(" "))
    for req_tokens, line_url in PRODUCT_LINE_FALLBACKS:
        if all(rt in all_words for rt in req_tokens):
            if req_tokens[0] in ("מילקי", "דני", "דנונה", "מולר", "יופלה", "אקטימל") and (
                {"משקה", "קייק", "עוגה"} & all_words
            ):
                continue
            return line_url

    return None


def get_product_image_fast(
    code: str = "",
    name: str = "",
    manufacturer: str = "",
    emoji: str = "🛒",
    staple_alias: str = "",
) -> tuple[str, bool]:
    """
    Zero-latency image getter returning `(https_url_or_empty, is_real_photo)`.
    Never returns `data:image/svg+xml` so DOMPurify never strips or mangles it!
    """
    _ = emoji
    if staple_alias:
        sa_norm = _norm_simple(staple_alias)
        if sa_norm and sa_norm in _NORM_STAPLE_IMAGES:
            return _NORM_STAPLE_IMAGES[sa_norm], True

    exact = lookup_exact_code_image(code)
    if exact:
        return exact, True

    fuzzy = lookup_fuzzy_seed_image(name, manufacturer, staple_alias=staple_alias)
    if fuzzy:
        return fuzzy, True

    return "", False


def _ssl_context() -> ssl.SSLContext | None:
    try:
        return ssl.create_default_context()
    except Exception:
        return None


def _http_get_text(url: str, timeout: float = 3.2) -> str:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "he-IL,he;q=0.9,en-US;q=0.8",
    }
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        return resp.read(4 * 1024 * 1024).decode("utf-8", errors="replace")


def extract_shufersal_images_from_html(html_text: str) -> dict[str, str]:
    """
    Parse any Shufersal Online search response HTML and return `{sku_and_ean13: cloudinary_url}`
    for all product cards found on the page.
    """
    discovered: dict[str, str] = {}
    for match in SHUFERSAL_IMG_RE.finditer(html_text):
        url = match.group(1).rstrip("\\")
        sku_m = SKU_FROM_URL_RE.search(url)
        if not sku_m:
            continue
        sku = sku_m.group(1)
        if sku not in discovered or ("products_large" in url and "products_large" not in discovered[sku]):
            for cand in shufersal_sku_candidates(sku):
                discovered[cand] = url
    return discovered


def harvest_shufersal_search_query(query_text: str, timeout: float = 3.5) -> int:
    """
    Fetch 1 Shufersal Online search page (`?text=<query>`) and cache all ~30-40 product images at once!
    """
    q = (query_text or "").strip()
    if not q:
        return 0
    _ensure_db_cache_loaded()
    with _CACHE_LOCK:
        if q in _HARVESTED_QUERIES:
            return 0
        _HARVESTED_QUERIES.add(q)

    encoded = urllib.parse.quote(q)
    url = f"https://www.shufersal.co.il/online/he/search?text={encoded}"
    try:
        html_text = _http_get_text(url, timeout=timeout)
    except Exception:
        return 0

    found = extract_shufersal_images_from_html(html_text)
    if not found:
        return 0

    added = 0
    with _CACHE_LOCK:
        for k, img_url in found.items():
            if k not in _DYNAMIC_SKU_CACHE:
                added += 1
            _DYNAMIC_SKU_CACHE[k] = img_url
    if added > 0:
        _persist_db_cache()
    return added


def _resolve_single_sku_network(code: str, timeout: float = 3.0) -> tuple[str, str | None]:
    """Query Shufersal Online by exact SKU candidate, falling back to OpenFoodFacts."""
    cands = shufersal_sku_candidates(code)
    if not cands:
        return code, None

    search_sku = next((c for c in cands if len(c) < 13), cands[0])
    try:
        shuf_url = f"https://www.shufersal.co.il/online/he/search?text={urllib.parse.quote(search_sku)}"
        html_text = _http_get_text(shuf_url, timeout=timeout)
        found = extract_shufersal_images_from_html(html_text)
        for c in cands:
            if c in found:
                return code, found[c]
    except Exception:
        pass

    ean = next((c for c in cands if len(c) == 13 and c.isdigit()), "")
    if ean:
        try:
            off_url = f"https://world.openfoodfacts.org/api/v2/product/{ean}?fields=image_front_small_url,image_url"
            raw_json = _http_get_text(off_url, timeout=2.5)
            payload = json.loads(raw_json)
            prod = payload.get("product") or {}
            img = prod.get("image_front_small_url") or prod.get("image_url")
            if img and str(img).startswith("https://"):
                return code, str(img)
        except Exception:
            pass

    return code, None


def resolve_images_for_items(
    items: list[dict[str, Any]],
    context_query: str = "",
    max_network_skus: int = 10,
) -> dict[str, str]:
    """
    Resolve real product photos for a list of Branch 90 items concurrently.
    """
    _ensure_db_cache_loaded()
    result: dict[str, str] = {}
    missing_codes: list[str] = []
    now = time.monotonic()

    for it in items:
        code = str(it.get("code") or it.get("shufersal_code") or "").strip()
        if not code:
            continue
        exact = lookup_exact_code_image(code)
        if exact:
            result[code] = exact
        else:
            neg_ts = _NEGATIVE_SKU_TS.get(code, 0.0)
            if (now - neg_ts) > NEGATIVE_TTL_SEC and code not in missing_codes:
                missing_codes.append(code)

    if missing_codes and context_query:
        harvest_shufersal_search_query(context_query, timeout=3.2)
        still_missing: list[str] = []
        for code in missing_codes:
            exact = lookup_exact_code_image(code)
            if exact:
                result[code] = exact
            else:
                still_missing.append(code)
        missing_codes = still_missing

    batch = missing_codes[:max_network_skus]
    if batch:
        newly_saved = False
        with ThreadPoolExecutor(max_workers=min(6, len(batch))) as pool:
            futs = {pool.submit(_resolve_single_sku_network, c): c for c in batch}
            for fut in as_completed(futs):
                code, img_url = fut.result()
                if img_url:
                    result[code] = img_url
                    with _CACHE_LOCK:
                        for cand in shufersal_sku_candidates(code):
                            _DYNAMIC_SKU_CACHE[cand] = img_url
                    newly_saved = True
                else:
                    with _CACHE_LOCK:
                        _NEGATIVE_SKU_TS[code] = time.monotonic()
        if newly_saved:
            _persist_db_cache()

    return result
