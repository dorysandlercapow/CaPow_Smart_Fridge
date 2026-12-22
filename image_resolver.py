"""
Hybrid Real Product Image Resolver for CaPow Smart Fridge v3.0.

Combines:
  1. Pre-seeded 500+ real Shufersal Online Cloudinary product images (`shufersal_images_seed.py`)
     with 100% deterministic 13-digit GS1 <-> Shufersal SKU mapping.
  2. Persistent SQLite cache (`kv_store` key `shufersal_image_cache`) so resolved URLs survive restarts.
  3. Live concurrent Shufersal Online SSR search resolver (`ThreadPoolExecutor(max_workers=6)`)
     supporting both 1-shot category/brand page harvesting (30+ SKUs per request) and exact SKU lookup,
     plus OpenFoodFacts barcode fallback.
  4. Crisp category-themed inline SVG data-URI fallback + `onerror` guard so zero broken images ever render.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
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

# Curated hero product photos from Shufersal Online for visual category cards & staple quick-picks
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


def _norm_simple(text: str) -> str:
    if not text:
        return ""
    t = text.lower().replace('"', "").replace("״", "").replace("'", "").replace("׳", "")
    t = re.sub(r"[^\u0590-\u05ffa-z0-9% ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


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


def build_svg_placeholder_data_uri(emoji: str = "🛒", title: str = "", accent: str = "#4364F7") -> str:
    """Crisp, modern glass-card SVG data URI so no broken image icon can ever appear."""
    safe_emoji = (emoji or "🛒")[:2]
    short_lbl = re.sub(r"[<>\"'&]", "", (title or "").strip())[:18]
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="240" height="240" viewBox="0 0 240 240">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#f0f6ff"/>
      <stop offset="100%" stop-color="#dbeafe"/>
    </linearGradient>
    <radialGradient id="glow" cx="50%" cy="42%" r="48%">
      <stop offset="0%" stop-color="#ffffff" stop-opacity="0.95"/>
      <stop offset="100%" stop-color="#ffffff" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="240" height="240" rx="28" fill="url(#bg)"/>
  <circle cx="120" cy="102" r="78" fill="url(#glow)"/>
  <circle cx="120" cy="102" r="54" fill="#ffffff" stroke="{accent}" stroke-opacity="0.18" stroke-width="2"/>
  <text x="120" y="120" font-size="56" text-anchor="middle" dominant-baseline="central">{safe_emoji}</text>
  <text x="120" y="192" font-family="Heebo, Arial, sans-serif" font-size="14" font-weight="700" fill="#1e3a8a" text-anchor="middle">{short_lbl}</text>
</svg>"""
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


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


STAPLE_EXACT_IMAGES: dict[str, str] = {
    "חלב רגיל 3%": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/FBI28_L_P_56845_1.png",
    "חלב דל שומן 1%": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/HOX24_L_P_40974_1.png",
    "חלב שיבולת שועל אלפרו": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/QFA60_L_P_5411188127697_1.png",
    "חלב סויה תנובה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/PNS58_L_P_7290119385607_1.png",
    "מים מינרלים שישייה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/DKI44_L_P_7290110114855_1.png",
    "סודה קרה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/EFI32_L_P_7290110115401_1.png",
    "קפה שחור עלית": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/SLI52_L_P_7296073134541_1.png",
    "לחם מחיטה מלאה": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/QDG24_L_P_574035_1.png",
    "לחם לבן פרוס": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/QZY42_L_P_7290018500361_1.png",
    "פיתות טריות": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/ODR42_L_P_4685478_1.png",
    "פסטרמה חזה הודו": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/OTX32_L_P_6742292_1.png",
    "כרוב סגול": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/WRU54_L_P_7290106577541_1.png",
    "מיונז": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/INC54_L_P_7296073725411_1.png",
    "ממרח פלפלים": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/WSZ58_L_P_7290106577572_1.png",
    "מלפפונים במלח": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/VFJ38_L_P_9136982_1.png",
    "בננות": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/WWC30_L_P_965253_1.png",
    "נייר סופג": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/GCC60_L_P_7290111346989_1.png",
    "סבון כלים": "https://res.cloudinary.com/shufersal/image/upload/f_auto,q_auto/v1551800922/prod/product_images/products_large/QYC50_L_P_4084500853553_1.png",
}
_NORM_STAPLE_IMAGES: dict[str, str] = {_norm_simple(k): v for k, v in STAPLE_EXACT_IMAGES.items()}


def lookup_fuzzy_seed_image(name: str, manufacturer: str = "") -> str | None:
    """Fast local fallback matching product name & brand against the 500+ pre-seeded Shufersal products."""
    q_name = _norm_simple(name)
    if not q_name:
        return None
    if q_name in _NORM_STAPLE_IMAGES:
        return _NORM_STAPLE_IMAGES[q_name]
    norm_q = _norm_simple(f"{name} {manufacturer}")
    q_parts = [w for w in q_name.split(" ") if len(w) >= 2]
    if not q_parts:
        return None
    head = q_parts[0]
    q_set = set(_norm_simple(norm_q).split(" ")) - {""}

    best_score = 0.0
    best_url: str | None = None
    for s_toks, s_name, s_full, url in _SEED_NAME_INDEX:
        # Require primary noun overlap to prevent cross-category false matches
        if head not in s_toks and not any(t.startswith(head) or head.startswith(t) for t in s_toks if len(t) >= 3):
            continue
        overlap = len(q_set & s_toks)
        if overlap == 0:
            continue
        score = overlap / max(1, len(q_parts))
        if q_name in s_full or s_name in norm_q:
            score += 0.35
        if score > best_score:
            best_score = score
            best_url = url

    return best_url if best_score >= 0.72 else None


def get_product_image_fast(
    code: str = "",
    name: str = "",
    manufacturer: str = "",
    emoji: str = "🛒",
) -> tuple[str, bool]:
    """
    Zero-latency image getter returning `(image_url_or_data_uri, is_real_photo)`.
    Never blocks on network I/O.
    """
    exact = lookup_exact_code_image(code)
    if exact:
        return exact, True

    fuzzy = lookup_fuzzy_seed_image(name, manufacturer)
    if fuzzy:
        return fuzzy, True

    return build_svg_placeholder_data_uri(emoji=emoji, title=name), False


def _ssl_context() -> ssl.SSLContext | None:
    try:
        return ssl._create_unverified_context()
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
        return resp.read().decode("utf-8", errors="replace")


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
    Returns count of newly cached SKU entries.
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

    # Prefer short SKU when available for 729000 items, else full code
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

    # Fallback: OpenFoodFacts API for 13-digit EAN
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
    1. Checks pre-seeded + SQLite cache immediately.
    2. Optionally runs 1 batch `context_query` harvest on Shufersal Online (30+ SKUs in 1 call).
    3. Concurrently resolves up to `max_network_skus` still-missing barcodes via ThreadPoolExecutor(max_workers=6).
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

    # Step 2: If there are missing codes and we have a category/brand query, harvest 1 search page first!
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

    # Step 3: Resolve remaining individual SKUs concurrently (bounded for snappy UI)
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
