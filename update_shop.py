#!/usr/bin/env python3
"""
Fortnite Item Shop -> Telegram Mini App (GitHub Pages) + Telegram Channel Notifier.

Modes:
  python update_shop.py                # Build web/shop_data.json + history.json AND notify Telegram
  python update_shop.py --build-only   # Only fetch, analyze, and write web/shop_data.json + history.json
  python update_shop.py --notify-only  # Only read web/shop_data.json and send Telegram notification
  python update_shop.py --no-poll      # Skip UTC date polling (useful for local debugging)
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None

# ---------------------------------------------------------------------------
# Configuration & Constants
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
SHOP_DATA_PATH = WEB_DIR / "shop_data.json"
HISTORY_PATH = BASE_DIR / "history.json"

FORTNITE_API_SHOP_URL = "https://fortnite-api.com/v2/shop"
FORTNITE_GG_ITEMS_URL = "https://fortnite.gg/api/items.json"
FORTNITE_GG_IMG_TEMPLATE = "https://fortnite.gg/img/items/{fngg_id}/bg.jpg"
VBUCK_ICON_URL = "https://fortnite-api.com/images/vbuck.png"

POLL_MAX_ATTEMPTS = 10
POLL_INTERVAL_SECONDS = 25
HTTP_TIMEOUT = 25

CATEGORY_ORDER = ("bundles", "outfits", "emotes", "pickaxes", "gliders")
CATEGORY_LABELS_RU = {
    "bundles": "Наборы",
    "outfits": "Скины",
    "emotes": "Эмоции",
    "pickaxes": "Кирки",
    "gliders": "Дельтапланы",
}

ITEM_TYPE_LABELS_RU = {
    "outfit": "Экипировка",
    "backpack": "Украшение на спину",
    "pickaxe": "Кирка",
    "glider": "Дельтаплан",
    "emote": "Эмоция",
    "wrap": "Обёртка",
    "contrail": "Воздушный след",
    "loadingscreen": "Экран загрузки",
    "music": "Музыка",
    "spray": "Граффити",
    "emoji": "Эмодзи",
    "toy": "Игрушка",
    "pet": "Питомец",
    "banner": "Флаг",
    "shoe": "Обувь",
    "kicks": "Обувь",
}

ALLOWED_SINGLE_TYPE_MAP = {
    "outfit": "outfits",
    "athenacharacter": "outfits",
    "emote": "emotes",
    "athenadance": "emotes",
    "pickaxe": "pickaxes",
    "athenapickaxe": "pickaxes",
    "glider": "gliders",
    "athenaglider": "gliders",
}

EXCLUDED_EMOTE_TYPES = {
    "emoji",
    "spray",
    "toy",
    "athenaemoji",
    "athenaspray",
    "athenatoy",
}

# Series priority (lower = higher priority)
SERIES_PRIORITY = {
    "marvelseries": 0,
    "columbusseries": 1,       # Star Wars
    "dcuseries": 2,            # DC
    "platformseries": 3,       # Gaming Legends
    "creatorcollabseries": 4,  # Icon Series
    "cubeseries": 5,           # Dark Series
    "lavaseries": 6,           # Lava Series
    "frozenseries": 7,         # Frozen Series
    "shadowseries": 8,         # Shadow Series
    "slurpseries": 9,          # Slurp Series
}

# Standard rarity priority (lower = higher priority)
RARITY_PRIORITY = {
    "mythic": 0,
    "legendary": 1,
    "epic": 2,
    "rare": 3,
    "uncommon": 4,
    "common": 5,
}

# Fallback shader palettes when entry.colors is missing
RARITY_FALLBACK_COLORS: dict[str, tuple[str, str, str]] = {
    "marvelseries": ("#C52222", "#761010", "#3A0606"),
    "columbusseries": ("#1B56C4", "#0C2764", "#050E26"),
    "dcuseries": ("#3D526B", "#1E2B3A", "#0C131C"),
    "platformseries": ("#4B28B5", "#29146B", "#120836"),
    "creatorcollabseries": ("#29C7AC", "#116B6B", "#082D36"),
    "cubeseries": ("#A42BE8", "#57128C", "#240640"),
    "lavaseries": ("#EA580C", "#9A2506", "#3D0A02"),
    "frozenseries": ("#67C7F7", "#2474B5", "#0E335C"),
    "shadowseries": ("#5B5E6B", "#2C2E38", "#12131A"),
    "slurpseries": ("#19D8F0", "#0E77B8", "#073463"),
    "mythic": ("#E5B73B", "#9A7418", "#473307"),
    "legendary": ("#D97828", "#8F3D0E", "#401805"),
    "epic": ("#9D4EDD", "#5E1F9C", "#2A0B4D"),
    "rare": ("#2E8CE6", "#164E94", "#0A2247"),
    "uncommon": ("#4BA832", "#245E16", "#102E09"),
    "common": ("#6E7785", "#3E4550", "#1E2229"),
}

MONTHS_RU_GENITIVE = (
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("fortnite_shop_bot")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def normalize_hex_color(raw: str | None) -> str | None:
    """Convert Fortnite API color string (e.g. '591d93ff' or '#591d93') to '#RRGGBB'."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip().lstrip("#")
    if len(cleaned) == 8 and re.fullmatch(r"[0-9a-fA-F]{8}", cleaned):
        return f"#{cleaned[:6].upper()}"
    if len(cleaned) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", cleaned):
        return f"#{cleaned.upper()}"
    return None


def parse_iso_date(value: str | None) -> date | None:
    """Parse YYYY-MM-DD from an ISO-8601 string."""
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def format_date_ru(iso_date_str: str) -> str:
    """Format '2026-11-30' -> '30 ноября 2026'."""
    d = parse_iso_date(iso_date_str)
    if not d:
        return iso_date_str
    return f"{d.day} {MONTHS_RU_GENITIVE[d.month]} {d.year}"


def plural_days_ru(n: int) -> str:
    """Return Russian plural form for days: '1 ДЕНЬ', '2 ДНЯ', '5 ДНЕЙ'."""
    n_abs = abs(n)
    mod100 = n_abs % 100
    mod10 = n_abs % 10
    if 11 <= mod100 <= 14:
        word = "ДНЕЙ"
    elif mod10 == 1:
        word = "ДЕНЬ"
    elif 2 <= mod10 <= 4:
        word = "ДНЯ"
    else:
        word = "ДНЕЙ"
    return f"{n} {word}"


def format_price_ru(price: int) -> str:
    """Format integer price with thin space separator: 1500 -> '1 500'."""
    return f"{price:,}".replace(",", " ")


def normalize_type(type_obj: dict[str, Any] | None) -> tuple[str, str]:
    """Return (lower_value, lower_backend_value) from a brItem.type object."""
    if not isinstance(type_obj, dict):
        return "", ""
    val = str(type_obj.get("value") or "").strip().lower()
    backend = str(type_obj.get("backendValue") or "").strip().lower()
    return val, backend


def classify_br_item_type(item: dict[str, Any]) -> str | None:
    """Map a brItem to one of 'outfits', 'emotes', 'pickaxes', 'gliders', or None."""
    val, backend = normalize_type(item.get("type"))
    if val in EXCLUDED_EMOTE_TYPES or backend in EXCLUDED_EMOTE_TYPES:
        return None
    if val in ALLOWED_SINGLE_TYPE_MAP:
        return ALLOWED_SINGLE_TYPE_MAP[val]
    if backend in ALLOWED_SINGLE_TYPE_MAP:
        return ALLOWED_SINGLE_TYPE_MAP[backend]
    return None


def get_series_key(item: dict[str, Any] | None) -> str:
    """Extract normalized lowercase series backendValue."""
    if not isinstance(item, dict):
        return ""
    series = item.get("series")
    if not isinstance(series, dict):
        return ""
    return str(series.get("backendValue") or series.get("value") or "").strip().lower()


def get_rarity_key(item: dict[str, Any] | None) -> str:
    """Extract normalized lowercase rarity value."""
    if not isinstance(item, dict):
        return "common"
    rarity = item.get("rarity")
    if not isinstance(rarity, dict):
        return "common"
    val = str(rarity.get("value") or "").strip().lower()
    if val in RARITY_PRIORITY:
        return val
    backend = str(rarity.get("backendValue") or "").strip().lower()
    backend_short = backend.split("::")[-1]
    if backend_short in RARITY_PRIORITY:
        return backend_short
    return val or "common"


def get_series_rank(series_key: str) -> int:
    if not series_key:
        return 100
    return SERIES_PRIORITY.get(series_key, 10)


def get_rarity_rank(rarity_key: str) -> int:
    return RARITY_PRIORITY.get(rarity_key, 5)


# ---------------------------------------------------------------------------
# Network Fetching
# ---------------------------------------------------------------------------

def build_api_headers() -> dict[str, str]:
    headers = {"User-Agent": "fortnite-shop-tma/2.0"}
    api_key = os.getenv("FORTNITE_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = api_key
    return headers


def fetch_fortnite_shop(language: str = "ru", poll_utc_today: bool = True) -> dict[str, Any]:
    """
    Fetch Fortnite shop JSON from fortnite-api.com/v2/shop.
    When poll_utc_today=True, polls up to 10 times (25s apart) until data.date matches today's UTC date.
    """
    target_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    url = f"{FORTNITE_API_SHOP_URL}?language={language}"
    headers = build_api_headers()
    max_attempts = POLL_MAX_ATTEMPTS if poll_utc_today else 1

    last_payload: dict[str, Any] | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.get(url, headers=headers, timeout=HTTP_TIMEOUT)
            resp.raise_for_status()
            payload = resp.json()
            data = payload.get("data") or {}
            shop_date_raw = str(data.get("date") or "")
            shop_date = shop_date_raw[:10]
            last_payload = payload

            if not poll_utc_today or shop_date == target_date:
                log.info(
                    "Fetched Fortnite API (%s) for date %s on attempt %d/%d",
                    language,
                    shop_date or "unknown",
                    attempt,
                    max_attempts,
                )
                return payload

            log.warning(
                "Stale cache detected (%s != UTC today %s). Attempt %d/%d — waiting %ds...",
                shop_date,
                target_date,
                attempt,
                max_attempts,
                POLL_INTERVAL_SECONDS,
            )
        except Exception as exc:
            log.warning(
                "Error fetching Fortnite API (%s) on attempt %d/%d: %s",
                language,
                attempt,
                max_attempts,
                exc,
            )

        if attempt < max_attempts:
            time.sleep(POLL_INTERVAL_SECONDS)

    if last_payload is not None:
        log.warning("Proceeding with last fetched payload after %d attempts.", max_attempts)
        return last_payload
    raise RuntimeError(f"Failed to fetch Fortnite shop ({language}) after {max_attempts} attempts.")


def fetch_fngg_items_map() -> dict[str, int | str]:
    """
    Fetch https://fortnite.gg/api/items.json using curl_cffi (chrome124) with fallback to requests.
    Normalizes all dictionary keys to lowercase for reliable lookups.
    """
    raw_data: Any = None
    if cffi_requests is not None:
        try:
            log.info("Fetching fortnite.gg items map via curl_cffi (chrome124)...")
            resp = cffi_requests.get(
                FORTNITE_GG_ITEMS_URL,
                impersonate="chrome124",
                timeout=HTTP_TIMEOUT,
            )
            resp.raise_for_status()
            raw_data = resp.json()
        except Exception as exc:
            log.warning("curl_cffi request to fortnite.gg failed (%s); falling back to requests.", exc)

    if raw_data is None:
        try:
            log.info("Fetching fortnite.gg items map via requests fallback...")
            resp = requests.get(
                FORTNITE_GG_ITEMS_URL,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0.0.0 Safari/537.36"
                    ),
                    "Accept": "application/json,text/plain,*/*",
                },
                timeout=HTTP_TIMEOUT,
            )
            resp.raise_for_status()
            raw_data = resp.json()
        except Exception as exc:
            log.warning("requests fallback to fortnite.gg failed (%s); continuing without bg.jpg map.", exc)
            return {}

    normalized: dict[str, int | str] = {}
    if isinstance(raw_data, dict):
        for k, v in raw_data.items():
            if isinstance(k, str) and v is not None:
                normalized[k.strip().lower()] = v
    log.info("Loaded %d entries from fortnite.gg items map.", len(normalized))
    return normalized


# ---------------------------------------------------------------------------
# Entry Extraction, Fallback Images, Colors & Analytics
# ---------------------------------------------------------------------------

def resolve_fngg_id(
    entry: dict[str, Any],
    primary_item: dict[str, Any] | None,
    is_bundle: bool,
    fngg_map: dict[str, int | str],
) -> int | str | None:
    """Resolve Fortnite.GG numeric ID for a bundle or single item."""
    if not fngg_map:
        return None

    candidates: list[str] = []

    if is_bundle:
        nda = entry.get("newDisplayAsset") or {}
        for key_field in ("id", "cosmeticId"):
            val = nda.get(key_field)
            if isinstance(val, str) and val.strip():
                low = val.strip().lower()
                candidates.append(low)
                for prefix in ("dav2_", "da_featured_", "da_m_", "da_"):
                    if low.startswith(prefix):
                        candidates.append(low[len(prefix):])

        # Try bundle devName or offerTag
        offer_tag = entry.get("offerTag") or {}
        if isinstance(offer_tag.get("id"), str):
            candidates.append(offer_tag["id"].strip().lower())

        bundle_obj = entry.get("bundle") or {}
        if isinstance(bundle_obj.get("name"), str):
            candidates.append(bundle_obj["name"].strip().lower())

    if primary_item and isinstance(primary_item.get("id"), str):
        candidates.append(primary_item["id"].strip().lower())

    for cand in candidates:
        if cand in fngg_map:
            return fngg_map[cand]

    return None


def resolve_fallback_image(entry: dict[str, Any], primary_item: dict[str, Any] | None) -> str:
    """
    Follow exact fallback priority:
      bundle.image -> newDisplayAsset.renderImages -> brItems.images.icon -> brItems.images.featured
    """
    bundle = entry.get("bundle")
    if isinstance(bundle, dict):
        b_img = bundle.get("image")
        if isinstance(b_img, str) and b_img.strip():
            return b_img.strip()

    nda = entry.get("newDisplayAsset")
    if isinstance(nda, dict):
        render_images = nda.get("renderImages") or []
        if isinstance(render_images, list):
            # Prefer BR render image if productTag exists, otherwise first valid image
            preferred = None
            first_any = None
            for r_img in render_images:
                if not isinstance(r_img, dict):
                    continue
                img_url = r_img.get("image")
                if not isinstance(img_url, str) or not img_url.strip():
                    continue
                if first_any is None:
                    first_any = img_url.strip()
                tag = str(r_img.get("productTag") or "").lower()
                if "br" in tag or "athena" in tag:
                    preferred = img_url.strip()
                    break
            if preferred:
                return preferred
            if first_any:
                return first_any

    if isinstance(primary_item, dict):
        images = primary_item.get("images") or {}
        for field in ("icon", "featured", "smallIcon"):
            url = images.get(field)
            if isinstance(url, str) and url.strip():
                return url.strip()

    return ""


def resolve_colors(
    entry: dict[str, Any],
    primary_item: dict[str, Any] | None,
    series_key: str,
    rarity_key: str,
) -> dict[str, str]:
    """Extract shader colors (color1, color2, color3) with series/rarity fallback."""
    entry_colors = entry.get("colors") if isinstance(entry.get("colors"), dict) else {}
    c1 = normalize_hex_color(entry_colors.get("color1"))
    c2 = normalize_hex_color(entry_colors.get("color2"))
    c3 = normalize_hex_color(entry_colors.get("color3"))

    if not (c1 and c2):
        series_obj = (primary_item or {}).get("series") if isinstance(primary_item, dict) else None
        if isinstance(series_obj, dict) and isinstance(series_obj.get("colors"), list):
            s_colors = [normalize_hex_color(c) for c in series_obj["colors"]]
            s_colors = [c for c in s_colors if c]
            if not c1 and len(s_colors) >= 1:
                c1 = s_colors[0]
            if not c2 and len(s_colors) >= 2:
                c2 = s_colors[1]
            if not c3 and len(s_colors) >= 3:
                c3 = s_colors[2]

    palette_key = series_key if series_key in RARITY_FALLBACK_COLORS else rarity_key
    fb1, fb2, fb3 = RARITY_FALLBACK_COLORS.get(palette_key, RARITY_FALLBACK_COLORS["common"])
    return {
        "color1": c1 or fb1,
        "color2": c2 or fb2,
        "color3": c3 or fb3,
    }


def resolve_series_bg(br_items: list[dict[str, Any]]) -> str:
    """Extract series background texture URL if available."""
    for item in br_items:
        series = item.get("series")
        if isinstance(series, dict):
            img = series.get("image")
            if isinstance(img, str) and img.strip():
                return img.strip()
    return ""


def select_primary_br_item(br_items: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str | None]:
    """
    Pick the primary BR item from brItems following priority:
    outfits -> emotes -> pickaxes -> gliders.
    """
    priority = {"outfits": 0, "emotes": 1, "pickaxes": 2, "gliders": 3}
    best_item = None
    best_cat = None
    best_score = 999

    for item in br_items:
        cat = classify_br_item_type(item)
        if cat is not None:
            score = priority[cat]
            if score < best_score:
                best_score = score
                best_item = item
                best_cat = cat
    return best_item, best_cat


def compute_history_stats(
    entry: dict[str, Any],
    primary_item: dict[str, Any] | None,
    br_items: list[dict[str, Any]],
    shop_date_obj: date,
    is_new: bool,
    days_in_row: int,
) -> dict[str, Any]:
    """
    Compute first_release, days_absent, badge_type, badge_text, and badge_full
    from brItems[].shopHistory + entry.inDate + history.json streak.
    """
    all_dates: set[date] = set()
    # Prefer primary item's shopHistory; fall back to union of allowed items' shopHistory
    source_items = [primary_item] if primary_item else br_items
    for item in source_items:
        if not isinstance(item, dict):
            continue
        hist = item.get("shopHistory")
        if isinstance(hist, list):
            for dt_str in hist:
                d = parse_iso_date(dt_str)
                if d:
                    all_dates.add(d)

    if not all_dates:
        for item in br_items:
            hist = item.get("shopHistory")
            if isinstance(hist, list):
                for dt_str in hist:
                    d = parse_iso_date(dt_str)
                    if d:
                        all_dates.add(d)

    in_date_obj = parse_iso_date(entry.get("inDate"))
    sorted_dates = sorted(all_dates)
    past_before_today = [d for d in sorted_dates if d < shop_date_obj]

    # Estimate streak start date so we can find the true previous appearance before the current streak
    streak_cutoff = shop_date_obj
    if not is_new and days_in_row > 1:
        # Walk backwards through consecutive days in sorted_dates if present
        streak_cutoff = shop_date_obj - timedelta(days=days_in_row - 1)

    past_before_streak = [d for d in sorted_dates if d < streak_cutoff]

    # Determine first release date
    if sorted_dates:
        first_release = sorted_dates[0].isoformat()
    elif in_date_obj:
        first_release = in_date_obj.isoformat()
    else:
        first_release = shop_date_obj.isoformat()

    # Determine if item is debuting for the very first time in Fortnite history
    is_debut = False
    if len(sorted_dates) <= 1 and not past_before_today:
        if in_date_obj is None or in_date_obj >= shop_date_obj:
            is_debut = True
        elif not sorted_dates:
            is_debut = in_date_obj == shop_date_obj

    # Compute days absent before current appearance / streak
    days_absent = 0
    last_seen_before = None
    if past_before_streak:
        last_seen_before = past_before_streak[-1]
        days_absent = max(0, (streak_cutoff - last_seen_before).days)
    elif past_before_today:
        last_seen_before = past_before_today[-1]
        days_absent = max(0, (shop_date_obj - last_seen_before).days)

    # Determine badge according to strict rules
    if is_debut:
        badge_type = "debut"
        badge_text = "★ ДЕБЮТ"
        badge_full = "★ ДЕБЮТ В ИГРЕ"
    elif is_new and days_absent >= 100:
        badge_type = "vaulted"
        badge_text = f"⚡ {days_absent} ДН."
        badge_full = f"⚡ {days_absent} ДН. НАЗАД"
    elif is_new:
        badge_type = "new"
        badge_text = f"НОВИНКА ({days_absent} ДН.)" if days_absent > 0 else "НОВИНКА"
        badge_full = f"НОВИНКА ({days_absent} дн. назад)" if days_absent > 0 else "НОВИНКА СЕГОДНЯ"
    else:
        badge_type = "staying"
        badge_text = plural_days_ru(days_in_row)
        badge_full = f"{days_in_row} ДН. В МАГАЗИНЕ"

    return {
        "first_release": first_release,
        "last_seen": last_seen_before.isoformat() if last_seen_before else None,
        "days_absent": days_absent,
        "appearances": max(1, len(sorted_dates)),
        "badge_type": badge_type,
        "badge_text": badge_text,
        "badge_full": badge_full,
    }


def load_history() -> dict[str, Any]:
    if HISTORY_PATH.exists():
        try:
            with HISTORY_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("last_date", "")
                data.setdefault("prev_date", "")
                data.setdefault("items", {})
                data.setdefault("prev_items", {})
                return data
        except Exception as exc:
            log.warning("Could not read history.json (%s); starting fresh.", exc)
    return {"last_date": "", "prev_date": "", "items": {}, "prev_items": {}}


def save_history(history: dict[str, Any]) -> None:
    with HISTORY_PATH.open("w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)
    log.info("Updated %s", HISTORY_PATH)


def build_en_lookup(en_payload: dict[str, Any] | None) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Index English shop response by offerId and by brItem.id for bilingual search & modal."""
    by_offer: dict[str, dict[str, Any]] = {}
    by_item_id: dict[str, dict[str, Any]] = {}
    if not isinstance(en_payload, dict):
        return by_offer, by_item_id
    entries = (en_payload.get("data") or {}).get("entries") or []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        offer_id = entry.get("offerId")
        if isinstance(offer_id, str) and offer_id:
            by_offer[offer_id] = entry
        for br in entry.get("brItems") or []:
            if isinstance(br, dict) and isinstance(br.get("id"), str):
                by_item_id[br["id"].lower()] = br
    return by_offer, by_item_id


# ---------------------------------------------------------------------------
# Main Shop Processing Pipeline
# ---------------------------------------------------------------------------

def build_shop_data(poll_utc_today: bool = True) -> dict[str, Any]:
    ru_payload = fetch_fortnite_shop(language="ru", poll_utc_today=poll_utc_today)

    # Best-effort English fetch for bilingual search & original descriptions
    en_payload = None
    try:
        en_payload = fetch_fortnite_shop(language="en", poll_utc_today=False)
    except Exception as exc:
        log.warning("Optional EN shop fetch skipped: %s", exc)

    en_by_offer, en_by_item_id = build_en_lookup(en_payload)
    fngg_map = fetch_fngg_items_map()

    shop_data_raw = ru_payload.get("data") or {}
    shop_date_iso = str(shop_data_raw.get("date") or datetime.now(timezone.utc).isoformat())
    shop_date_str = shop_date_iso[:10]
    shop_date_obj = parse_iso_date(shop_date_str) or datetime.now(timezone.utc).date()

    entries = shop_data_raw.get("entries") or []
    log.info("Raw shop entries received: %d (date: %s)", len(entries), shop_date_str)

    # History comparison (idempotent on same-day re-runs)
    history = load_history()
    same_day_rerun = history.get("last_date") == shop_date_str
    baseline_items: dict[str, Any] = (
        history.get("prev_items", {}) if same_day_rerun else history.get("items", {})
    )
    is_first_ever_history = not baseline_items and not history.get("last_date")

    categorized: dict[str, list[dict[str, Any]]] = {cat: [] for cat in CATEGORY_ORDER}
    seen_offer_ids: set[str] = set()
    seen_name_price_cat: set[tuple[str, int, str]] = set()
    new_history_items: dict[str, dict[str, Any]] = {}

    for entry in entries:
        if not isinstance(entry, dict):
            continue

        # Filter out Jam Tracks, Vehicles, Festival Instruments, LEGO Kits without BR items
        br_items = entry.get("brItems")
        if not isinstance(br_items, list) or not br_items:
            continue

        is_bundle = isinstance(entry.get("bundle"), dict) and entry.get("bundle") is not None
        primary_item, primary_cat = select_primary_br_item(br_items)

        # Reject entries that have no allowed BR item (outfit / emote / pickaxe / glider)
        if primary_item is None or primary_cat is None:
            continue

        category = "bundles" if is_bundle else primary_cat

        offer_id = str(entry.get("offerId") or "").strip()
        final_price = int(entry.get("finalPrice") or 0)
        regular_price = int(entry.get("regularPrice") or final_price)

        bundle_obj = entry.get("bundle") if is_bundle else None
        if is_bundle:
            name = str(bundle_obj.get("name") or primary_item.get("name") or "").strip()
            description = str(
                bundle_obj.get("info")
                or primary_item.get("description")
                or ""
            ).strip()
        else:
            name = str(primary_item.get("name") or "").strip()
            description = str(primary_item.get("description") or "").strip()

        if not name:
            continue

        # Strict deduplication by offerId and (name, price, category)
        dedup_tuple = (name.lower(), final_price, category)
        if (offer_id and offer_id in seen_offer_ids) or dedup_tuple in seen_name_price_cat:
            continue
        if offer_id:
            seen_offer_ids.add(offer_id)
        seen_name_price_cat.add(dedup_tuple)

        # English enrichment
        en_entry = en_by_offer.get(offer_id) if offer_id else None
        en_primary = en_by_item_id.get(str(primary_item.get("id") or "").lower())
        if is_bundle and isinstance(en_entry, dict) and isinstance(en_entry.get("bundle"), dict):
            name_en = str(en_entry["bundle"].get("name") or "").strip()
            desc_en = str(en_entry["bundle"].get("info") or "").strip()
        elif isinstance(en_primary, dict):
            name_en = str(en_primary.get("name") or "").strip()
            desc_en = str(en_primary.get("description") or "").strip()
        else:
            name_en = ""
            desc_en = ""

        # Series & Rarity
        series_obj = primary_item.get("series") if isinstance(primary_item.get("series"), dict) else None
        rarity_obj = primary_item.get("rarity") if isinstance(primary_item.get("rarity"), dict) else None
        series_key = get_series_key(primary_item)
        rarity_key = get_rarity_key(primary_item)
        series_name = str(series_obj.get("value") or "").strip() if series_obj else ""
        rarity_name = str(rarity_obj.get("value") or "").strip() if rarity_obj else ""

        set_obj = primary_item.get("set") if isinstance(primary_item.get("set"), dict) else None
        set_name = str(set_obj.get("value") or set_obj.get("text") or "").strip() if set_obj else ""
        en_set_obj = en_primary.get("set") if isinstance(en_primary, dict) and isinstance(en_primary.get("set"), dict) else None
        set_name_en = str(en_set_obj.get("value") or "").strip() if en_set_obj else ""

        # Stable tracking key for history.json
        if is_bundle:
            nda_id = str((entry.get("newDisplayAsset") or {}).get("id") or "").strip().lower()
            track_key = f"bundle:{nda_id}" if nda_id else f"bundle:{name.lower()}"
        else:
            track_key = f"item:{str(primary_item.get('id') or name).strip().lower()}"

        # Check history streak
        prev_record = baseline_items.get(track_key)
        if prev_record is not None:
            is_new = False
            days_in_row = int(prev_record.get("days_in_row", 1)) + 1
        else:
            is_new = True
            days_in_row = 1

        # On the very first run when history.json is empty, still check inDate vs shop_date
        # so items already sitting in the shop for days are not all marked as brand-new if inDate < shop_date
        if is_first_ever_history:
            in_dt = parse_iso_date(entry.get("inDate"))
            if in_dt and in_dt < shop_date_obj:
                delta = (shop_date_obj - in_dt).days
                is_new = False
                days_in_row = delta + 1

        new_history_items[track_key] = {
            "name": name,
            "category": category,
            "days_in_row": days_in_row,
            "is_new": is_new,
        }

        # Images & shader colors
        fngg_id = resolve_fngg_id(entry, primary_item, is_bundle, fngg_map)
        fallback_img = resolve_fallback_image(entry, primary_item)
        img_url = (
            FORTNITE_GG_IMG_TEMPLATE.format(fngg_id=fngg_id)
            if fngg_id is not None
            else fallback_img
        )
        series_bg = resolve_series_bg(br_items)
        colors = resolve_colors(entry, primary_item, series_key, rarity_key)

        # History & badge analytics
        hist_stats = compute_history_stats(
            entry=entry,
            primary_item=primary_item,
            br_items=br_items,
            shop_date_obj=shop_date_obj,
            is_new=is_new,
            days_in_row=days_in_row,
        )

        # Items inside (for bundles and multi-item offers like Outfit + Back Bling)
        items_inside: list[dict[str, Any]] = []
        if is_bundle or len(br_items) > 1:
            for sub in br_items:
                if not isinstance(sub, dict):
                    continue
                sub_type_val, _ = normalize_type(sub.get("type"))
                sub_type_display = (
                    str((sub.get("type") or {}).get("displayValue") or "").strip()
                    or ITEM_TYPE_LABELS_RU.get(sub_type_val, sub_type_val.capitalize())
                )
                sub_imgs = sub.get("images") or {}
                sub_icon = (
                    sub_imgs.get("smallIcon")
                    or sub_imgs.get("icon")
                    or sub_imgs.get("featured")
                    or ""
                )
                sub_en = en_by_item_id.get(str(sub.get("id") or "").lower()) or {}
                items_inside.append({
                    "id": str(sub.get("id") or ""),
                    "name": str(sub.get("name") or "").strip(),
                    "name_en": str(sub_en.get("name") or "").strip(),
                    "type": sub_type_val,
                    "type_label": sub_type_display,
                    "icon": str(sub_icon).strip(),
                })

        item_record: dict[str, Any] = {
            "id": track_key,
            "offer_id": offer_id,
            "name": name,
            "name_en": name_en,
            "description": description,
            "description_en": desc_en,
            "category": category,
            "category_label": CATEGORY_LABELS_RU[category],
            "price": final_price,
            "regular_price": regular_price,
            "is_bundle": is_bundle,
            "series_key": series_key,
            "series_name": series_name,
            "rarity_key": rarity_key,
            "rarity_name": rarity_name,
            "set_name": set_name,
            "set_name_en": set_name_en,
            "series_rank": get_series_rank(series_key),
            "rarity_rank": get_rarity_rank(rarity_key),
            "fngg_id": fngg_id,
            "img": img_url,
            "fallback_img": fallback_img,
            "series_bg": series_bg,
            "colors": colors,
            "is_new": is_new,
            "days_in_row": days_in_row,
            "first_release": hist_stats["first_release"],
            "last_seen": hist_stats["last_seen"],
            "days_absent": hist_stats["days_absent"],
            "appearances": hist_stats["appearances"],
            "badge_type": hist_stats["badge_type"],
            "badge_text": hist_stats["badge_text"],
            "badge_full": hist_stats["badge_full"],
            "items_inside": items_inside,
        }
        categorized[category].append(item_record)

    # Strict sorting inside EACH category: (series_rank, rarity_rank, -finalPrice, name)
    for cat in CATEGORY_ORDER:
        categorized[cat].sort(
            key=lambda x: (
                x["series_rank"],
                x["rarity_rank"],
                -x["price"],
                x["name"].lower(),
            )
        )

    # Virtual 6th list: new_today strictly ordered by category then rarity/price
    new_today: list[dict[str, Any]] = []
    for cat in CATEGORY_ORDER:
        for item in categorized[cat]:
            if item["is_new"]:
                new_today.append(item)

    total_count = sum(len(categorized[cat]) for cat in CATEGORY_ORDER)
    counts = {
        "total": total_count,
        "new_today": len(new_today),
        **{cat: len(categorized[cat]) for cat in CATEGORY_ORDER},
    }
    new_counts = {
        cat: sum(1 for item in categorized[cat] if item["is_new"])
        for cat in CATEGORY_ORDER
    }

    output_data = {
        "date": shop_date_str,
        "date_formatted": format_date_ru(shop_date_str),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "vbuck_icon": VBUCK_ICON_URL,
        "counts": counts,
        "new_counts": new_counts,
        "categories": categorized,
        "new_today": new_today,
    }

    # Write web/shop_data.json
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    with SHOP_DATA_PATH.open("w", encoding="utf-8") as f:
        json.dump(output_data, f, ensure_ascii=False, separators=(",", ":"))
    log.info(
        "Saved %s — Total: %d, New today: %d (Bundles: %d, Outfits: %d, Emotes: %d, Pickaxes: %d, Gliders: %d)",
        SHOP_DATA_PATH,
        counts["total"],
        counts["new_today"],
        counts["bundles"],
        counts["outfits"],
        counts["emotes"],
        counts["pickaxes"],
        counts["gliders"],
    )

    # Update history.json
    if same_day_rerun:
        updated_history = {
            "last_date": shop_date_str,
            "prev_date": history.get("prev_date", ""),
            "items": new_history_items,
            "prev_items": history.get("prev_items", {}),
        }
    else:
        updated_history = {
            "last_date": shop_date_str,
            "prev_date": history.get("last_date", ""),
            "items": new_history_items,
            "prev_items": history.get("items", {}),
        }
    save_history(updated_history)
    return output_data


# ---------------------------------------------------------------------------
# Telegram Notification
# ---------------------------------------------------------------------------

def pick_top_highlights(shop_data: dict[str, Any], limit: int = 5) -> list[dict[str, Any]]:
    """
    Pick Top-5 hottest new items / rare returns of the day.
    Priority: debut -> vaulted (highest days_absent) -> highest series/rarity & price.
    Falls back to all items if there are no new items today.
    """
    pool = shop_data.get("new_today") or []
    if not pool:
        pool = [
            item
            for cat in CATEGORY_ORDER
            for item in (shop_data.get("categories") or {}).get(cat, [])
        ]

    def highlight_key(item: dict[str, Any]) -> tuple[int, int, int, int, int]:
        btype = item.get("badge_type", "")
        if btype == "debut":
            tier = 0
        elif btype == "vaulted":
            tier = 1
        elif btype == "new":
            tier = 2
        else:
            tier = 3
        return (
            tier,
            -int(item.get("days_absent") or 0),
            int(item.get("series_rank", 100)),
            int(item.get("rarity_rank", 5)),
            -int(item.get("price") or 0),
        )

    ranked = sorted(pool, key=highlight_key)
    return ranked[:limit]


def build_telegram_message(shop_data: dict[str, Any]) -> str:
    date_ru = shop_data.get("date_formatted") or shop_data.get("date", "")
    counts = shop_data.get("counts") or {}
    new_counts = shop_data.get("new_counts") or {}

    total = counts.get("total", 0)
    new_total = counts.get("new_today", 0)

    lines = [
        f"🛒 <b>Магазин Fortnite — {html.escape(date_ru)}</b>",
        "",
        f"📦 Всего позиций: <b>{total}</b>  |  🔥 Новинок сегодня: <b>{new_total}</b>",
    ]

    if new_total > 0:
        breakdown_parts = []
        icons = {
            "bundles": "📦 Наборы",
            "outfits": "👕 Скины",
            "emotes": "💃 Эмоции",
            "pickaxes": "⛏ Кирки",
            "gliders": "🪂 Дельтапланы",
        }
        for cat in CATEGORY_ORDER:
            c = new_counts.get(cat, 0)
            if c > 0:
                breakdown_parts.append(f"{icons[cat]}: <b>{c}</b>")
        if breakdown_parts:
            lines.append("└ " + " · ".join(breakdown_parts))

    highlights = pick_top_highlights(shop_data, limit=5)
    if highlights:
        lines.append("")
        lines.append("🔥 <b>Главное сегодня:</b>")
        for item in highlights:
            name = html.escape(item.get("name", ""))
            price = format_price_ru(int(item.get("price") or 0))
            btype = item.get("badge_type", "")
            days_absent = int(item.get("days_absent") or 0)

            if btype == "debut":
                tag = "★ ДЕБЮТ"
            elif btype == "vaulted":
                tag = f"⚡ {days_absent} дн. назад"
            elif btype == "new":
                tag = f"НОВИНКА ({days_absent} дн.)" if days_absent > 0 else "НОВИНКА"
            else:
                tag = item.get("badge_text", "")

            lines.append(f"• <b>{name}</b> ({price} V) — {html.escape(tag)}")

    lines.append("")
    lines.append("👇 Открой интерактивный каталог со всеми скинами, ценами и историей:")
    return "\n".join(lines)


def build_inline_keyboard(shop_date: str, chat_id: str) -> dict[str, Any] | None:
    """
    Build InlineKeyboardMarkup supporting two modes:
    1) TG_APP_LINK (Direct Link Mini App, e.g. https://t.me/my_bot/shop) -> works natively inside channels!
    2) WEBAPP_URL (GitHub Pages URL):
       - For channels/groups (chat_id starts with '-100', '-', or '@') -> regular 'url' button (prevents BUTTON_TYPE_INVALID)
       - For private chats -> native 'web_app' button
    """
    tg_app_link = os.getenv("TG_APP_LINK", "").strip()
    webapp_url = os.getenv("WEBAPP_URL", "").strip()

    if tg_app_link:
        separator = "&" if "?" in tg_app_link else "?"
        url = f"{tg_app_link.rstrip('/')}{separator}startapp={shop_date}"
        button = {"text": "🛒 Открыть магазин", "url": url}
        return {"inline_keyboard": [[button]]}

    if webapp_url:
        separator = "&" if "?" in webapp_url else "?"
        url = f"{webapp_url}{separator}v={shop_date}"
        chat_str = str(chat_id).strip()
        is_channel_or_group = chat_str.startswith("-100") or chat_str.startswith("-") or chat_str.startswith("@")
        if is_channel_or_group:
            button = {"text": "🛒 Открыть магазин", "url": url}
        else:
            button = {"text": "🛒 Открыть магазин", "web_app": {"url": url}}
        return {"inline_keyboard": [[button]]}

    return None


def send_telegram_notification(shop_data: dict[str, Any] | None = None) -> None:
    token = os.getenv("TG_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TG_CHAT_ID", "").strip()

    if not token or not chat_id:
        raise RuntimeError("TG_BOT_TOKEN and TG_CHAT_ID environment variables are required for notification.")

    if shop_data is None:
        if not SHOP_DATA_PATH.exists():
            raise FileNotFoundError(f"{SHOP_DATA_PATH} not found. Run --build-only first.")
        with SHOP_DATA_PATH.open("r", encoding="utf-8") as f:
            shop_data = json.load(f)

    shop_date = str(shop_data.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    text = build_telegram_message(shop_data)
    reply_markup = build_inline_keyboard(shop_date, chat_id)

    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    resp = requests.post(api_url, json=payload, timeout=HTTP_TIMEOUT)
    try:
        result = resp.json()
    except ValueError:
        result = {"ok": False, "description": resp.text}

    if not resp.ok or not result.get("ok"):
        raise RuntimeError(f"Telegram API error ({resp.status_code}): {result}")

    log.info("Telegram notification sent successfully to %s (message_id=%s).", chat_id, result["result"]["message_id"])


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Fortnite Shop TMA builder & Telegram notifier")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build-only", action="store_true", help="Only fetch shop data and update JSON files")
    mode.add_argument("--notify-only", action="store_true", help="Only send Telegram notification from existing shop_data.json")
    parser.add_argument("--no-poll", action="store_true", help="Disable UTC date polling (use immediately returned shop)")
    args = parser.parse_args()

    try:
        if args.notify_only:
            send_telegram_notification()
        elif args.build_only:
            build_shop_data(poll_utc_today=not args.no_poll)
        else:
            data = build_shop_data(poll_utc_today=not args.no_poll)
            send_telegram_notification(data)
    except Exception as exc:
        log.exception("Fatal error: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
