"""
Smart Matching, Cart Pricing, Aisle Routing & Restock Insights Engine
for CaPow Smart Fridge + Shufersal HaEnergia 77 (Branch 90).
"""

from __future__ import annotations

import datetime
import io
import re
from typing import Any

# Domain synonym & brand expansion map tailored to Israeli supermarket XML naming
SYNONYM_EXPANSIONS: dict[str, list[str]] = {
    "חלב רגיל 3%": ["חלב תנובה 3%", "חלב טרי 3%", "חלב 3% קרטון"],
    "חלב דל שומן 1%": ["חלב תנובה 1%", "חלב טרי 1%", "חלב 1% קרטון"],
    "חלב שיבולת שועל": ["משקה שיבולת שועל", "אלפרו שיבולת שועל", "אלטרנטיב שיבולת שועל"],
    "חלב שיבולת שועל אלפרו": ["משקה שיבולת שועל אלפרו", "אלפרו שיבולת שועל"],
    "חלב סויה תנובה": ["משקה סויה תנובה", "אלטרנטיב סויה"],
    "קוטג' 5%": ["קוטג 5%", "קוטג תנובה 5%"],
    "גבינה לבנה 5%": ["גבינה לבנה 5% תנובה", "סקי 5%"],
    "גבינה צהובה עמק": ["עמק פרוס", "גבינת עמק", "גבינה צהובה עמק 28%"],
    "קולה זירו": ["קוקה קולה זירו", "קוקה-קולה זירו", "coca cola zero"],
    "פחית קוקה קולה": ["פחית קוקה קולה", "קוקה קולה פחית 330"],
    "ספרייט זירו": ["ספרייט זירו", "ספרייט ללא סוכר", "sprite zero"],
    "מים מינרלים (שישייה)": ["מי עדן", "נביעות", "עין גדי", "מים מינרליים שישיה", "מים מינרלים 1.5"],
    "מים מינרלים": ["מי עדן", "נביעות", "מים מינרליים"],
    "סודה קרה": ["סודה שוופס", "סודה קינלי", "מי סודה"],
    "יוגורט פרו": ["יוגורט פרו", "דנונה פרו", "דנונה pro", "יוגורט pro"],
    "יוגורט מולר": ["מולר", "יוגורט מולר"],
    "נס קפה טסטרס צ'ויס": ["טסטרס צויס", "טסטר צויס", "קפה נמס טסטרס"],
    "קפה שחור עלית": ["קפה טורקי עלית", "קפה שחור עלית"],
    "קפסולות קפה": ["קפסולות קפה", "קפסולות נספרסו", "קפסולות עלית", "קפסולות שופרסל"],
    "פסטרמה חזה הודו": ["פסטרמה הודו", "פסטרמה של פעם", "פסטרמה בדבש"],
    "ממרח פלפלים": ["ממרח פלפלים", "אריסה", "ממרח פלפל קלוי"],
    "ממרח עלהלחם פלפלים": ["ממרח פלפלים", "אריסה"],
    "מלפפונים במלח": ["מלפפונים במלח", "מלפפון חמוץ במלח"],
    "במבה אסם": ["חטיף בוטנים במבה", "במבה אסם"],
    "שוקולד פרה": ["שוקולד חלב פרה", "שוקולד פרה עלית"],
}

# Conflicting words so e.g. "חלב 3%" never matches "שוקולד חלב" or "עוגיות חלב"
CONFLICT_GUARDS: dict[str, set[str]] = {
    "חלב": {"שוקולד", "עוגיות", "ופל", "וופל", "סבון", "קרם", "גלידה", "חטיף", "סוכריות", "ביسكוויט"},
    "לחם": {"שוקולד", "ממרח", "פירורי", "סכין"},
    "מים": {"מגבונים", "סבון", "מרכך", "קוקוס", "ורדים", "טוניק", "מלוחים"},
    "קפה": {"עוגת", "גלידה", "שוקולד", "וופל", "ופל"},
}

STOPWORDS = {"של", "עם", "ללא", "רגיל", "טרי", "טריות", "קרה", "יח", "יחידות"}

AISLE_RULES: list[tuple[str, list[str]]] = [
    ("🧊 מקרר חלב, ביצים ותחליפים", ["חלב", "קוטג", "גבינ", "יוגורט", "מעדן", "חמאה", "שמנת", "סויה", "שיבולת שועל", "אלפרו", "ביצים", "לאבנה"]),
    ("🥩 מעדנייה, סלטים ומצוננים", ["פסטרמ", "סלמי", "קבנוס", "נקניק", "חומוס", "טחינה", "חציל", "כרוב", "סלט", "ממרח", "מלפפונים במלח", "זיתים"]),
    ("🥬 ירקות ופירות טריים", ["עגבני", "מלפפון", "בננ", "תפוח", "לימון", "גזר", "פלפל ירוק", "פלפל אדום", "אבוקדו", "בצל", "חסה"]),
    ("🍞 מאפייה ולחמים", ["לחם", "פיתות", "פיתה", "לחמני", "חלה", "פריכיות", "קרקר"]),
    ("🥤 משקאות קלים ומים", ["קולה", "ספרייט", "מים", "סודה", "מיץ", "פיוז", "זירו", "פחית", "משקה אנרגיה", "אקסל"]),
    ("☕ קפה, תה ומזווה", ["קפה", "נס קפה", "קפסולות", "תה", "סוכר", "מלח", "שמן", "מיונז", "קטשופ", "טונה"]),
    ("🥨 נשנושים, חטיפים ומתוקים", ["במבה", "ביסלי", "תפוצ", "שוקולד", "עוגי", "חטיף", "ופל", "וופל", "בייגלה", "אגוז", "שקדים"]),
    ("🧻 נייר, כלים וניקיון", ["נייר", "מגבונ", "סבון", "אקונומיק", "כוסות", "צלחות", "סכום", "שקיות אשפה"]),
]


def normalize_hebrew(text: str) -> str:
    if not text:
        return ""
    # Remove emojis and special symbols, keep Hebrew, Latin, digits, % and .
    t = text.lower()
    t = t.replace("״", "").replace('"', "").replace("׳", "").replace("'", "")
    t = t.replace("-", " ").replace("_", " ").replace("/", " ")
    # Normalize Arabic/mixed typo in legacy catalog ("זيرو" -> "זירו")
    t = t.replace("זيرو", "זירו")
    t = re.sub(r"[^\u0590-\u05ffa-z0-9%. ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def tokenize(text: str) -> list[str]:
    norm = normalize_hebrew(text)
    return [tok for tok in norm.split(" ") if tok and tok not in STOPWORDS and len(tok) >= 1]


def classify_aisle(item_name: str) -> str:
    norm = normalize_hebrew(item_name)
    for aisle_label, keywords in AISLE_RULES:
        if any(kw in norm for kw in keywords):
            return aisle_label
    return "🛒 מוצרים נוספים"


def build_search_index(catalog_data: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Pre-tokenize Shufersal branch items for sub-millisecond matching."""
    if not catalog_data or not catalog_data.get("items"):
        return []
    indexed: list[dict[str, Any]] = []
    for item in catalog_data["items"]:
        full_text = f"{item.get('name', '')} {item.get('manufacturer', '')} {item.get('description', '')}"
        norm = normalize_hebrew(full_text)
        name_norm = normalize_hebrew(item.get("name", ""))
        tokens = set(tokenize(full_text))
        indexed.append(
            {
                "item": item,
                "norm": norm,
                "name_norm": name_norm,
                "tokens": tokens,
            }
        )
    return indexed


def _token_matches_target(q_tok: str, target_tokens: set[str], target_norm: str) -> float:
    if q_tok in target_tokens:
        return 1.0
    # Handle Hebrew plural / construct forms (e.g., מלפפונים <-> מלפפון, עגבניות <-> עגבניה)
    stems = [q_tok]
    if len(q_tok) >= 5 and q_tok.endswith("ים"):
        stems.append(q_tok[:-2])
    elif len(q_tok) >= 5 and q_tok.endswith("ות"):
        stems.append(q_tok[:-2])
        stems.append(q_tok[:-2] + "ה")

    for st_tok in stems:
        if len(st_tok) >= 3:
            for t_tok in target_tokens:
                if t_tok == st_tok or (len(t_tok) >= 3 and (t_tok.startswith(st_tok) or st_tok.startswith(t_tok))):
                    return 0.85
            if st_tok in target_norm:
                return 0.7
    return 0.0


def match_product_in_branch(
    query_name: str,
    indexed_catalog: list[dict[str, Any]],
    shufersal_code: str = "",
) -> dict[str, Any]:
    """
    Match an office shopping item or catalog product against Shufersal HaEnergia 77's
    live catalog. Returns `in_stock`, `best_match`, `alternatives`, and `confidence`.
    """
    if not indexed_catalog:
        return {
            "synced": False,
            "in_stock": None,
            "confidence": 0.0,
            "best_match": None,
            "alternatives": [],
        }

    # Exact barcode match if the item was added directly from Shufersal search
    if shufersal_code:
        for entry in indexed_catalog:
            if entry["item"].get("code") == shufersal_code:
                return {
                    "synced": True,
                    "in_stock": True,
                    "confidence": 1.0,
                    "best_match": entry["item"],
                    "alternatives": [],
                }

    clean_query = re.sub(r"\(.*?\)", "", query_name).strip()
    if not clean_query or "מוצר אחר" in clean_query or clean_query == "אחר":
        # If it was "מוצר אחר (טחינה הר ברכה)", match the note inside parentheses!
        paren_match = re.search(r"\((.+?)\)", query_name)
        if paren_match:
            clean_query = paren_match.group(1).strip()
        else:
            return {
                "synced": True,
                "in_stock": None,
                "confidence": 0.0,
                "best_match": None,
                "alternatives": [],
            }

    norm_q = normalize_hebrew(clean_query)
    candidate_phrases = [clean_query]
    for key, syns in SYNONYM_EXPANSIONS.items():
        if normalize_hebrew(key) == norm_q or normalize_hebrew(key) in norm_q:
            candidate_phrases.extend(syns)

    q_tokens_primary = tokenize(clean_query)
    if not q_tokens_primary:
        return {
            "synced": True,
            "in_stock": False,
            "confidence": 0.0,
            "best_match": None,
            "alternatives": [],
        }

    head_noun = q_tokens_primary[0]
    conflict_words = CONFLICT_GUARDS.get(head_noun, set()) - set(q_tokens_primary)

    scored: list[tuple[float, dict[str, Any]]] = []
    phrase_token_sets = [tokenize(p) for p in candidate_phrases if tokenize(p)]

    for entry in indexed_catalog:
        t_tokens = entry["tokens"]
        t_norm = entry["norm"]
        name_norm = entry["name_norm"]
        item = entry["item"]

        # Conflict guard: skip e.g. "שוקולד חלב" when searching "חלב 3%"
        if conflict_words and any(cw in t_tokens for cw in conflict_words):
            continue

        best_phrase_score = 0.0
        for p_tokens in phrase_token_sets:
            if not p_tokens:
                continue
            matched_weight = 0.0
            total_weight = 0.0
            for idx, tok in enumerate(p_tokens):
                # Weight the primary noun and percentage/number specs higher
                w = 1.6 if idx == 0 else (1.3 if "%" in tok or tok.isdigit() else 1.0)
                total_weight += w
                matched_weight += w * _token_matches_target(tok, t_tokens, t_norm)

            ratio = matched_weight / total_weight if total_weight > 0 else 0.0
            # Bonus if item name starts with the primary noun
            if name_norm.startswith(p_tokens[0]):
                ratio += 0.12
            # Bonus for exact substring match
            p_joined = " ".join(p_tokens)
            if p_joined in t_norm:
                ratio += 0.18
            if ratio > best_phrase_score:
                best_phrase_score = ratio

        if best_phrase_score >= 0.45:
            # Slight preference for items with realistic retail price > 0 and active promos
            promo_bonus = 0.02 if item.get("promos") else 0.0
            scored.append((best_phrase_score + promo_bonus, item))

    scored.sort(key=lambda x: (-x[0], x[1].get("price", 9999)))

    if not scored:
        return {
            "synced": True,
            "in_stock": False,
            "confidence": 0.0,
            "best_match": None,
            "alternatives": [],
        }

    top_score, top_item = scored[0]
    in_stock = top_score >= 0.68

    # Pick diverse alternatives (different codes/names)
    alts: list[dict[str, Any]] = []
    seen_codes = {top_item.get("code")} if in_stock else set()
    for sc, cand in scored[:12]:
        if cand.get("code") in seen_codes:
            continue
        if sc >= 0.45:
            alts.append(cand)
            seen_codes.add(cand.get("code"))
        if len(alts) >= 3:
            break

    return {
        "synced": True,
        "in_stock": in_stock,
        "confidence": round(min(top_score, 1.0), 2),
        "best_match": top_item if in_stock else None,
        "alternatives": alts,
    }


def search_branch_products(
    query: str,
    indexed_catalog: list[dict[str, Any]],
    only_promos: bool = False,
    limit: int = 30,
) -> list[dict[str, Any]]:
    """Free-text search across all ~3,072 products in Shufersal HaEnergia 77."""
    if not indexed_catalog:
        return []

    q_tokens = tokenize(query)
    if not q_tokens:
        if only_promos:
            promo_items = [e["item"] for e in indexed_catalog if e["item"].get("promos")]
            return promo_items[:limit]
        return []

    matches: list[tuple[float, dict[str, Any]]] = []
    q_joined = " ".join(q_tokens)

    for entry in indexed_catalog:
        item = entry["item"]
        if only_promos and not item.get("promos"):
            continue

        t_tokens = entry["tokens"]
        t_norm = entry["norm"]

        score = 0.0
        matched_all = True
        for tok in q_tokens:
            m = _token_matches_target(tok, t_tokens, t_norm)
            if m == 0.0:
                matched_all = False
            score += m

        if not matched_all and len(q_tokens) > 1 and score < (len(q_tokens) * 0.65):
            continue
        if score == 0.0:
            continue

        if q_joined in t_norm:
            score += 0.5
        if entry["name_norm"].startswith(q_tokens[0]):
            score += 0.25

        matches.append((score, item))

    matches.sort(key=lambda x: (-x[0], x[1].get("price", 9999)))
    return [m[1] for m in matches[:limit]]


def compute_smart_insights(
    db_data: dict[str, Any],
) -> dict[str, Any]:
    """
    Generate smart restock suggestions and top office favorites based on
    purchase history and request frequency.
    """
    history: list[dict[str, Any]] = db_data.get("purchase_history", [])
    req_stats: dict[str, int] = db_data.get("request_stats", {})
    current_cart_names = {
        normalize_hebrew(i.get("base_name") or i.get("item", ""))
        for i in db_data.get("shopping_list", [])
        if isinstance(i, dict)
    }

    freq: dict[str, dict[str, Any]] = {}
    for name, count in req_stats.items():
        norm = normalize_hebrew(name)
        if not norm:
            continue
        freq[norm] = {"name": name, "count": int(count), "last_bought": ""}

    for rec in history:
        b_name = rec.get("base_name") or rec.get("item", "")
        norm = normalize_hebrew(b_name)
        if not norm:
            continue
        entry = freq.setdefault(norm, {"name": b_name, "count": 0, "last_bought": ""})
        entry["count"] = max(entry["count"], 1) + 1
        entry["last_bought"] = rec.get("bought_at", entry["last_bought"])
        if rec.get("emoji"):
            entry["emoji"] = rec["emoji"]

    top_favorites = sorted(freq.values(), key=lambda x: x["count"], reverse=True)[:6]

    # Suggest frequently bought staples that are NOT currently in the shopping list
    suggestions = [
        f for f in sorted(freq.values(), key=lambda x: x["count"], reverse=True)
        if normalize_hebrew(f["name"]) not in current_cart_names and f["count"] >= 2
    ][:5]

    return {
        "top_favorites": top_favorites,
        "restock_suggestions": suggestions,
        "total_completed_purchases": len(history),
    }


def format_whatsapp_summary(
    enriched_cart: list[dict[str, Any]],
    total_estimated: float,
    store_name: str,
) -> str:
    lines = [
        "⚡ *רשימת קניות — המקרר החכם של CaPow*",
        f"📍 סניף יעד: {store_name}",
        f"🗓️ הופק ב: {datetime.datetime.now().strftime('%d/%m/%Y %H:%M')}",
        "",
    ]
    by_aisle: dict[str, list[dict[str, Any]]] = {}
    for row in enriched_cart:
        by_aisle.setdefault(row["aisle"], []).append(row)

    for aisle, items in by_aisle.items():
        lines.append(f"*{aisle}:*")
        for r in items:
            urgent_prefix = "🚨 " if r.get("urgent") else "• "
            qty_txt = f" ×{r['qty']}" if r.get("qty", 1) > 1 else ""
            price_txt = f" (~₪{r['line_total']:.2f})" if r.get("unit_price") else ""
            stock_warn = " ⚠️ [לא נמצא בקטלוג הסניף]" if r.get("in_stock") is False else ""
            lines.append(f"{urgent_prefix}{r['item']}{qty_txt}{price_txt}{stock_warn}")
        lines.append("")

    if total_estimated > 0:
        lines.append(f"💰 *סה\"כ אומדן משוער בסניף: ₪{total_estimated:.2f}*")
    return "\n".join(lines)


def build_cart_excel_bytes(
    enriched_cart: list[dict[str, Any]],
    store_name: str,
) -> bytes:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "רשימת קניות CaPow"
    ws.sheet_view.rightToLeft = True

    headers = [
        "מחלקה בסופר",
        "מוצר מבוקש במשרד",
        "כמות",
        "דחוף",
        "קיים בשופרסל האנרגיה 77",
        "מוצר תואם בסניף",
        "ברקוד",
        "מחיר יחידה (₪)",
        "סה\"כ משוער (₪)",
        "מבצע פעיל בסניף",
    ]
    ws.append(headers)

    header_fill = PatternFill(start_color="0052D4", end_color="0052D4", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", name="Arial", size=11)
    for idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="right", vertical="center")

    for row in enriched_cart:
        stock_str = "כן" if row.get("in_stock") is True else ("לא נמצא בסניף" if row.get("in_stock") is False else "טרם סונכרן")
        ws.append(
            [
                row.get("aisle", ""),
                row.get("item", ""),
                row.get("qty", 1),
                "כן 🚨" if row.get("urgent") else "רגיל",
                stock_str,
                row.get("matched_name", ""),
                row.get("matched_code", ""),
                row.get("unit_price") or "",
                round(row["line_total"], 2) if row.get("line_total") else "",
                row.get("promo_text", ""),
            ]
        )

    ws.freeze_panes = "A2"
    widths = [24, 30, 8, 10, 20, 34, 16, 15, 15, 32]
    for idx, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
