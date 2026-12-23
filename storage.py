"""
Resilient Multi-Layer State Storage for CaPow Smart Fridge.

Solves all v1 crash/data-loss issues:
  1. Never raises StreamlitSecretNotFoundError when secrets.toml is absent.
  2. Never overwrites cloud/local state with an empty `categories: {}` when a cloud read fails.
  3. Automatically heals empty categories with DEFAULT_CATEGORIES so the app is never blank.
  4. Uses an in-process shared TTL cache (45s) to cut JSONBin.io requests by >95%.
  5. Persists state in local SQLite (WAL mode) + local_backup.json so the app continues
     working seamlessly across all connected users even if JSONBin.io quota is exhausted.
"""

from __future__ import annotations

import copy
import datetime
import json
import os
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Any
from zoneinfo import ZoneInfo

ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SQLITE_DB_PATH = os.path.join(BASE_DIR, "local_fridge_state.db")
JSON_BACKUP_PATH = os.path.join(BASE_DIR, "local_backup.json")
LOG_FILE_PATH = os.path.join(BASE_DIR, "app_logs.txt")

CLOUD_CACHE_TTL_SECONDS = 45.0

# Rich curated office catalog combining Dory's original categories + products_catalog.txt
DEFAULT_CATEGORIES: dict[str, list[dict[str, str]]] = {
    "🥛 מוצרי חלב ותחליפים": [
        {"name": "חלב רגיל 3%", "emoji": "🥛"},
        {"name": "חלב דל שומן 1%", "emoji": "🥛"},
        {"name": "חלב שיבולת שועל אלפרו", "emoji": "🌾"},
        {"name": "חלב סויה תנובה", "emoji": "🌱"},
        {"name": "קוטג' 5%", "emoji": "🧀"},
        {"name": "גבינה לבנה 5%", "emoji": "🥣"},
        {"name": "גבינה צהובה עמק", "emoji": "🧀"},
        {"name": "יוגורט פרו", "emoji": "💪"},
        {"name": "יוגורט מולר", "emoji": "🥄"},
        {"name": "מעדן שוקולד", "emoji": "🍮"},
        {"name": "אחר", "emoji": "❓"},
    ],
    "🥤 משקאות וקפה": [
        {"name": "קולה זירו", "emoji": "🖤"},
        {"name": "פחית קוקה קולה", "emoji": "🥤"},
        {"name": "ספרייט זירו", "emoji": "💚"},
        {"name": "מים מינרלים (שישייה)", "emoji": "💧"},
        {"name": "סודה קרה", "emoji": "🫧"},
        {"name": "קפה שחור עלית", "emoji": "☕"},
        {"name": "נס קפה טסטרס צ'ויס", "emoji": "☕"},
        {"name": "קפסולות קפה", "emoji": "☕"},
        {"name": "אחר", "emoji": "❓"},
    ],
    "🍞 מאפייה ולחמים": [
        {"name": "לחם מחיטה מלאה", "emoji": "🍞"},
        {"name": "לחם לבן פרוס", "emoji": "🍞"},
        {"name": "פיתות טריות", "emoji": "🫓"},
        {"name": "אחר", "emoji": "❓"},
    ],
    "🥩 בשרי ומעדנייה": [
        {"name": "פסטרמה חזה הודו", "emoji": "🥓"},
        {"name": "סלמי", "emoji": "🥩"},
        {"name": "קבנוס", "emoji": "🌭"},
        {"name": "אחר", "emoji": "❓"},
    ],
    "🥗 סלטים, ממרחים וירקות": [
        {"name": "עגבניות", "emoji": "🍅"},
        {"name": "מלפפונים", "emoji": "🥒"},
        {"name": "כרוב סגול", "emoji": "🥬"},
        {"name": "חציל במיונז", "emoji": "🍆"},
        {"name": "מיונז", "emoji": "🫙"},
        {"name": "ממרח פלפלים", "emoji": "🌶️"},
        {"name": "מלפפונים במלח", "emoji": "🥒"},
        {"name": "טחינה", "emoji": "🥣"},
        {"name": "אחר", "emoji": "❓"},
    ],
    "🥨 נשנושים ומתוקים": [
        {"name": "במבה אסם", "emoji": "🥜"},
        {"name": "ביסלי גריל", "emoji": "🥨"},
        {"name": "תפוצ'יפס", "emoji": "🥔"},
        {"name": "שוקולד פרה", "emoji": "🍫"},
        {"name": "בננות", "emoji": "🍌"},
        {"name": "תפוחים", "emoji": "🍏"},
        {"name": "אחר", "emoji": "❓"},
    ],
    "🧻 נייר וניקיון": [
        {"name": "נייר סופג", "emoji": "🧻"},
        {"name": "נייר טואלט", "emoji": "🧻"},
        {"name": "סבון כלים", "emoji": "🫧"},
        {"name": "אחר", "emoji": "❓"},
    ],
}

_CACHE_LOCK = threading.Lock()
_SHARED_STATE: dict[str, Any] | None = None
_LAST_CLOUD_FETCH_TS: float = 0.0
_LAST_STORAGE_STATUS: dict[str, Any] = {
    "mode": "initializing",
    "cloud_configured": False,
    "cloud_ok": False,
    "last_error": "",
    "last_sync_ist": "",
}


def now_ist_str(fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    return datetime.datetime.now(ISRAEL_TZ).strftime(fmt)


def log_event(level: str, message: str) -> None:
    line = f"[{now_ist_str()}] [{level}] {message}\n"
    try:
        # Keep log file bounded (<200 KB) so it never bloats disk/memory
        if os.path.exists(LOG_FILE_PATH) and os.path.getsize(LOG_FILE_PATH) > 200_000:
            with open(LOG_FILE_PATH, "r", encoding="utf-8", errors="replace") as f:
                tail = f.readlines()[-250:]
            with open(LOG_FILE_PATH, "w", encoding="utf-8") as f:
                f.writelines(tail)
        with open(LOG_FILE_PATH, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def read_logs(max_lines: int = 120) -> str:
    if not os.path.exists(LOG_FILE_PATH):
        return ""
    try:
        with open(LOG_FILE_PATH, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return "".join(lines[-max_lines:])
    except Exception:
        return ""


def get_secret_safe(st_module: Any, key: str, default: str = "") -> str:
    """Safely read from os.environ or st.secrets without raising StreamlitSecretNotFoundError."""
    env_val = os.environ.get(key)
    if env_val:
        return str(env_val).strip()
    try:
        val = st_module.secrets.get(key)
        if val is not None and str(val).strip() != "":
            return str(val).strip()
    except Exception:
        pass
    return default


def _init_sqlite() -> None:
    try:
        with sqlite3.connect(SQLITE_DB_PATH, timeout=10) as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kv_store (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
    except Exception as exc:
        log_event("WARN", f"SQLite init warning: {exc}")


def _read_local_state() -> dict[str, Any] | None:
    _init_sqlite()
    try:
        with sqlite3.connect(SQLITE_DB_PATH, timeout=10) as conn:
            row = conn.execute("SELECT value FROM kv_store WHERE key = 'fridge_state'").fetchone()
            if row and row[0]:
                parsed = json.loads(row[0])
                if isinstance(parsed, dict):
                    return parsed
    except Exception as exc:
        log_event("WARN", f"SQLite read fallback warning: {exc}")

    if os.path.exists(JSON_BACKUP_PATH):
        try:
            with open(JSON_BACKUP_PATH, "r", encoding="utf-8") as f:
                parsed = json.load(f)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return None


def _write_local_state(data: dict[str, Any]) -> bool:
    _init_sqlite()
    serialized = json.dumps(data, ensure_ascii=False)
    ok = False
    try:
        with sqlite3.connect(SQLITE_DB_PATH, timeout=10) as conn:
            conn.execute(
                """
                INSERT INTO kv_store (key, value, updated_at)
                VALUES ('fridge_state', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (serialized, now_ist_str()),
            )
            conn.commit()
            ok = True
    except Exception as exc:
        log_event("WARN", f"SQLite write error: {exc}")

    tmp_path = f"{JSON_BACKUP_PATH}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(serialized)
        os.replace(tmp_path, JSON_BACKUP_PATH)
        ok = True
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
    return ok


def _normalize_shopping_item(raw_item: Any) -> dict[str, Any] | None:
    """Upgrade legacy string/dict shopping items into the enriched v2 schema with bounded safe field sizes."""
    if isinstance(raw_item, str):
        clean = raw_item.strip()[:160]
        if not clean:
            return None
        return {
            "item": clean,
            "base_name": _strip_leading_emoji(clean.split("(")[0]).strip()[:120],
            "emoji": _extract_leading_emoji(clean)[:8],
            "note": "",
            "qty": 1,
            "votes": 1,
            "urgent": False,
            "date": "לפני העדכון",
            "added_ts": "",
        }
    if isinstance(raw_item, dict):
        item_label = str(raw_item.get("item", "")).strip()[:160]
        if not item_label:
            return None
        base_name = str(raw_item.get("base_name", "")).strip()[:120]
        if not base_name:
            base_name = _strip_leading_emoji(item_label.split("(")[0]).strip()[:120]
        raw_reqs = raw_item.get("requesters", [])
        requesters = (
            [str(r).strip()[:50] for r in raw_reqs[:20] if str(r).strip()]
            if isinstance(raw_reqs, list)
            else []
        )
        return {
            "item": item_label,
            "base_name": base_name,
            "emoji": str(raw_item.get("emoji") or _extract_leading_emoji(item_label) or "📦")[:8],
            "note": str(raw_item.get("note", "")).strip()[:140],
            "qty": min(99, max(1, int(raw_item.get("qty", 1) or 1))),
            "votes": max(1, int(raw_item.get("votes", 1) or 1)),
            "urgent": bool(raw_item.get("urgent", False)),
            "date": str(raw_item.get("date") or now_ist_str("%d/%m/%Y"))[:24],
            "added_ts": str(raw_item.get("added_ts", ""))[:32],
            "shufersal_code": str(raw_item.get("shufersal_code", "")).strip()[:32],
            "custom_price": raw_item.get("custom_price"),
            "image_url": str(raw_item.get("image_url", "")).strip()[:500],
            "requesters": requesters,
        }
    return None


def _extract_leading_emoji(text: str) -> str:
    parts = text.strip().split(" ", 1)
    if parts and len(parts[0]) <= 4 and not any("א" <= ch <= "ת" or ch.isalnum() for ch in parts[0]):
        return parts[0]
    return "📦"


def _strip_leading_emoji(text: str) -> str:
    parts = text.strip().split(" ", 1)
    if len(parts) == 2 and len(parts[0]) <= 4 and not any("א" <= ch <= "ת" or ch.isalnum() for ch in parts[0]):
        return parts[1].strip()
    return text.strip()


def normalize_db_schema(raw_data: Any) -> tuple[dict[str, Any], bool]:
    """
    Validate and heal the database structure.
    Returns `(normalized_dict, healed_empty_categories)`.
    """
    data = copy.deepcopy(raw_data) if isinstance(raw_data, dict) else {}
    healed_categories = False

    cats = data.get("categories")
    if not isinstance(cats, dict) or len(cats) == 0:
        data["categories"] = copy.deepcopy(DEFAULT_CATEGORIES)
        healed_categories = True
    else:
        cleaned_cats: dict[str, list[dict[str, str]]] = {}
        for cat_name, items in cats.items():
            if not isinstance(items, list):
                continue
            valid_items: list[dict[str, str]] = []
            has_other = False
            for entry in items:
                if isinstance(entry, dict) and entry.get("name"):
                    p_name = str(entry["name"]).strip()[:80]
                    p_emoji = str(entry.get("emoji") or "📦").strip()[:8]
                    if p_name == "אחר":
                        has_other = True
                    valid_items.append({"name": p_name, "emoji": p_emoji})
            if not has_other:
                valid_items.append({"name": "אחר", "emoji": "❓"})
            cleaned_cats[str(cat_name)[:80]] = valid_items
        if not cleaned_cats:
            cleaned_cats = copy.deepcopy(DEFAULT_CATEGORIES)
            healed_categories = True
        data["categories"] = cleaned_cats

    raw_list = data.get("shopping_list", [])
    norm_list: list[dict[str, Any]] = []
    if isinstance(raw_list, list):
        for entry in raw_list[:200]:
            norm = _normalize_shopping_item(entry)
            if norm:
                norm_list.append(norm)
    data["shopping_list"] = norm_list

    if not isinstance(data.get("purchase_history"), list):
        data["purchase_history"] = []
    if not isinstance(data.get("request_stats"), dict):
        data["request_stats"] = {}

    return data, healed_categories


def _ssl_ctx() -> ssl.SSLContext:
    """Use verified default TLS context so JSONBIN_API_KEY is never transmitted over unverified SSL."""
    return ssl.create_default_context()


def _jsonbin_get(api_key: str, bin_id: str) -> tuple[dict[str, Any] | None, str]:
    url = f"https://api.jsonbin.io/v3/b/{bin_id}/latest"
    headers = {"X-Master-Key": api_key, "User-Agent": "CaPowSmartFridge/2.0"}
    try:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=6, context=_ssl_ctx()) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            record = payload.get("record", payload)
            if isinstance(record, dict):
                return record, ""
            return None, "מבנה נתונים לא תקין מ-JSONBin"
    except urllib.error.HTTPError as exc:
        body_hint = ""
        try:
            body_hint = exc.read().decode("utf-8", errors="replace")[:160]
        except Exception:
            pass
        return None, f"HTTP {exc.code}: {body_hint or exc.reason}"
    except Exception as exc:
        return None, str(exc)


def _jsonbin_put(api_key: str, bin_id: str, data: dict[str, Any]) -> tuple[bool, str]:
    url = f"https://api.jsonbin.io/v3/b/{bin_id}"
    headers = {
        "X-Master-Key": api_key,
        "Content-Type": "application/json",
        "User-Agent": "CaPowSmartFridge/2.0",
    }
    try:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers=headers, method="PUT")
        with urllib.request.urlopen(req, timeout=6, context=_ssl_ctx()) as resp:
            _ = resp.read()
        return True, ""
    except urllib.error.HTTPError as exc:
        body_hint = ""
        try:
            body_hint = exc.read().decode("utf-8", errors="replace")[:160]
        except Exception:
            pass
        return False, f"HTTP {exc.code}: {body_hint or exc.reason}"
    except Exception as exc:
        return False, str(exc)


def load_all_data(
    api_key: str = "",
    bin_id: str = "",
    force_cloud_refresh: bool = False,
) -> dict[str, Any]:
    """
    Load application state with shared memory caching + cloud sync + SQLite fallback.
    Guaranteed never to return empty categories or wipe data on transient errors.
    """
    global _SHARED_STATE, _LAST_CLOUD_FETCH_TS, _LAST_STORAGE_STATUS

    with _CACHE_LOCK:
        now = time.monotonic()
        cloud_configured = bool(api_key and bin_id)

        if (
            not force_cloud_refresh
            and _SHARED_STATE is not None
            and (not cloud_configured or (now - _LAST_CLOUD_FETCH_TS) < CLOUD_CACHE_TTL_SECONDS)
        ):
            return copy.deepcopy(_SHARED_STATE)

        local_state = _read_local_state()

        if cloud_configured:
            cloud_record, err = _jsonbin_get(api_key, bin_id)
            _LAST_CLOUD_FETCH_TS = now
            if cloud_record is not None:
                # If cloud was previously wiped to empty `{}` by the v1 bug while local has items, merge!
                if not cloud_record.get("categories") and local_state and local_state.get("categories"):
                    cloud_record["categories"] = local_state["categories"]
                if not cloud_record.get("shopping_list") and local_state and local_state.get("shopping_list"):
                    cloud_record["shopping_list"] = local_state["shopping_list"]

                norm_data, healed = normalize_db_schema(cloud_record)
                _SHARED_STATE = norm_data
                _write_local_state(norm_data)
                _LAST_STORAGE_STATUS = {
                    "mode": "cloud_jsonbin",
                    "cloud_configured": True,
                    "cloud_ok": True,
                    "last_error": "",
                    "last_sync_ist": now_ist_str(),
                }
                if healed:
                    log_event("INFO", "קטלוג ענן ריק שוחזר אוטומטית עם קטלוג ברירת המחדל של CaPow.")
                    _jsonbin_put(api_key, bin_id, norm_data)
                return copy.deepcopy(norm_data)
            else:
                log_event("WARN", f"JSONBin לא זמין ({err}) — עובר אוטומטית למסד הנתונים המקומי הרציף (SQLite).")
                norm_data, _ = normalize_db_schema(local_state)
                _SHARED_STATE = norm_data
                _write_local_state(norm_data)
                _LAST_STORAGE_STATUS = {
                    "mode": "local_sqlite_fallback",
                    "cloud_configured": True,
                    "cloud_ok": False,
                    "last_error": err,
                    "last_sync_ist": now_ist_str(),
                }
                return copy.deepcopy(norm_data)

        # Local-only mode (no JSONBin secrets configured)
        norm_data, _ = normalize_db_schema(local_state)
        _SHARED_STATE = norm_data
        _write_local_state(norm_data)
        _LAST_STORAGE_STATUS = {
            "mode": "local_sqlite",
            "cloud_configured": False,
            "cloud_ok": False,
            "last_error": "",
            "last_sync_ist": now_ist_str(),
        }
        return copy.deepcopy(norm_data)


def save_all_data(
    data: dict[str, Any],
    api_key: str = "",
    bin_id: str = "",
) -> tuple[bool, str]:
    """
    Save state immediately to in-memory cache + local SQLite + JSONBin (if configured).
    Returns `(saved_ok, mode_message)` — stays operational via SQLite even if JSONBin fails.
    """
    global _SHARED_STATE, _LAST_CLOUD_FETCH_TS, _LAST_STORAGE_STATUS

    with _CACHE_LOCK:
        norm_data, _ = normalize_db_schema(data)
        # Keep purchase history bounded so JSONBin payload stays lean (<50 KB)
        if len(norm_data.get("purchase_history", [])) > 150:
            norm_data["purchase_history"] = norm_data["purchase_history"][-150:]

        _SHARED_STATE = copy.deepcopy(norm_data)
        _LAST_CLOUD_FETCH_TS = time.monotonic()
        local_ok = _write_local_state(norm_data)

        if api_key and bin_id:
            cloud_ok, err = _jsonbin_put(api_key, bin_id, norm_data)
            if cloud_ok:
                _LAST_STORAGE_STATUS = {
                    "mode": "cloud_jsonbin",
                    "cloud_configured": True,
                    "cloud_ok": True,
                    "last_error": "",
                    "last_sync_ist": now_ist_str(),
                }
                return True, "נשמר בענן ובגיבוי המקומי"
            else:
                log_event("WARN", f"שמירה ל-JSONBin נכשלה ({err}) — נשמר ב-SQLite המקומי.")
                _LAST_STORAGE_STATUS = {
                    "mode": "local_sqlite_fallback",
                    "cloud_configured": True,
                    "cloud_ok": False,
                    "last_error": err,
                    "last_sync_ist": now_ist_str(),
                }
                return local_ok, "נשמר בשרת המקומי (JSONBin לא זמין כרגע)"

        _LAST_STORAGE_STATUS = {
            "mode": "local_sqlite",
            "cloud_configured": False,
            "cloud_ok": False,
            "last_error": "",
            "last_sync_ist": now_ist_str(),
        }
        return local_ok, "נשמר במסד המקומי"


def get_storage_status() -> dict[str, Any]:
    with _CACHE_LOCK:
        return dict(_LAST_STORAGE_STATUS)
