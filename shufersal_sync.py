#!/usr/bin/env python3
"""
Shufersal Branch 90 (HaEnergia 77, Gav-Yam Beer Sheva) Catalog, Price & Promo Sync.

Fetches the official price-transparency feeds published by Shufersal at
https://prices.shufersal.co.il/ for Store 90 ("90 - אקספרס גב ים באר שבע", האנרגיה 77):
  - catID=2: PriceFull (full branch product catalog & prices)
  - catID=1: Prices (incremental updates published after PriceFull)
  - catID=4: PromoFull (active branch promotions & discounts)

Outputs:
  - data/shufersal_haenergia_90.json (fast structured index for Streamlit)
  - data/shufersal_haenergia_90.xlsx (formatted Hebrew RTL Excel workbook)
"""

from __future__ import annotations

import argparse
import datetime
import gzip
import html
import io
import json
import os
import re
import ssl
import sys
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from typing import Any
from zoneinfo import ZoneInfo

CHAIN_ID = "7290027600007"
DEFAULT_STORE_ID = 90
DEFAULT_STORE_NAME = "שופרסל אקספרס גב-ים באר שבע (האנרגיה 77)"
BASE_PORTAL_URL = "https://prices.shufersal.co.il/FileObject/UpdateCategory"
ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
JSON_OUTPUT_PATH = os.path.join(DATA_DIR, "shufersal_haenergia_90.json")
EXCEL_OUTPUT_PATH = os.path.join(DATA_DIR, "shufersal_haenergia_90.xlsx")


def _build_ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context()


def _http_get_bytes(url: str, timeout: int = 30) -> bytes:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "he-IL,he;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    ctx = _build_ssl_context()
    last_err: Exception | None = None
    for _attempt in range(2):
        try:
            req = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                return resp.read()
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"Failed fetching {url}: {last_err}") from last_err


def _extract_blob_links(category_html: str) -> list[dict[str, str]]:
    """
    Extract signed Azure blob download URLs and file names from Shufersal's
    UpdateCategory HTML table.
    """
    results: list[dict[str, str]] = []
    # Match <a href="https://pricesprodpublic.blob.core.windows.net/..." ...>
    href_pattern = re.compile(
        r'href=["\'](https?://pricesprodpublic\.blob\.core\.windows\.net/[^"\']+)["\']',
        re.IGNORECASE,
    )
    for match in href_pattern.finditer(category_html):
        raw_url = html.unescape(match.group(1)).strip()
        filename_match = re.search(r"/([^/?#]+?)\.(?:gz|xml|zip)(?:\?|$)", raw_url, re.IGNORECASE)
        filename = filename_match.group(1) if filename_match else raw_url
        ts_match = re.search(r"-(\d{8})-(\d{4,6})$", filename)
        sort_key = f"{ts_match.group(1)}{ts_match.group(2).ljust(6, '0')}" if ts_match else filename
        results.append({"url": raw_url, "filename": filename, "sort_key": sort_key})

    # Deduplicate preserving order, then sort newest-first
    deduped = {r["filename"]: r for r in results}
    return sorted(deduped.values(), key=lambda x: x["sort_key"], reverse=True)


MAX_XML_BYTES = 80 * 1024 * 1024  # 80 MB safety cap against decompression bombs


def _decompress_xml_bytes(raw: bytes) -> str:
    """Decompress .gz or .zip (or plain XML) with bounded memory cap and decode Hebrew encodings cleanly."""
    payload = raw
    if raw[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
            payload = gz.read(MAX_XML_BYTES + 1)
            if len(payload) > MAX_XML_BYTES:
                raise ValueError("Decompressed XML exceeds 80 MB safety limit.")
    elif raw[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = zf.namelist()
            if names:
                info = zf.getinfo(names[0])
                if info.file_size > MAX_XML_BYTES:
                    raise ValueError("ZIP XML member exceeds 80 MB safety limit.")
                payload = zf.read(names[0])

    for enc in ("utf-8-sig", "utf-8", "cp1255", "iso-8859-8", "utf-16"):
        try:
            return payload.decode(enc)
        except UnicodeDecodeError:
            continue
    return payload.decode("utf-8", errors="replace")


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].strip().lower()


def _child_map(elem: ET.Element) -> dict[str, str]:
    out: dict[str, str] = {}
    for child in elem:
        out[_local_tag(child.tag)] = (child.text or "").strip()
    return out


def parse_price_xml(xml_text: str) -> dict[str, dict[str, Any]]:
    """Parse Shufersal PriceFull / Price XML into a dict keyed by ItemCode."""
    root = ET.fromstring(xml_text)
    items_by_code: dict[str, dict[str, Any]] = {}

    for elem in root.iter():
        if _local_tag(elem.tag) != "item":
            continue
        fields = _child_map(elem)
        code = fields.get("itemcode", "").strip()
        name = fields.get("itemname", "").strip()
        if not code or not name:
            continue

        status = fields.get("itemstatus", "1").strip()
        if status == "0":
            # Item explicitly marked inactive
            items_by_code.pop(code, None)
            continue

        try:
            price = round(float(fields.get("itemprice", "0") or 0), 2)
        except ValueError:
            price = 0.0

        try:
            unit_price = round(float(fields.get("unitofmeasureprice", "0") or 0), 2)
        except ValueError:
            unit_price = 0.0

        manufacturer = (
            fields.get("manufacturename") or fields.get("manufacturername") or ""
        ).strip()
        if manufacturer in ("לא ידוע", "כללי", "NULL", "null"):
            manufacturer = ""

        desc = (
            fields.get("manufactureitemdescription") or fields.get("manufactureritemdescription") or ""
        ).strip()

        items_by_code[code] = {
            "code": code,
            "name": name,
            "manufacturer": manufacturer,
            "description": desc,
            "price": price,
            "unit_qty": fields.get("unitqty", "").strip(),
            "quantity": fields.get("quantity", "").strip(),
            "unit_of_measure": fields.get("unitofmeasure", "").strip(),
            "unit_price": unit_price,
            "is_weighted": fields.get("bisweighted", "0").strip() == "1",
            "qty_in_package": fields.get("qtyinpackage", "").strip(),
            "updated_at": fields.get("priceupdatedate", "").strip(),
        }

    return items_by_code


def parse_promo_xml(xml_text: str) -> dict[str, list[dict[str, Any]]]:
    """Parse Shufersal PromoFull XML and map active promotions by ItemCode."""
    root = ET.fromstring(xml_text)
    promos_by_code: dict[str, list[dict[str, Any]]] = {}

    for promo_elem in root.iter():
        if _local_tag(promo_elem.tag) != "promotion":
            continue

        fields = _child_map(promo_elem)
        desc = fields.get("promotiondescription", "").strip()
        if not desc:
            continue

        promo_id = fields.get("promotionid", "").strip()
        end_date = fields.get("promotionenddate", "").strip()
        min_qty = fields.get("minqty", "").strip()
        discounted_price_raw = fields.get("discountedprice", "").strip()
        discount_rate_raw = fields.get("discountrate", "").strip()

        discounted_price: float | None = None
        if discounted_price_raw:
            try:
                val = float(discounted_price_raw)
                if val > 0:
                    discounted_price = round(val, 2)
            except ValueError:
                pass

        promo_summary = desc
        if discounted_price and f"{discounted_price:g}" not in desc:
            if min_qty and min_qty not in ("0", "1", "1.00", "1.0"):
                promo_summary = f"{desc} ({min_qty} ב-₪{discounted_price:.2f})"
            else:
                promo_summary = f"{desc} (₪{discounted_price:.2f})"

        promo_info = {
            "promo_id": promo_id,
            "description": promo_summary,
            "min_qty": min_qty,
            "discounted_price": discounted_price,
            "discount_rate": discount_rate_raw,
            "end_date": end_date,
        }

        # Collect all ItemCode tags nested under this Promotion
        seen_codes: set[str] = set()
        for sub in promo_elem.iter():
            if _local_tag(sub.tag) == "itemcode" and sub.text:
                c = sub.text.strip()
                if c and c not in seen_codes:
                    seen_codes.add(c)
                    existing = promos_by_code.setdefault(c, [])
                    if all(p["description"] != promo_summary for p in existing):
                        existing.append(promo_info)

    return promos_by_code


def export_to_excel(catalog_data: dict[str, Any], excel_path: str) -> None:
    """Export the branch catalog + promotions to a clean RTL Excel (.xlsx) file."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "מלאי שופרסל האנרגיה 77"
    ws.sheet_view.rightToLeft = True

    headers = [
        "ברקוד (ItemCode)",
        "שם מוצר",
        "יצרן / מותג",
        "כמות באריזה",
        "יחידת מידה",
        "מחיר בסניף (₪)",
        "מחיר ליחידת מידה (₪)",
        "מבצעים פעילים בסניף",
        "תאריך עדכון מחיר",
    ]
    ws.append(headers)

    header_fill = PatternFill(start_color="0052D4", end_color="0052D4", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", name="Arial", size=11)
    right_align = Alignment(horizontal="right", vertical="center", wrap_text=False)

    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = right_align

    def _safe_cell(val: Any) -> Any:
        if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
            return f"'{val}"
        return val

    for item in catalog_data.get("items", []):
        qty_str = f"{item.get('quantity', '')} {item.get('unit_qty', '')}".strip()
        promos_str = " | ".join(item.get("promos", []))
        ws.append(
            [
                _safe_cell(item.get("code", "")),
                _safe_cell(item.get("name", "")),
                _safe_cell(item.get("manufacturer", "")),
                _safe_cell(qty_str),
                _safe_cell(item.get("unit_of_measure", "")),
                item.get("price", 0.0),
                item.get("unit_price", 0.0),
                _safe_cell(promos_str),
                _safe_cell(item.get("updated_at", "")),
            ]
        )

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:I{max(2, len(catalog_data.get('items', [])) + 1)}"

    col_widths = [18, 38, 20, 16, 14, 15, 18, 36, 20]
    for idx, width in enumerate(col_widths, start=1):
        col_letter = openpyxl.utils.get_column_letter(idx)
        ws.column_dimensions[col_letter].width = width

    # Metadata summary tab
    ws_meta = wb.create_sheet(title="פרטי עדכון")
    ws_meta.sheet_view.rightToLeft = True
    meta_rows = [
        ("סניף", catalog_data.get("store_name", DEFAULT_STORE_NAME)),
        ("קוד סניף", str(catalog_data.get("store_id", DEFAULT_STORE_ID))),
        ("קוד רשת", catalog_data.get("chain_id", CHAIN_ID)),
        ("זמן סנכרון אחרון (שעון ישראל)", catalog_data.get("synced_at_ist", "")),
        ("קובץ מחירים מלא (PriceFull)", catalog_data.get("price_full_file", "")),
        ("קובץ מבצעים מלא (PromoFull)", catalog_data.get("promo_full_file", "")),
        ("סה\"כ מוצרים פעילים בסניף", str(catalog_data.get("total_items", 0))),
        ("מוצרים במבצע פעיל", str(catalog_data.get("items_on_promo", 0))),
    ]
    for k, v in meta_rows:
        ws_meta.append([k, v])
    ws_meta.column_dimensions["A"].width = 32
    ws_meta.column_dimensions["B"].width = 48

    os.makedirs(os.path.dirname(excel_path), exist_ok=True)
    wb.save(excel_path)


def sync_branch_catalog(
    store_id: int = DEFAULT_STORE_ID,
    json_path: str = JSON_OUTPUT_PATH,
    excel_path: str | None = EXCEL_OUTPUT_PATH,
) -> dict[str, Any]:
    """
    Download and parse the latest PriceFull + incremental Prices + PromoFull
    from Shufersal's transparency portal for `store_id` (default: 90, HaEnergia 77).
    """
    os.makedirs(os.path.dirname(json_path), exist_ok=True)

    # 1. Fetch PriceFull listing (catID=2)
    pricefull_list_url = f"{BASE_PORTAL_URL}?catID=2&storeId={store_id}&sort=Time&sortdir=DESC"
    pf_html = _http_get_bytes(pricefull_list_url).decode("utf-8", errors="replace")
    pf_links = _extract_blob_links(pf_html)
    if not pf_links:
        # Fallback without sort params
        pf_html = _http_get_bytes(f"{BASE_PORTAL_URL}?catID=2&storeId={store_id}").decode(
            "utf-8", errors="replace"
        )
        pf_links = _extract_blob_links(pf_html)

    if not pf_links:
        raise RuntimeError(f"No PriceFull files found on Shufersal portal for store {store_id}.")

    latest_pf = pf_links[0]
    pf_xml = _decompress_xml_bytes(_http_get_bytes(latest_pf["url"], timeout=45))
    items_by_code = parse_price_xml(pf_xml)

    # 2. Apply any newer incremental Price updates (catID=1) published after PriceFull
    incremental_applied = 0
    try:
        inc_html = _http_get_bytes(
            f"{BASE_PORTAL_URL}?catID=1&storeId={store_id}&sort=Time&sortdir=ASC"
        ).decode("utf-8", errors="replace")
        inc_links = [
            lnk for lnk in _extract_blob_links(inc_html) if lnk["sort_key"] > latest_pf["sort_key"]
        ]
        # Apply in chronological order
        for lnk in sorted(inc_links, key=lambda x: x["sort_key"]):
            inc_xml = _decompress_xml_bytes(_http_get_bytes(lnk["url"], timeout=30))
            inc_items = parse_price_xml(inc_xml)
            items_by_code.update(inc_items)
            incremental_applied += 1
    except Exception:
        # Non-fatal if incremental feed has no newer files or times out
        pass

    # 3. Fetch PromoFull (catID=4)
    promo_file_name = ""
    promos_by_code: dict[str, list[dict[str, Any]]] = {}
    try:
        promo_html = _http_get_bytes(
            f"{BASE_PORTAL_URL}?catID=4&storeId={store_id}&sort=Time&sortdir=DESC"
        ).decode("utf-8", errors="replace")
        promo_links = _extract_blob_links(promo_html)
        if not promo_links:
            promo_html = _http_get_bytes(f"{BASE_PORTAL_URL}?catID=4&storeId={store_id}").decode(
                "utf-8", errors="replace"
            )
            promo_links = _extract_blob_links(promo_html)
        if promo_links:
            latest_promo = promo_links[0]
            promo_file_name = latest_promo["filename"]
            promo_xml = _decompress_xml_bytes(_http_get_bytes(latest_promo["url"], timeout=45))
            promos_by_code = parse_promo_xml(promo_xml)
    except Exception:
        pass

    # 4. Harvest Shufersal Online product images BEFORE saving JSON so GitHub Actions embeds image_url in data/!
    try:
        from concurrent.futures import ThreadPoolExecutor
        from image_resolver import harvest_shufersal_search_query, lookup_exact_code_image

        warm_queries = [
            "יוגורט דנונה מולר יופלה",
            "חלב תנובה אלפרו משקה שקדים",
            "קוטג גבינה לבנה עמק בולגרית",
            "קוקה קולה זירו ספרייט פיוז טי",
            "מים נביעות מי עדן סודה",
            "קפה טסטרס קפסולות תה ויסוצקי",
            "לחם פרוס פיתות פריכיות",
            "פסטרמה סלמי קבנוס ביצים",
            "חומוס טחינה מיונז מלפפונים במלח זיתים",
            "מלפפון עגבניה כרוב אדום לימון בננה תפוח",
            "במבה ביסלי תפוציפס בייגלה פופקורן",
            "שוקולד פרה עוגיות חטיף חלבון",
            "נייר סופג נייר טואלט נוזל כלים פיירי כוסות",
        ]
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(lambda q: harvest_shufersal_search_query(q, timeout=3.5), warm_queries))
    except Exception:
        lookup_exact_code_image = None  # type: ignore[assignment]

    # Merge promos & resolved image URLs into items
    items_on_promo = 0
    enriched_items: list[dict[str, Any]] = []
    for code, item in sorted(items_by_code.items(), key=lambda kv: kv[1]["name"]):
        item_promos = promos_by_code.get(code, [])
        promo_texts = [p["description"] for p in item_promos[:3]]
        best_promo_price = min(
            (p["discounted_price"] for p in item_promos if p.get("discounted_price")),
            default=None,
        )
        if promo_texts:
            items_on_promo += 1
        row_out: dict[str, Any] = {
            **item,
            "promos": promo_texts,
            "promo_price": best_promo_price,
        }
        if lookup_exact_code_image is not None:
            try:
                resolved_u = lookup_exact_code_image(code)
                if resolved_u:
                    row_out["image_url"] = resolved_u
            except Exception:
                pass
        enriched_items.append(row_out)

    now_ist = datetime.datetime.now(ISRAEL_TZ)
    catalog_payload: dict[str, Any] = {
        "chain_id": CHAIN_ID,
        "store_id": store_id,
        "store_name": DEFAULT_STORE_NAME if store_id == DEFAULT_STORE_ID else f"שופרסל סניף {store_id}",
        "synced_at_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S"),
        "synced_date_ist": now_ist.strftime("%Y-%m-%d"),
        "synced_epoch": int(now_ist.timestamp()),
        "price_full_file": latest_pf["filename"],
        "promo_full_file": promo_file_name,
        "incremental_files_applied": incremental_applied,
        "total_items": len(enriched_items),
        "items_on_promo": items_on_promo,
        "items": enriched_items,
    }

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(catalog_payload, f, ensure_ascii=False, separators=(",", ":"))

    if excel_path:
        try:
            export_to_excel(catalog_payload, excel_path)
        except Exception as exc:
            print(f"[WARN] Excel export skipped/failed: {exc}", file=sys.stderr)

    return catalog_payload


def load_cached_branch_catalog(json_path: str = JSON_OUTPUT_PATH) -> dict[str, Any] | None:
    if not os.path.exists(json_path):
        return None
    try:
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("items"):
            return data
    except Exception:
        return None
    return None


def needs_daily_6am_sync(cached: dict[str, Any] | None, now_ist: datetime.datetime | None = None) -> bool:
    """
    Return True if `cached` is missing or older than the most recent 06:00 AM
    Israel time boundary.
    """
    if not cached or not cached.get("items"):
        return True
    now_ist = now_ist or datetime.datetime.now(ISRAEL_TZ)
    today_6am = now_ist.replace(hour=6, minute=0, second=0, microsecond=0)
    last_target_6am = today_6am if now_ist >= today_6am else (today_6am - datetime.timedelta(days=1))

    synced_epoch = cached.get("synced_epoch")
    if isinstance(synced_epoch, (int, float)):
        return synced_epoch < last_target_6am.timestamp()

    synced_str = cached.get("synced_at_ist", "")
    try:
        dt = datetime.datetime.strptime(synced_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ISRAEL_TZ)
        return dt < last_target_6am
    except Exception:
        return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync Shufersal Branch 90 (HaEnergia 77) catalog")
    parser.add_argument("--store-id", type=int, default=DEFAULT_STORE_ID)
    parser.add_argument("--json-out", default=JSON_OUTPUT_PATH)
    parser.add_argument("--excel-out", default=EXCEL_OUTPUT_PATH)
    parser.add_argument(
        "--only-at-6am-ist",
        action="store_true",
        help="Used by dual-UTC cron (03:00 & 04:00 UTC) so scheduled runs execute only at 06:xx Asia/Jerusalem across DST.",
    )
    args = parser.parse_args()

    now_ist = datetime.datetime.now(ISRAEL_TZ)
    if args.only_at_6am_ist:
        cached = load_cached_branch_catalog(args.json_out)
        if now_ist.hour < 6:
            print(
                f"[SKIP] Current Israel time is {now_ist.strftime('%Y-%m-%d %H:%M:%S %Z')} "
                f"(before 06:00 IST). Waiting for the 06:00 IST cron slot."
            )
            return 0
        if not needs_daily_6am_sync(cached, now_ist=now_ist):
            print(
                f"[SKIP] Already synced today after 06:00 IST "
                f"(last sync: {(cached or {}).get('synced_at_ist')})."
            )
            return 0

    print(f"[INFO] Syncing Shufersal store {args.store_id} at {now_ist.strftime('%Y-%m-%d %H:%M:%S %Z')}...")
    payload = sync_branch_catalog(
        store_id=args.store_id,
        json_path=args.json_out,
        excel_path=args.excel_out,
    )
    print(
        f"[OK] Synced {payload['total_items']} active items "
        f"({payload['items_on_promo']} on promo) from {payload['price_full_file']}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
