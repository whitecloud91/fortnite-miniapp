#!/usr/bin/env python3
"""
Fortnite Hub v5.0 — In-Game Edition Backend & Telegram Channel Notifier.

100% Ban-Proof Architecture (zero Epic login, zero Device Auth, zero marketplace scraping):
- Parallel fetches:
  * fortnite-api.com/v2/shop?language=ru & language=en  (with UTC cache polling)
  * fortnite-api.com/v2/cosmetics/br?language=ru        (global shopHistory, added date, showcaseVideo, gameplayTags)
  * fortnite-api.com/v2/cosmetics/new?language=ru       (upcoming patch cosmetics)
  * fortnite.gg/api/items.json & bundles.json           (original bg.jpg tiles via curl_cffi chrome124)
  * open.er-api.com/v6/latest/USD                       (live RUB / TRY / USD FX rates)

Key v5.0 upgrades:
1. True In-Game Sections (entry['layout']) with themed section gradients, wide 2x bundle cards,
   exact discount pills (regularPrice - finalPrice), and outDate ('21.12' + leaving_soon flag).
2. Optional Extra categories (Kicks / Cars / Jam Tracks) marked is_extra=True so the frontend
   hides them by default behind a 1-click toggle.
3. Global Debut & Absence verification against /v2/cosmetics/br (shopHistory + added date),
   eliminating false '★ ДЕБЮТ' badges on returning older skins.
4. Fixed blank-background bundle bug: layout.background is NEVER mistaken for foreground art;
   transparent bundle renders are composited cleanly onto series/layout/canonical dark-blue backgrounds.
5. Idempotent Telegram notifications via history.json['last_notified_date'] (max 1 post per shop date
   unless --force-notify is explicitly passed).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import logging
import math
import os
import re
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageDraw, ImageFilter

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None

# ---------------------------------------------------------------------------
# Configuration & Constants
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
TILES_DIR = WEB_DIR / "tiles"
ARCHIVE_DIR = WEB_DIR / "archive"
SHOP_DATA_PATH = WEB_DIR / "shop_data.json"
UPCOMING_DATA_PATH = WEB_DIR / "upcoming_data.json"
COSMETICS_INDEX_PATH = WEB_DIR / "cosmetics_index.json"
RATES_PATH = WEB_DIR / "rates.json"
HISTORY_PATH = BASE_DIR / "history.json"
PRICES_DB_PATH = BASE_DIR / "prices_db.json"
WISHLIST_PATH = BASE_DIR / "wishlist.json"

FORTNITE_API_SHOP_URL = "https://fortnite-api.com/v2/shop"
FORTNITE_API_NEW_URL = "https://fortnite-api.com/v2/cosmetics/new?language=ru"
FORTNITE_API_ALL_BR_URL = "https://fortnite-api.com/v2/cosmetics/br?language=ru"
FORTNITE_GG_ITEMS_URL = "https://fortnite.gg/api/items.json"
FORTNITE_GG_BUNDLES_URL = "https://fortnite.gg/api/bundles.json"
FORTNITE_GG_IMG_TEMPLATE = "https://fortnite.gg/img/items/{fngg_id}/bg.jpg"
FX_RATES_URL = "https://open.er-api.com/v6/latest/USD"
VBUCK_ICON_URL = "https://fortnite-api.com/images/vbuck.png"

POLL_MAX_ATTEMPTS = 10
POLL_INTERVAL_SECONDS = 25
HTTP_TIMEOUT = 25
DOWNLOAD_WORKERS = 16
ARCHIVE_MAX_DAYS = 30

# Card dimensions (2x crisp)
TILE_WIDTH = 512
TILE_HEIGHT = 580
WIDE_TILE_WIDTH = 768
WIDE_TILE_HEIGHT = 440

CORE_CATEGORY_ORDER = ("bundles", "outfits", "emotes", "pickaxes", "gliders")
EXTRA_CATEGORY_ORDER = ("kicks", "cars", "tracks")
ALL_CATEGORY_ORDER = CORE_CATEGORY_ORDER + EXTRA_CATEGORY_ORDER

CATEGORY_LABELS_RU = {
    "bundles": "Наборы",
    "outfits": "Скины",
    "emotes": "Эмоции",
    "pickaxes": "Кирки",
    "gliders": "Дельтапланы",
    "kicks": "Обувь",
    "cars": "Транспорт",
    "tracks": "Треки",
}

CAT_TO_CODE = {
    "outfits": "o",
    "emotes": "e",
    "pickaxes": "p",
    "gliders": "g",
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
    "cosmeticshoes": "Обувь",
}

ALLOWED_CORE_TYPE_MAP = {
    "outfit": "outfits",
    "athenacharacter": "outfits",
    "emote": "emotes",
    "athenadance": "emotes",
    "pickaxe": "pickaxes",
    "athenapickaxe": "pickaxes",
    "glider": "gliders",
    "athenaglider": "gliders",
}

KICKS_TYPE_SET = {"shoe", "shoes", "kicks", "cosmeticshoes", "sparks_shoe"}

EXCLUDED_EMOTE_TYPES = {
    "emoji",
    "spray",
    "toy",
    "athenaemoji",
    "athenaspray",
    "athenatoy",
}

SERIES_GROUP_RANK: dict[str, int] = {
    "marvelseries": 1,
    "columbusseries": 2,
    "dcuseries": 3,
    "platformseries": 4,
    "creatorcollabseries": 5,
    "cubeseries": 6,
    "lavaseries": 7,
    "frozenseries": 8,
    "shadowseries": 9,
    "slurpseries": 10,
}
OTHER_SERIES_RANK = 11

RARITY_GROUP_RANK: dict[str, int] = {
    "mythic": 12,
    "legendary": 13,
    "epic": 14,
    "rare": 15,
    "standardshop": 16,
    "uncommon": 17,
}

ESTIMATED_VBUCKS_BY_CAT_RARITY: dict[tuple[str, str], int] = {
    ("outfits", "legendary"): 2000,
    ("outfits", "mythic"): 2000,
    ("outfits", "epic"): 1500,
    ("outfits", "rare"): 1200,
    ("outfits", "standardshop"): 1500,
    ("outfits", "uncommon"): 800,
    ("emotes", "legendary"): 800,
    ("emotes", "epic"): 800,
    ("emotes", "rare"): 500,
    ("emotes", "standardshop"): 500,
    ("emotes", "uncommon"): 200,
    ("pickaxes", "legendary"): 1500,
    ("pickaxes", "epic"): 1200,
    ("pickaxes", "rare"): 800,
    ("pickaxes", "standardshop"): 800,
    ("pickaxes", "uncommon"): 500,
    ("gliders", "legendary"): 1500,
    ("gliders", "epic"): 1200,
    ("gliders", "rare"): 800,
    ("gliders", "standardshop"): 800,
    ("gliders", "uncommon"): 500,
}

CANONICAL_BG_PALETTES: dict[str, tuple[str, str, str]] = {
    "marvelseries": ("#C52222", "#761010", "#380606"),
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
    "standardshop": ("#1B6AC9", "#12468A", "#0A234A"),
    "uncommon": ("#4BA832", "#245E16", "#102E09"),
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

_GRADIENT_CACHE: dict[tuple[str, int, int], Image.Image] = {}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    s = hex_str.strip().lstrip("#")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def normalize_hex_color(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    s = raw.strip().lstrip("#")
    if len(s) == 8 and re.fullmatch(r"[0-9a-fA-F]{8}", s):
        return f"#{s[:6].upper()}"
    if len(s) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return f"#{s.upper()}"
    return None


def is_clean_section_color(hex_str: str | None) -> bool:
    """Reject near-white or harsh neon-lime colors for section backdrop aesthetics."""
    if not hex_str:
        return False
    r, g, b = hex_to_rgb(hex_str)
    # Reject almost white
    if r > 235 and g > 235 and b > 235:
        return False
    # Reject harsh pure lime-green
    if g > 210 and r < 80 and b < 80:
        return False
    return True


def normalize_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def make_safe_filename(raw_id: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "_", raw_id.lower()).strip("_")[:48]
    digest = hashlib.md5(raw_id.encode("utf-8")).hexdigest()[:8]
    return f"{slug}_{digest}" if slug else digest


def parse_iso_date(value: str | None) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def format_date_ru(iso_date_str: str) -> str:
    d = parse_iso_date(iso_date_str)
    if not d:
        return iso_date_str
    return f"{d.day} {MONTHS_RU_GENITIVE[d.month]} {d.year}"


def format_out_date_short(out_date_iso: str | None, shop_date_obj: date) -> tuple[str, bool]:
    """Return ('DD.MM', leaving_soon) from entry['outDate']."""
    d = parse_iso_date(out_date_iso)
    if not d:
        return "", False
    short = f"{d.day:02d}.{d.month:02d}"
    leaving_soon = (d - shop_date_obj).days <= 1
    return short, leaving_soon


def plural_days_ru(n: int) -> str:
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
    return f"{price:,}".replace(",", " ")


def normalize_type(type_obj: dict[str, Any] | None) -> tuple[str, str]:
    if not isinstance(type_obj, dict):
        return "", ""
    val = str(type_obj.get("value") or "").strip().lower()
    backend = str(type_obj.get("backendValue") or "").strip().lower()
    return val, backend


def classify_br_item_type(item: dict[str, Any]) -> str | None:
    val, backend = normalize_type(item.get("type"))
    if val in EXCLUDED_EMOTE_TYPES or backend in EXCLUDED_EMOTE_TYPES:
        return None
    if val in ALLOWED_CORE_TYPE_MAP:
        return ALLOWED_CORE_TYPE_MAP[val]
    if backend in ALLOWED_CORE_TYPE_MAP:
        return ALLOWED_CORE_TYPE_MAP[backend]
    if val in KICKS_TYPE_SET or backend in KICKS_TYPE_SET:
        return "kicks"
    return None


def get_series_key(item: dict[str, Any] | None) -> str:
    if not isinstance(item, dict):
        return ""
    series = item.get("series")
    if not isinstance(series, dict):
        return ""
    return str(series.get("backendValue") or series.get("value") or "").strip().lower()


def get_rarity_key(item: dict[str, Any] | None) -> str:
    if not isinstance(item, dict):
        return "standardshop"
    rarity = item.get("rarity")
    if not isinstance(rarity, dict):
        return "standardshop"
    val = str(rarity.get("value") or "").strip().lower()
    backend = str(rarity.get("backendValue") or "").strip().lower().split("::")[-1]
    for candidate in (val, backend):
        if candidate in ("mythic", "legendary", "epic", "rare", "uncommon"):
            return candidate
    return "standardshop"


def compute_group_rank(series_key: str, rarity_key: str) -> int:
    if series_key:
        return SERIES_GROUP_RANK.get(series_key, OTHER_SERIES_RANK)
    return RARITY_GROUP_RANK.get(rarity_key, RARITY_GROUP_RANK["standardshop"])


def get_canonical_colors(series_key: str, rarity_key: str) -> dict[str, str]:
    key = series_key if series_key in CANONICAL_BG_PALETTES else rarity_key
    c1, c2, c3 = CANONICAL_BG_PALETTES.get(key, CANONICAL_BG_PALETTES["standardshop"])
    return {"color1": c1, "color2": c2, "color3": c3}


def estimate_item_vbucks(category: str, series_key: str, rarity_key: str) -> int:
    if series_key:
        if category == "outfits":
            return 1500
        if category == "emotes":
            return 500
        return 800
    return ESTIMATED_VBUCKS_BY_CAT_RARITY.get((category, rarity_key), 800)


def detect_non_shop_source(br: dict[str, Any]) -> str | None:
    tags = br.get("gameplayTags") or []
    if not isinstance(tags, list):
        return None
    joined = " ".join(str(t).lower() for t in tags)
    if "source.itemshop" in joined:
        return None
    if "battlepass" in joined:
        return "bp"
    if "source.crew" in joined or ".crew." in joined:
        return "crew"
    if "starterpack" in joined or "realmoney" in joined:
        return "pack"
    if any(k in joined for k in ("source.promo", "source.event", "source.challenge", "source.free")):
        return "excl"
    return None


def load_prices_db() -> dict[str, dict[str, int]]:
    db: dict[str, dict[str, int]] = {"by_id": {}, "by_name": {}}
    if PRICES_DB_PATH.exists():
        try:
            with PRICES_DB_PATH.open("r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                if isinstance(raw.get("by_id"), dict):
                    db["by_id"] = {str(k).lower(): int(v) for k, v in raw["by_id"].items() if int(v) > 0}
                if isinstance(raw.get("by_name"), dict):
                    db["by_name"] = {str(k).lower(): int(v) for k, v in raw["by_name"].items() if int(v) > 0}
        except Exception as exc:
            log.warning("Could not read prices_db.json (%s); starting fresh.", exc)
    return db


def save_prices_db(db: dict[str, dict[str, int]]) -> None:
    with PRICES_DB_PATH.open("w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2, sort_keys=True)
    log.info("Updated %s (%d by_id, %d by_name)", PRICES_DB_PATH, len(db["by_id"]), len(db["by_name"]))


# ---------------------------------------------------------------------------
# HTTP Helpers
# ---------------------------------------------------------------------------

def http_get_bytes(url: str, use_cffi: bool = True, timeout: int = HTTP_TIMEOUT) -> bytes | None:
    if use_cffi and cffi_requests is not None:
        try:
            resp = cffi_requests.get(url, impersonate="chrome124", timeout=timeout)
            if resp.status_code == 200 and resp.content:
                return resp.content
        except Exception:
            pass
    try:
        resp = requests.get(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                "Accept": "*/*",
            },
            timeout=timeout,
        )
        if resp.status_code == 200 and resp.content:
            return resp.content
    except Exception:
        pass
    return None


def http_get_json(url: str, use_cffi: bool = True, timeout: int = HTTP_TIMEOUT) -> Any:
    raw = http_get_bytes(url, use_cffi=use_cffi, timeout=timeout)
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None


def build_api_headers() -> dict[str, str]:
    headers = {"User-Agent": "fortnite-hub-tma/5.0"}
    api_key = os.getenv("FORTNITE_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = api_key
    return headers


def fetch_fortnite_shop(language: str = "ru", poll_utc_today: bool = True) -> dict[str, Any]:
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
            shop_date = str(data.get("date") or "")[:10]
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
                "Stale cache (%s != UTC today %s). Attempt %d/%d — waiting %ds...",
                shop_date,
                target_date,
                attempt,
                max_attempts,
                POLL_INTERVAL_SECONDS,
            )
        except Exception as exc:
            log.warning("Error fetching Fortnite API (%s) attempt %d/%d: %s", language, attempt, max_attempts, exc)

        if attempt < max_attempts:
            time.sleep(POLL_INTERVAL_SECONDS)

    if last_payload is not None:
        log.warning("Proceeding with last fetched payload after %d attempts.", max_attempts)
        return last_payload
    raise RuntimeError(f"Failed to fetch Fortnite shop ({language}) after {max_attempts} attempts.")


def fetch_global_br_catalog() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Fetch full global BR cosmetics catalog once for both shop enrichment & cosmetics_index.json."""
    try:
        resp = requests.get(FORTNITE_API_ALL_BR_URL, headers=build_api_headers(), timeout=45)
        resp.raise_for_status()
        raw_list = resp.json().get("data") or []
        by_id: dict[str, dict[str, Any]] = {}
        for item in raw_list:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                by_id[item["id"].strip().lower()] = item
        log.info("Loaded %d global BR cosmetics for history/video/index enrichment.", len(by_id))
        return raw_list, by_id
    except Exception as exc:
        log.warning("Global BR catalog fetch skipped: %s", exc)
        return [], {}


def fetch_fngg_mappings() -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    items_exact: dict[str, str] = {}
    items_norm: dict[str, str] = {}
    bundles_exact: dict[str, str] = {}
    bundles_norm: dict[str, str] = {}

    def _register(exact_map: dict[str, str], norm_map: dict[str, str], key: str, val: str) -> None:
        kl = key.strip().lower()
        if not kl:
            return
        exact_map[kl] = val
        kn = normalize_alnum(kl)
        if kn and kn not in norm_map:
            norm_map[kn] = val

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_items = pool.submit(http_get_json, FORTNITE_GG_ITEMS_URL, True)
        fut_bundles = pool.submit(http_get_json, FORTNITE_GG_BUNDLES_URL, True)
        raw_items = fut_items.result()
        raw_bundles = fut_bundles.result()

    if isinstance(raw_items, dict):
        for k, v in raw_items.items():
            if isinstance(k, str) and v is not None:
                _register(items_exact, items_norm, k, str(v))
    log.info("Loaded %d entries from fortnite.gg/api/items.json", len(items_exact))

    if isinstance(raw_bundles, dict):
        for k, v in raw_bundles.items():
            if not isinstance(k, str):
                continue
            if isinstance(v, (int, str)):
                _register(bundles_exact, bundles_norm, k, str(v))
            elif isinstance(v, dict):
                fngg_id = v.get("id") or v.get("itemId")
                if fngg_id is not None:
                    fngg_str = str(fngg_id)
                    _register(bundles_exact, bundles_norm, k, fngg_str)
                    for alias_field in ("name", "devName", "displayAsset", "id"):
                        alias = v.get(alias_field)
                        if isinstance(alias, str) and alias.strip():
                            _register(bundles_exact, bundles_norm, alias, fngg_str)
    elif isinstance(raw_bundles, list):
        for obj in raw_bundles:
            if not isinstance(obj, dict):
                continue
            fngg_id = obj.get("id") or obj.get("itemId")
            if fngg_id is None:
                continue
            fngg_str = str(fngg_id)
            for alias_field in ("key", "devName", "name", "displayAsset", "offerId"):
                alias = obj.get(alias_field)
                if isinstance(alias, str) and alias.strip():
                    _register(bundles_exact, bundles_norm, alias, fngg_str)

    log.info("Loaded %d entries from fortnite.gg/api/bundles.json", len(bundles_exact))
    return items_exact, items_norm, bundles_exact, bundles_norm


# ---------------------------------------------------------------------------
# Entry Classification & Artwork Resolution (FIXED blank-background bug!)
# ---------------------------------------------------------------------------

def select_primary_br_item(br_items: list[dict[str, Any]], is_bundle: bool) -> tuple[dict[str, Any] | None, str | None]:
    if not is_bundle:
        type_prio = {"outfits": 0, "emotes": 1, "pickaxes": 2, "gliders": 3, "kicks": 4}
        best_item = None
        best_cat = None
        best_score = 999
        for item in br_items:
            cat = classify_br_item_type(item)
            if cat is not None and type_prio[cat] < best_score:
                best_score = type_prio[cat]
                best_item = item
                best_cat = cat
        return best_item, best_cat

    allowed_items = [item for item in br_items if classify_br_item_type(item) is not None]
    if not allowed_items:
        return None, None

    # Check if this is purely a kicks bundle
    if all(classify_br_item_type(it) == "kicks" for it in allowed_items):
        return allowed_items[0], "kicks"

    outfits = [item for item in br_items if classify_br_item_type(item) == "outfits"]
    pool = outfits if outfits else allowed_items

    def item_rank_key(item: dict[str, Any]) -> tuple[int, int]:
        sk = get_series_key(item)
        rk = get_rarity_key(item)
        has_series_img = 0 if (isinstance(item.get("series"), dict) and item["series"].get("image")) else 1
        return (compute_group_rank(sk, rk), has_series_img)

    best_item = min(pool, key=item_rank_key)
    return best_item, "bundles"


def extract_devname_title(dev_name: str | None) -> str:
    if not dev_name or not isinstance(dev_name, str):
        return ""
    m = re.search(r"\bx\s+(.+?)\s+for\s+\d+", dev_name, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip()
    cleaned = re.sub(r"^\[VIRTUAL\]\s*\d+\s*x\s*", "", dev_name, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+for\s+\d+.*$", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def resolve_fngg_ids(
    entry: dict[str, Any],
    primary_item: dict[str, Any] | None,
    is_bundle: bool,
    name_en: str,
    primary_name_en: str,
    items_exact: dict[str, str],
    items_norm: dict[str, str],
    bundles_exact: dict[str, str],
    bundles_norm: dict[str, str],
) -> tuple[str | None, str | None]:
    id_candidates: list[str] = []
    name_candidates: list[str] = []

    def add_id_variants(val: Any) -> None:
        if not isinstance(val, str) or not val.strip():
            return
        low = val.strip().lower()
        if low not in id_candidates:
            id_candidates.append(low)
        for prefix in ("dav2_", "da_featured_", "da_m_", "da_", "cid_", "eid_", "bid_"):
            if low.startswith(prefix):
                stripped = low[len(prefix):]
                if stripped and stripped not in id_candidates:
                    id_candidates.append(stripped)

    def add_name_variants(val: Any) -> None:
        if not isinstance(val, str) or not val.strip():
            return
        low = val.strip().lower()
        if low not in name_candidates:
            name_candidates.append(low)
        for suffix in (" bundle", " pack", " set", " gear bundle", " outfit"):
            if low.endswith(suffix):
                base = low[:-len(suffix)].strip()
                if base and base not in name_candidates:
                    name_candidates.append(base)
        if is_bundle and not low.endswith(" bundle"):
            with_bundle = f"{low} bundle"
            if with_bundle not in name_candidates:
                name_candidates.append(with_bundle)

    nda = entry.get("newDisplayAsset") or {}
    add_id_variants(nda.get("id"))
    add_id_variants(nda.get("cosmeticId"))
    add_id_variants((entry.get("offerTag") or {}).get("id"))

    dev_title = extract_devname_title(entry.get("devName"))
    if dev_title:
        add_name_variants(dev_title)
    if name_en:
        add_name_variants(name_en)
    if primary_name_en and primary_name_en.lower() != name_en.lower():
        add_name_variants(primary_name_en)

    def lookup_exact_then_norm(
        cands: list[str],
        primary_exact: dict[str, str],
        primary_norm: dict[str, str],
        secondary_exact: dict[str, str],
        secondary_norm: dict[str, str],
    ) -> str | None:
        for c in cands:
            if c in primary_exact:
                return primary_exact[c]
            if c in secondary_exact:
                return secondary_exact[c]
        for c in cands:
            cn = normalize_alnum(c)
            if not cn:
                continue
            if cn in primary_norm:
                return primary_norm[cn]
            if cn in secondary_norm:
                return secondary_norm[cn]
        return None

    if is_bundle:
        bundle_obj = entry.get("bundle") or {}
        add_name_variants(bundle_obj.get("name"))

        exact_id = lookup_exact_then_norm(
            id_candidates, bundles_exact, bundles_norm, items_exact, items_norm
        )
        if not exact_id:
            exact_id = lookup_exact_then_norm(
                name_candidates, bundles_exact, bundles_norm, items_exact, items_norm
            )

        skin_fallback = None
        if primary_item:
            skin_id_raw = str(primary_item.get("id") or "").strip().lower()
            skin_cands = [skin_id_raw]
            if skin_id_raw.startswith("cid_"):
                skin_cands.append(skin_id_raw[4:])
            if primary_name_en:
                skin_cands.append(primary_name_en.lower())
            skin_fallback = lookup_exact_then_norm(
                skin_cands, items_exact, items_norm, bundles_exact, bundles_norm
            )
        return exact_id, skin_fallback

    single_id_cands: list[str] = []
    if primary_item:
        primary_id_raw = str(primary_item.get("id") or "").strip().lower()
        if primary_id_raw:
            single_id_cands.append(primary_id_raw)
            if primary_id_raw.startswith("cid_"):
                single_id_cands.append(primary_id_raw[4:])
    single_id_cands.extend(id_candidates)

    exact_id = lookup_exact_then_norm(
        single_id_cands, items_exact, items_norm, bundles_exact, bundles_norm
    )
    if not exact_id:
        exact_id = lookup_exact_then_norm(
            name_candidates, items_exact, items_norm, bundles_exact, bundles_norm
        )
    return exact_id, None


def extract_foreground_renders(entry: dict[str, Any]) -> list[str]:
    """
    STRICTLY extract ONLY foreground character/bundle renders (bundle.image & newDisplayAsset.renderImages).
    NEVER includes layout.background (which caused blank pink Pekora/Fubuki tiles!).
    """
    urls: list[str] = []

    def _add(url: Any) -> None:
        if isinstance(url, str) and url.strip().startswith("http") and url.strip() not in urls:
            urls.append(url.strip())

    # 1. Official bundle group render
    bundle = entry.get("bundle")
    if isinstance(bundle, dict):
        _add(bundle.get("image"))

    # 2. newDisplayAsset.renderImages (BR / Athena preferred)
    nda = entry.get("newDisplayAsset")
    if isinstance(nda, dict):
        render_images = nda.get("renderImages") or []
        if isinstance(render_images, list):
            br_first: list[str] = []
            others: list[str] = []
            for r_img in render_images:
                if not isinstance(r_img, dict):
                    continue
                img_url = r_img.get("image")
                if not isinstance(img_url, str) or not img_url.strip():
                    continue
                tag = str(r_img.get("productTag") or "").lower()
                if "br" in tag or "athena" in tag or not tag:
                    br_first.append(img_url.strip())
                else:
                    others.append(img_url.strip())
            for u in br_first + others:
                _add(u)

    return urls


def extract_layout_background_url(entry: dict[str, Any]) -> str:
    layout = entry.get("layout")
    if not isinstance(layout, dict):
        return ""
    for field in ("background", "backgroundImage"):
        val = layout.get(field)
        if isinstance(val, str) and val.strip().startswith("http"):
            return val.strip()
    for meta in layout.get("textureMetadata") or []:
        if isinstance(meta, dict):
            key = str(meta.get("key") or "").lower()
            val = meta.get("value")
            if ("bg" in key or "background" in key) and isinstance(val, str) and val.strip().startswith("http"):
                return val.strip()
    return ""


def resolve_fallback_image(
    entry: dict[str, Any],
    primary_item: dict[str, Any] | None,
    is_bundle: bool,
) -> str:
    if is_bundle:
        fg_urls = extract_foreground_renders(entry)
        if fg_urls:
            return fg_urls[0]

    if isinstance(primary_item, dict):
        images = primary_item.get("images") or {}
        # Prefer consistent bust portrait icon for single skins, or featured for others
        for field in ("icon", "featured", "smallIcon", "large", "small"):
            url = images.get(field)
            if isinstance(url, str) and url.strip():
                return url.strip()

    fg_urls = extract_foreground_renders(entry)
    if fg_urls:
        return fg_urls[0]

    # Tracks / Cars direct artwork
    for extra_key in ("tracks", "cars"):
        arr = entry.get(extra_key)
        if isinstance(arr, list) and arr and isinstance(arr[0], dict):
            item0 = arr[0]
            if isinstance(item0.get("albumArt"), str) and item0["albumArt"].strip():
                return item0["albumArt"].strip()
            imgs = item0.get("images") or {}
            for field in ("large", "small", "icon"):
                if isinstance(imgs.get(field), str) and imgs[field].strip():
                    return imgs[field].strip()
    return ""


def resolve_series_bg(br_items: list[dict[str, Any]], primary_item: dict[str, Any] | None) -> str:
    if isinstance(primary_item, dict):
        series = primary_item.get("series")
        if isinstance(series, dict) and isinstance(series.get("image"), str) and series["image"].strip():
            return series["image"].strip()
    for item in br_items:
        series = item.get("series")
        if isinstance(series, dict) and isinstance(series.get("image"), str) and series["image"].strip():
            return series["image"].strip()
    return ""


# ---------------------------------------------------------------------------
# Local Tile Baking (Pillow) — Clean 1:1 In-Game Quality
# ---------------------------------------------------------------------------

def render_canonical_gradient(palette_key: str, width: int, height: int) -> Image.Image:
    cache_key = (palette_key, width, height)
    if cache_key in _GRADIENT_CACHE:
        return _GRADIENT_CACHE[cache_key].copy()

    c1_hex, c2_hex, c3_hex = CANONICAL_BG_PALETTES.get(
        palette_key, CANONICAL_BG_PALETTES["standardshop"]
    )
    c1 = hex_to_rgb(c1_hex)
    c2 = hex_to_rgb(c2_hex)
    c3 = hex_to_rgb(c3_hex)

    gw, gh = max(16, width // 4), max(16, height // 4)
    img = Image.new("RGB", (gw, gh))
    pixels = img.load()
    cx, cy = gw * 0.5, gh * 0.36
    max_dist = math.hypot(gw * 0.62, gh * 0.68)

    for y in range(gh):
        dy = y - cy
        for x in range(gw):
            t = min(1.0, math.hypot(x - cx, dy) / max_dist)
            if t < 0.55:
                f = t / 0.55
                r = int(c1[0] + (c2[0] - c1[0]) * f)
                g = int(c1[1] + (c2[1] - c1[1]) * f)
                b = int(c1[2] + (c2[2] - c1[2]) * f)
            else:
                f = (t - 0.55) / 0.45
                r = int(c2[0] + (c3[0] - c2[0]) * f)
                g = int(c2[1] + (c3[1] - c2[1]) * f)
                b = int(c2[2] + (c3[2] - c2[2]) * f)
            pixels[x, y] = (r, g, b)

    bg = img.resize((width, height), Image.Resampling.BICUBIC)
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow)
    draw.ellipse(
        (int(width * 0.12), int(-height * 0.10), int(width * 0.88), int(height * 0.55)),
        fill=(255, 255, 255, 34),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(radius=42))
    bg_rgba = bg.convert("RGBA")
    bg_rgba.alpha_composite(glow)
    final_bg = bg_rgba.convert("RGB")
    _GRADIENT_CACHE[cache_key] = final_bg
    return final_bg.copy()


def load_image_from_bytes(raw: bytes) -> Image.Image | None:
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
        return im
    except Exception:
        return None


def image_has_transparency(im: Image.Image) -> bool:
    if im.mode not in ("RGBA", "LA", "PA"):
        if "transparency" not in im.info:
            return False
    rgba = im.convert("RGBA")
    lo, _ = rgba.getchannel("A").getextrema()
    return lo < 245


def fit_cover(im: Image.Image, width: int, height: int) -> Image.Image:
    src_w, src_h = im.size
    scale = max(width / src_w, height / src_h)
    new_w, new_h = max(1, int(round(src_w * scale))), max(1, int(round(src_h * scale)))
    resized = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = (new_w - width) // 2
    top = (new_h - height) // 2
    return resized.crop((left, top, left + width, top + height))


def compose_ingame_tile(
    foreground_im: Image.Image,
    series_key: str,
    rarity_key: str,
    series_textures: dict[str, Image.Image],
    layout_bg_im: Image.Image | None = None,
    wide: bool = False,
    portrait_fill: bool = False,
) -> Image.Image:
    w = WIDE_TILE_WIDTH if wide else TILE_WIDTH
    h = WIDE_TILE_HEIGHT if wide else TILE_HEIGHT

    if not image_has_transparency(foreground_im):
        return fit_cover(foreground_im.convert("RGB"), w, h)

    palette_key = series_key if series_key in CANONICAL_BG_PALETTES else rarity_key
    if series_key and series_key in series_textures:
        bg = fit_cover(series_textures[series_key].convert("RGB"), w, h).convert("RGBA")
    elif layout_bg_im is not None:
        bg = fit_cover(layout_bg_im.convert("RGB"), w, h).convert("RGBA")
    else:
        bg = render_canonical_gradient(palette_key, w, h).convert("RGBA")

    fg = foreground_im.convert("RGBA")
    bbox = fg.getbbox()
    if bbox:
        fg = fg.crop(bbox)

    if portrait_fill and not wide:
        scale = max(w / fg.width, (h * 0.94) / fg.height)
        scale = min(scale, (w * 1.06) / fg.width)
        new_w = max(1, int(round(fg.width * scale)))
        new_h = max(1, int(round(fg.height * scale)))
        fg_resized = fg.resize((new_w, new_h), Image.Resampling.LANCZOS)
        paste_x = (w - new_w) // 2
        paste_y = h - new_h
    else:
        max_w = int(w * 0.96)
        max_h = int(h * 0.92)
        scale = min(max_w / fg.width, max_h / fg.height)
        new_w = max(1, int(round(fg.width * scale)))
        new_h = max(1, int(round(fg.height * scale)))
        fg_resized = fg.resize((new_w, new_h), Image.Resampling.LANCZOS)
        paste_x = (w - new_w) // 2
        paste_y = max(int(h * 0.04), h - new_h - int(h * 0.02))

    bg.alpha_composite(fg_resized, (paste_x, paste_y))
    return bg.convert("RGB")


def download_series_textures(items: list[dict[str, Any]]) -> dict[str, Image.Image]:
    unique_urls: dict[str, str] = {}
    for item in items:
        sk = item.get("series_key") or ""
        sbg = item.get("series_bg") or ""
        if sk and sbg and sk not in unique_urls:
            unique_urls[sk] = sbg

    textures: dict[str, Image.Image] = {}
    if not unique_urls:
        return textures

    def _fetch_one(sk: str, url: str) -> tuple[str, Image.Image | None]:
        raw = http_get_bytes(url, use_cffi=False)
        if not raw:
            return sk, None
        im = load_image_from_bytes(raw)
        if im is None:
            return sk, None
        return sk, im

    with ThreadPoolExecutor(max_workers=min(8, len(unique_urls))) as pool:
        futures = [pool.submit(_fetch_one, sk, url) for sk, url in unique_urls.items()]
        for fut in as_completed(futures):
            sk, im = fut.result()
            if im is not None:
                textures[sk] = im

    log.info("Downloaded %d/%d official series textures.", len(textures), len(unique_urls))
    return textures


def bake_single_item_tile(
    item: dict[str, Any],
    series_textures: dict[str, Image.Image],
) -> tuple[str, str]:
    safe_id = make_safe_filename(item["id"])
    tile_path = TILES_DIR / f"{safe_id}.jpg"
    rel_url = f"tiles/{safe_id}.jpg"

    exact_fngg_id = item.get("fngg_id")
    skin_fallback_fngg_id = item.get("_skin_fngg_id")
    fg_renders: list[str] = item.get("_fg_renders") or []
    layout_bg_url: str = item.get("_layout_bg") or ""
    fallback_img_url = item.get("fallback_img") or ""
    is_bundle = bool(item.get("is_bundle"))
    is_outfit = item.get("category") == "outfits"
    is_track = item.get("category") == "tracks"
    series_key = item.get("series_key") or ""
    rarity_key = item.get("rarity_key") or "standardshop"

    # Optional layout background ONLY used behind transparent foreground renders
    layout_bg_im = None
    if is_bundle and layout_bg_url:
        raw_lbg = http_get_bytes(layout_bg_url, use_cffi=False)
        if raw_lbg:
            layout_bg_im = load_image_from_bytes(raw_lbg)

    # 1) For bundles: prefer Epic's wide group foreground render (bundle.image / renderImages)
    # composited over series/layout/canonical background so characters are ALWAYS visible!
    if is_bundle:
        for r_url in fg_renders:
            raw_fg = http_get_bytes(r_url, use_cffi=False)
            if not raw_fg:
                continue
            fg_im = load_image_from_bytes(raw_fg)
            if fg_im is None:
                continue
            baked = compose_ingame_tile(
                fg_im,
                series_key,
                rarity_key,
                series_textures,
                layout_bg_im=layout_bg_im,
                wide=True,
                portrait_fill=False,
            )
            baked.save(tile_path, format="JPEG", quality=86, optimize=True)
            return item["id"], rel_url

    # 2) Exact fortnite.gg bg.jpg (single items or bundles lacking Epic foreground render)
    if exact_fngg_id and not is_track:
        bg_url = FORTNITE_GG_IMG_TEMPLATE.format(fngg_id=exact_fngg_id)
        raw = http_get_bytes(bg_url, use_cffi=True)
        if raw:
            im = load_image_from_bytes(raw)
            if im is not None:
                im.convert("RGB").save(tile_path, format="JPEG", quality=86, optimize=True)
                return item["id"], rel_url

    # 3) Bundle fallback to main skin's fortnite.gg bg.jpg
    if is_bundle and skin_fallback_fngg_id:
        bg_url = FORTNITE_GG_IMG_TEMPLATE.format(fngg_id=skin_fallback_fngg_id)
        raw = http_get_bytes(bg_url, use_cffi=True)
        if raw:
            im = load_image_from_bytes(raw)
            if im is not None:
                im.convert("RGB").save(tile_path, format="JPEG", quality=86, optimize=True)
                return item["id"], rel_url

    # 4) Fallback foreground render / icon / album art
    if fallback_img_url:
        raw_fg = http_get_bytes(fallback_img_url, use_cffi=False)
        if raw_fg:
            fg_im = load_image_from_bytes(raw_fg)
            if fg_im is not None:
                baked = compose_ingame_tile(
                    fg_im,
                    series_key,
                    rarity_key,
                    series_textures,
                    layout_bg_im=layout_bg_im,
                    wide=is_bundle,
                    portrait_fill=is_outfit,
                )
                baked.save(tile_path, format="JPEG", quality=86, optimize=True)
                return item["id"], rel_url

    # 5) Emergency canonical background
    palette_key = series_key if series_key in CANONICAL_BG_PALETTES else rarity_key
    w = WIDE_TILE_WIDTH if is_bundle else TILE_WIDTH
    h = WIDE_TILE_HEIGHT if is_bundle else TILE_HEIGHT
    render_canonical_gradient(palette_key, w, h).save(tile_path, format="JPEG", quality=85, optimize=True)
    return item["id"], rel_url


def materialize_all_tiles(all_items: list[dict[str, Any]]) -> None:
    if TILES_DIR.exists():
        shutil.rmtree(TILES_DIR)
    TILES_DIR.mkdir(parents=True, exist_ok=True)

    series_textures = download_series_textures(all_items)
    unique_items = {item["id"]: item for item in all_items}
    tile_map: dict[str, str] = {}

    log.info("Downloading & baking %d tiles into %s (workers=%d)...", len(unique_items), TILES_DIR, DOWNLOAD_WORKERS)
    with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as pool:
        futures = [
            pool.submit(bake_single_item_tile, item, series_textures)
            for item in unique_items.values()
        ]
        for fut in as_completed(futures):
            try:
                item_id, rel_url = fut.result()
                tile_map[item_id] = rel_url
            except Exception as exc:
                log.warning("Tile generation failed: %s", exc)

    for item in all_items:
        item["tile_url"] = tile_map.get(item["id"], "")
        item.pop("_skin_fngg_id", None)
        item.pop("_fg_renders", None)
        item.pop("_layout_bg", None)

    log.info("Materialized %d local tiles in %s", len(tile_map), TILES_DIR)


# ---------------------------------------------------------------------------
# True Global History & Debut Analytics (Zero False Debuts!)
# ---------------------------------------------------------------------------

def compute_global_history_stats(
    entry: dict[str, Any],
    primary_item: dict[str, Any] | None,
    br_items: list[dict[str, Any]],
    global_br_by_id: dict[str, dict[str, Any]],
    shop_date_obj: date,
    is_new: bool,
    days_in_row: int,
) -> dict[str, Any]:
    """
    Merge shopHistory + added date from BOTH /v2/shop and global /v2/cosmetics/br.
    Prevents false '★ ДЕБЮТ' badges on returning old skins whose shopHistory was omitted in /v2/shop.
    """
    all_dates: set[date] = set()
    added_dates: list[date] = []
    showcase_video = ""

    def _collect(item_obj: dict[str, Any] | None) -> None:
        nonlocal showcase_video
        if not isinstance(item_obj, dict):
            return
        if not showcase_video and isinstance(item_obj.get("showcaseVideo"), str) and item_obj["showcaseVideo"].strip():
            showcase_video = item_obj["showcaseVideo"].strip()
        ad = parse_iso_date(item_obj.get("added"))
        if ad:
            added_dates.append(ad)
        hist = item_obj.get("shopHistory")
        if isinstance(hist, list):
            for dt_str in hist:
                d = parse_iso_date(dt_str)
                if d:
                    all_dates.add(d)

    # Check primary item + global catalog record first
    if primary_item:
        _collect(primary_item)
        cid = str(primary_item.get("id") or "").strip().lower()
        if cid in global_br_by_id:
            _collect(global_br_by_id[cid])

    # Also check all br_items in global catalog if history still empty
    if not all_dates:
        for sub in br_items:
            _collect(sub)
            cid = str(sub.get("id") or "").strip().lower()
            if cid in global_br_by_id:
                _collect(global_br_by_id[cid])

    in_date_obj = parse_iso_date(entry.get("inDate"))
    sorted_dates = sorted(all_dates)
    past_before_today = [d for d in sorted_dates if d < shop_date_obj]

    streak_cutoff = shop_date_obj
    if not is_new and days_in_row > 1:
        streak_cutoff = shop_date_obj - timedelta(days=days_in_row - 1)
    past_before_streak = [d for d in sorted_dates if d < streak_cutoff]

    earliest_added = min(added_dates) if added_dates else None
    if sorted_dates:
        first_release = sorted_dates[0].isoformat()
    elif earliest_added:
        first_release = earliest_added.isoformat()
    elif in_date_obj:
        first_release = in_date_obj.isoformat()
    else:
        first_release = shop_date_obj.isoformat()

    # Check Epic's own banner for "New!"
    banner_obj = entry.get("banner") if isinstance(entry.get("banner"), dict) else {}
    banner_val = str(banner_obj.get("value") or "").lower()
    banner_backend = str(banner_obj.get("backendValue") or "").lower()
    epic_says_new = ("new" in banner_backend) or ("новое" in banner_val) or ("new" in banner_val)

    # Strict global debut rule:
    # 1. Zero past shop appearances before today
    # 2. If we know when it was added to game files, it must have been added recently (<= 45 days)
    #    OR Epic's own shop banner explicitly marks it New!
    recently_added = (earliest_added is None) or ((shop_date_obj - earliest_added).days <= 45)
    is_debut = False
    if not past_before_today and len(sorted_dates) <= 1:
        if epic_says_new or (recently_added and (in_date_obj is None or in_date_obj >= shop_date_obj)):
            is_debut = True

    days_absent = 0
    last_seen_before = None
    if past_before_streak:
        last_seen_before = past_before_streak[-1]
        days_absent = max(0, (streak_cutoff - last_seen_before).days)
    elif past_before_today:
        last_seen_before = past_before_today[-1]
        days_absent = max(0, (shop_date_obj - last_seen_before).days)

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
        badge_text = f"НОВОЕ ({days_absent} ДН.)" if days_absent > 0 else "НОВОЕ"
        badge_full = f"НОВОЕ ({days_absent} дн. назад)" if days_absent > 0 else "НОВОЕ СЕГОДНЯ"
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
        "showcase_video": showcase_video,
    }


# ---------------------------------------------------------------------------
# Extended Ban-Proof Data Builders (FX Rates, Upcoming, Cosmetics Index, Archive)
# ---------------------------------------------------------------------------

def build_fx_rates(shop_date_str: str) -> dict[str, Any]:
    rub_per_usd = 96.0
    try_per_usd = 35.0
    source = "fallback"

    try:
        resp = requests.get(FX_RATES_URL, timeout=12)
        if resp.ok:
            rates = (resp.json().get("rates") or {})
            if isinstance(rates.get("RUB"), (int, float)) and isinstance(rates.get("TRY"), (int, float)):
                rub_per_usd = round(float(rates["RUB"]), 4)
                try_per_usd = round(float(rates["TRY"]), 4)
                source = "open.er-api.com"
    except Exception as exc:
        log.warning("FX rates fetch skipped (%s); using defaults.", exc)

    rub_per_try = round(rub_per_usd / try_per_usd, 4) if try_per_usd else 2.75
    rates_data = {
        "date": shop_date_str,
        "source": source,
        "usd_to_rub": rub_per_usd,
        "usd_to_try": try_per_usd,
        "try_to_rub": rub_per_try,
    }
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    with RATES_PATH.open("w", encoding="utf-8") as f:
        json.dump(rates_data, f, ensure_ascii=False, separators=(",", ":"))
    log.info("Saved %s (1 USD = %.2f RUB, 1 TRY = %.2f RUB)", RATES_PATH, rub_per_usd, rub_per_try)
    return rates_data


def resolve_cosmetic_price_and_flag(
    br: dict[str, Any],
    cat: str,
    sk: str,
    rk: str,
    prices_db: dict[str, dict[str, int]],
) -> tuple[int, int | str]:
    non_shop = detect_non_shop_source(br)
    if non_shop is not None:
        return 0, non_shop

    cid = str(br.get("id") or "").strip().lower()
    name_low = str(br.get("name") or "").strip().lower()
    exact_price = prices_db["by_id"].get(cid) or prices_db["by_name"].get(name_low)
    if exact_price and exact_price > 0:
        return exact_price, 1

    return estimate_item_vbucks(cat, sk, rk), 0


def build_upcoming_data(shop_date_str: str, prices_db: dict[str, dict[str, int]]) -> None:
    items: list[dict[str, Any]] = []
    build_version = ""

    try:
        resp = requests.get(FORTNITE_API_NEW_URL, headers=build_api_headers(), timeout=HTTP_TIMEOUT)
        resp.raise_for_status()
        data = resp.json().get("data") or {}
        build_version = str(data.get("build") or "")
        raw_br = (data.get("items") or {}).get("br") or []

        for br in raw_br:
            if not isinstance(br, dict):
                continue
            cat = classify_br_item_type(br)
            if cat not in CAT_TO_CODE:
                continue
            cid = str(br.get("id") or "").strip().lower()
            name = str(br.get("name") or "").strip()
            if not cid or not name:
                continue
            sk = get_series_key(br)
            rk = get_rarity_key(br)
            gr = compute_group_rank(sk, rk)
            price, price_flag = resolve_cosmetic_price_and_flag(br, cat, sk, rk, prices_db)
            imgs = br.get("images") or {}
            icon = str(imgs.get("icon") or imgs.get("smallIcon") or imgs.get("featured") or "").strip()
            items.append({
                "id": f"item:{cid}",
                "cosmetic_id": cid,
                "name": name,
                "category": cat,
                "category_label": CATEGORY_LABELS_RU[cat],
                "group_rank": gr,
                "est_price": price,
                "price_flag": price_flag,
                "icon": icon,
                "video": str(br.get("showcaseVideo") or "").strip(),
                "colors": get_canonical_colors(sk, rk),
            })

        items.sort(key=lambda x: (x["group_rank"], -x["est_price"], x["name"].lower()))
    except Exception as exc:
        log.warning("Upcoming cosmetics fetch skipped: %s", exc)

    out = {"date": shop_date_str, "build": build_version, "count": len(items), "items": items[:180]}
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    with UPCOMING_DATA_PATH.open("w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    log.info("Saved %s (%d upcoming items)", UPCOMING_DATA_PATH, len(out["items"]))


def build_cosmetics_index(
    shop_date_str: str,
    raw_br_list: list[dict[str, Any]],
    prices_db: dict[str, dict[str, int]],
) -> None:
    """
    Build compact encyclopedia & locker index (web/cosmetics_index.json):
    Row: [cid, name_ru, cat_code, group_rank, price, season_label, icon_url, tier_label, price_flag, video_id, set_name]
    """
    rows: list[list[Any]] = []
    bp_seasons_set: set[str] = set()

    for br in raw_br_list:
        if not isinstance(br, dict):
            continue
        cat = classify_br_item_type(br)
        if cat not in CAT_TO_CODE:
            continue
        cid = str(br.get("id") or "").strip().lower()
        name = str(br.get("name") or "").strip()
        if not cid or not name or name.lower() in ("tbd", "null"):
            continue

        sk = get_series_key(br)
        rk = get_rarity_key(br)
        gr = compute_group_rank(sk, rk)
        price, price_flag = resolve_cosmetic_price_and_flag(br, cat, sk, rk, prices_db)

        intro = br.get("introduction") if isinstance(br.get("introduction"), dict) else {}
        chap = str(intro.get("chapter") or "").strip()
        seas = str(intro.get("season") or "").strip()
        season_label = f"Г{chap}С{seas}" if chap and seas else ""
        if price_flag == "bp" and season_label:
            bp_seasons_set.add(season_label)

        imgs = br.get("images") or {}
        icon = str(imgs.get("smallIcon") or imgs.get("icon") or "").strip()

        series_obj = br.get("series") if isinstance(br.get("series"), dict) else None
        rarity_obj = br.get("rarity") if isinstance(br.get("rarity"), dict) else None
        tier_label = (
            str(series_obj.get("value") or "").strip()
            if series_obj
            else (str(rarity_obj.get("value") or "").strip() if rarity_obj else "Стандартная")
        )
        video_id = str(br.get("showcaseVideo") or "").strip()
        set_obj = br.get("set") if isinstance(br.get("set"), dict) else None
        set_name = str(set_obj.get("value") or "").strip() if set_obj else ""

        rows.append([
            cid,
            name,
            CAT_TO_CODE[cat],
            gr,
            price,
            season_label,
            icon,
            tier_label,
            price_flag,
            video_id,
            set_name,
        ])

    rows.sort(key=lambda r: (r[3], -r[4], r[1].lower()))

    def _season_sort_key(s: str) -> tuple[int, int]:
        m = re.match(r"Г(\d+)С(\d+)", s)
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)

    out = {
        "date": shop_date_str,
        "count": len(rows),
        "bp_seasons": sorted(bp_seasons_set, key=_season_sort_key, reverse=True),
        "cols": ["id", "name", "cat", "rank", "price", "season", "icon", "tier", "flag", "video", "set"],
        "rows": rows,
    }
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    with COSMETICS_INDEX_PATH.open("w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    log.info("Saved %s (%d cosmetics, %d BP seasons)", COSMETICS_INDEX_PATH, len(rows), len(out["bp_seasons"]))


def update_shop_archive(shop_data: dict[str, Any]) -> None:
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    shop_date = str(shop_data.get("date") or "")
    if not shop_date:
        return

    compact_cats: dict[str, list[dict[str, Any]]] = {}
    for cat in CORE_CATEGORY_ORDER:
        compact_cats[cat] = [
            {
                "id": it["id"],
                "name": it["name"],
                "price": it["price"],
                "badge_type": it["badge_type"],
                "badge_text": it["badge_text"],
                "out_date": it.get("out_date") or "",
                "img": it.get("fallback_img") or "",
            }
            for it in (shop_data.get("categories") or {}).get(cat, [])
        ]

    snapshot = {
        "date": shop_date,
        "date_formatted": shop_data.get("date_formatted") or shop_date,
        "counts": shop_data.get("counts") or {},
        "categories": compact_cats,
    }
    with (ARCHIVE_DIR / f"{shop_date}.json").open("w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, separators=(",", ":"))

    day_files = sorted(ARCHIVE_DIR.glob("????-??-??.json"), key=lambda p: p.stem, reverse=True)
    for stale in day_files[ARCHIVE_MAX_DAYS:]:
        try:
            stale.unlink()
        except Exception:
            pass
    day_files = day_files[:ARCHIVE_MAX_DAYS]

    index_entries = []
    for p in day_files:
        try:
            with p.open("r", encoding="utf-8") as f:
                s = json.load(f)
            index_entries.append({
                "date": s.get("date", p.stem),
                "date_formatted": s.get("date_formatted", p.stem),
                "total": (s.get("counts") or {}).get("total", 0),
                "new_today": (s.get("counts") or {}).get("new_today", 0),
            })
        except Exception:
            continue

    with (ARCHIVE_DIR / "index.json").open("w", encoding="utf-8") as f:
        json.dump({"days": index_entries}, f, ensure_ascii=False, separators=(",", ":"))
    log.info("Updated %s (%d archived days)", ARCHIVE_DIR / "index.json", len(index_entries))


# ---------------------------------------------------------------------------
# History & Wishlist Helpers
# ---------------------------------------------------------------------------

def load_history() -> dict[str, Any]:
    if HISTORY_PATH.exists():
        try:
            with HISTORY_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("last_date", "")
                data.setdefault("prev_date", "")
                data.setdefault("last_notified_date", "")
                data.setdefault("items", {})
                data.setdefault("prev_items", {})
                return data
        except Exception as exc:
            log.warning("Could not read history.json (%s); starting fresh.", exc)
    return {"last_date": "", "prev_date": "", "last_notified_date": "", "items": {}, "prev_items": {}}


def save_history(history: dict[str, Any]) -> None:
    with HISTORY_PATH.open("w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)
    log.info("Updated %s", HISTORY_PATH)


def load_repo_wishlist() -> set[str]:
    if not WISHLIST_PATH.exists():
        return set()
    try:
        with WISHLIST_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)
        items = data.get("items", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        return {str(x).strip().lower() for x in items if str(x).strip()}
    except Exception:
        return set()


def build_en_lookup(en_payload: dict[str, Any] | None) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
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
# Main Shop Build Pipeline
# ---------------------------------------------------------------------------

def build_shop_data(poll_utc_today: bool = True, build_extras: bool = True) -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=4) as pool:
        fut_ru = pool.submit(fetch_fortnite_shop, "ru", poll_utc_today)
        fut_en = pool.submit(fetch_fortnite_shop, "en", False)
        fut_fngg = pool.submit(fetch_fngg_mappings)
        fut_br = pool.submit(fetch_global_br_catalog)

        ru_payload = fut_ru.result()
        try:
            en_payload = fut_en.result()
        except Exception as exc:
            log.warning("Parallel EN shop fetch skipped: %s", exc)
            en_payload = None
        items_exact, items_norm, bundles_exact, bundles_norm = fut_fngg.result()
        raw_br_list, global_br_by_id = fut_br.result()

    shop_data_raw = ru_payload.get("data") or {}
    shop_date_iso = str(shop_data_raw.get("date") or datetime.now(timezone.utc).isoformat())
    shop_date_str = shop_date_iso[:10]
    shop_date_obj = parse_iso_date(shop_date_str) or datetime.now(timezone.utc).date()

    en_date_str = str(((en_payload or {}).get("data") or {}).get("date") or "")[:10]
    if en_payload is None or (en_date_str and en_date_str != shop_date_str):
        try:
            en_payload = fetch_fortnite_shop("en", False)
        except Exception as exc:
            log.warning("EN shop refresh skipped: %s", exc)

    en_by_offer, en_by_item_id = build_en_lookup(en_payload)
    entries = shop_data_raw.get("entries") or []
    log.info("Raw shop entries received: %d (date: %s)", len(entries), shop_date_str)

    history = load_history()
    prices_db = load_prices_db()
    same_day_rerun = history.get("last_date") == shop_date_str
    baseline_items: dict[str, Any] = (
        history.get("prev_items", {}) if same_day_rerun else history.get("items", {})
    )
    is_first_ever_history = not baseline_items and not history.get("last_date")

    categorized: dict[str, list[dict[str, Any]]] = {cat: [] for cat in ALL_CATEGORY_ORDER}
    sections_map: dict[str, dict[str, Any]] = {}
    seen_offer_ids: set[str] = set()
    seen_name_price_cat: set[tuple[str, int, str]] = set()
    new_history_items: dict[str, dict[str, Any]] = {}

    for entry_idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue

        br_items = entry.get("brItems") if isinstance(entry.get("brItems"), list) else []
        tracks = entry.get("tracks") if isinstance(entry.get("tracks"), list) else []
        cars = entry.get("cars") if isinstance(entry.get("cars"), list) else []

        is_bundle = isinstance(entry.get("bundle"), dict) and entry.get("bundle") is not None
        primary_item: dict[str, Any] | None = None
        category: str | None = None
        is_extra = False

        if br_items:
            primary_item, category = select_primary_br_item(br_items, is_bundle=is_bundle)
            if category == "kicks":
                is_extra = True
        elif cars:
            primary_item = cars[0] if isinstance(cars[0], dict) else None
            category = "cars"
            is_extra = True
        elif tracks:
            primary_item = tracks[0] if isinstance(tracks[0], dict) else None
            category = "tracks"
            is_extra = True

        if category is None:
            continue

        offer_id = str(entry.get("offerId") or "").strip()
        final_price = int(entry.get("finalPrice") or 0)
        regular_price = int(entry.get("regularPrice") or final_price)
        discount_v = max(0, regular_price - final_price) if regular_price > final_price else 0

        bundle_obj = entry.get("bundle") if is_bundle else None
        if is_bundle:
            name = str(bundle_obj.get("name") or (primary_item or {}).get("name") or "").strip()
            description = str(bundle_obj.get("info") or (primary_item or {}).get("description") or "").strip()
        elif category == "tracks" and primary_item:
            artist = str(primary_item.get("artist") or "").strip()
            title = str(primary_item.get("title") or "").strip()
            name = f"{artist} — {title}" if artist and title else (title or artist)
            description = f"Джем-трек · {artist}" if artist else "Джем-трек"
        else:
            name = str((primary_item or {}).get("name") or "").strip()
            description = str((primary_item or {}).get("description") or "").strip()

        if not name:
            continue

        dedup_tuple = (name.lower(), final_price, category)
        if (offer_id and offer_id in seen_offer_ids) or dedup_tuple in seen_name_price_cat:
            continue
        if offer_id:
            seen_offer_ids.add(offer_id)
        seen_name_price_cat.add(dedup_tuple)

        # English enrichment
        en_entry = en_by_offer.get(offer_id) if offer_id else None
        primary_cid = str((primary_item or {}).get("id") or "").strip().lower()
        en_primary = en_by_item_id.get(primary_cid)
        primary_name_en = str(en_primary.get("name") or "").strip() if isinstance(en_primary, dict) else ""

        if is_bundle and isinstance(en_entry, dict) and isinstance(en_entry.get("bundle"), dict):
            name_en = str(en_entry["bundle"].get("name") or "").strip()
            desc_en = str(en_entry["bundle"].get("info") or "").strip()
        elif isinstance(en_primary, dict):
            name_en = primary_name_en
            desc_en = str(en_primary.get("description") or "").strip()
        else:
            name_en = extract_devname_title(entry.get("devName"))
            desc_en = ""

        # Auto-learn exact single-item prices into prices_db.json
        if not is_bundle and not is_extra and final_price > 0 and primary_cid:
            prices_db["by_id"][primary_cid] = final_price
            prices_db["by_name"][name.lower()] = final_price
            if name_en:
                prices_db["by_name"][name_en.lower()] = final_price

        series_obj = primary_item.get("series") if isinstance(primary_item, dict) and isinstance(primary_item.get("series"), dict) else None
        rarity_obj = primary_item.get("rarity") if isinstance(primary_item, dict) and isinstance(primary_item.get("rarity"), dict) else None
        series_key = get_series_key(primary_item)
        rarity_key = get_rarity_key(primary_item)
        group_rank = compute_group_rank(series_key, rarity_key)

        series_name = str(series_obj.get("value") or "").strip() if series_obj else ""
        rarity_name = str(rarity_obj.get("value") or "").strip() if rarity_obj else ""
        if not series_name and rarity_key == "standardshop":
            rarity_name = "Стандартная"

        set_obj = primary_item.get("set") if isinstance(primary_item, dict) and isinstance(primary_item.get("set"), dict) else None
        set_name = str(set_obj.get("value") or set_obj.get("text") or "").strip() if set_obj else ""
        en_set_obj = en_primary.get("set") if isinstance(en_primary, dict) and isinstance(en_primary.get("set"), dict) else None
        set_name_en = str(en_set_obj.get("value") or "").strip() if en_set_obj else ""

        if is_bundle:
            nda_id = str((entry.get("newDisplayAsset") or {}).get("id") or "").strip().lower()
            track_key = f"bundle:{nda_id}" if nda_id else f"bundle:{name.lower()}"
        else:
            track_key = f"item:{primary_cid or make_safe_filename(name)}"

        prev_record = baseline_items.get(track_key)
        if prev_record is not None:
            is_new = False
            days_in_row = int(prev_record.get("days_in_row", 1)) + 1
        else:
            is_new = True
            days_in_row = 1

        if is_first_ever_history:
            in_dt = parse_iso_date(entry.get("inDate"))
            if in_dt and in_dt < shop_date_obj:
                is_new = False
                days_in_row = (shop_date_obj - in_dt).days + 1

        new_history_items[track_key] = {
            "name": name,
            "category": category,
            "days_in_row": days_in_row,
            "is_new": is_new,
        }

        exact_fngg_id, skin_fallback_fngg_id = resolve_fngg_ids(
            entry=entry,
            primary_item=primary_item,
            is_bundle=is_bundle,
            name_en=name_en,
            primary_name_en=primary_name_en,
            items_exact=items_exact,
            items_norm=items_norm,
            bundles_exact=bundles_exact,
            bundles_norm=bundles_norm,
        )
        fallback_img = resolve_fallback_image(entry, primary_item, is_bundle=is_bundle)
        fg_renders = extract_foreground_renders(entry) if is_bundle else []
        layout_bg = extract_layout_background_url(entry) if is_bundle else ""
        series_bg = resolve_series_bg(br_items, primary_item)
        colors = get_canonical_colors(series_key, rarity_key)

        hist_stats = compute_global_history_stats(
            entry=entry,
            primary_item=primary_item,
            br_items=br_items,
            global_br_by_id=global_br_by_id,
            shop_date_obj=shop_date_obj,
            is_new=is_new,
            days_in_row=days_in_row,
        )

        out_date_short, leaving_soon = format_out_date_short(entry.get("outDate"), shop_date_obj)

        items_inside: list[dict[str, Any]] = []
        cosmetic_ids: list[str] = []
        for sub in br_items:
            if not isinstance(sub, dict):
                continue
            sub_cid = str(sub.get("id") or "").strip().lower()
            if sub_cid and sub_cid not in cosmetic_ids:
                cosmetic_ids.append(sub_cid)
            if is_bundle or len(br_items) > 1:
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
                sub_en = en_by_item_id.get(sub_cid) or {}
                items_inside.append({
                    "id": sub_cid,
                    "name": str(sub.get("name") or "").strip(),
                    "name_en": str(sub_en.get("name") or "").strip(),
                    "type": sub_type_val,
                    "type_label": sub_type_display,
                    "icon": str(sub_icon).strip(),
                })

        # Layout / In-Game Section info
        layout_obj = entry.get("layout") if isinstance(entry.get("layout"), dict) else {}
        sec_id = str(layout_obj.get("id") or category).strip()
        sec_name = str(layout_obj.get("name") or CATEGORY_LABELS_RU.get(category, "Магазин")).strip()
        sec_rank = int(layout_obj.get("rank") or 0)
        sort_prio = int(entry.get("sortPriority") or 0)

        # Clean thematic color for section banner
        entry_colors = entry.get("colors") if isinstance(entry.get("colors"), dict) else {}
        raw_c1 = normalize_hex_color(entry_colors.get("color1"))
        raw_c2 = normalize_hex_color(entry_colors.get("color2"))
        sec_c1 = raw_c1 if is_clean_section_color(raw_c1) else colors["color1"]
        sec_c2 = raw_c2 if is_clean_section_color(raw_c2) else colors["color3"]

        record = {
            "id": track_key,
            "cosmetic_id": primary_cid,
            "cosmetic_ids": cosmetic_ids,
            "offer_id": offer_id,
            "name": name,
            "name_en": name_en,
            "description": description,
            "description_en": desc_en,
            "category": category,
            "category_label": CATEGORY_LABELS_RU[category],
            "is_extra": is_extra,
            "price": final_price,
            "regular_price": regular_price,
            "discount_v": discount_v,
            "is_bundle": is_bundle,
            "wide": is_bundle or category == "cars",
            "series_key": series_key,
            "series_name": series_name,
            "rarity_key": rarity_key,
            "rarity_name": rarity_name,
            "set_name": set_name,
            "set_name_en": set_name_en,
            "group_rank": group_rank,
            "sort_index": 0,
            "fngg_id": exact_fngg_id,
            "_skin_fngg_id": skin_fallback_fngg_id,
            "_fg_renders": fg_renders,
            "_layout_bg": layout_bg,
            "tile_url": "",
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
            "showcase_video": hist_stats["showcase_video"],
            "out_date": out_date_short,
            "leaving_soon": leaving_soon,
            "section_id": sec_id,
            "items_inside": items_inside,
        }
        categorized[category].append(record)

        if sec_id not in sections_map:
            sections_map[sec_id] = {
                "id": sec_id,
                "name": sec_name,
                "rank": sec_rank,
                "first_idx": entry_idx,
                "c1": sec_c1,
                "c2": sec_c2,
                "entries": [],
            }
        sections_map[sec_id]["entries"].append((sort_prio, entry_idx, track_key, is_extra, is_new))

    # Strict unified sorting in EVERY category
    all_items: list[dict[str, Any]] = []
    for cat in ALL_CATEGORY_ORDER:
        categorized[cat].sort(key=lambda x: (x["group_rank"], -x["price"], x["name"].lower()))
        for idx, item in enumerate(categorized[cat]):
            item["sort_index"] = idx
            all_items.append(item)

    materialize_all_tiles(all_items)

    # Build ordered In-Game Sections list
    sections_list: list[dict[str, Any]] = []
    for sec in sorted(sections_map.values(), key=lambda s: (-s["rank"], s["first_idx"])):
        sec["entries"].sort(key=lambda t: (-t[0], t[1]))
        item_ids = [t[2] for t in sec["entries"]]
        all_extra = all(t[3] for t in sec["entries"])
        has_new = any(t[4] for t in sec["entries"])
        sections_list.append({
            "id": sec["id"],
            "name": sec["name"],
            "is_extra": all_extra,
            "has_new": has_new,
            "c1": sec["c1"],
            "c2": sec["c2"],
            "item_ids": item_ids,
        })

    # Core new_today (excluding extra kicks/cars/tracks from core counts)
    new_today: list[dict[str, Any]] = []
    for cat in CORE_CATEGORY_ORDER:
        for item in categorized[cat]:
            if item["is_new"]:
                new_today.append(item)

    core_total = sum(len(categorized[cat]) for cat in CORE_CATEGORY_ORDER)
    extra_total = sum(len(categorized[cat]) for cat in EXTRA_CATEGORY_ORDER)
    counts = {
        "total": core_total,
        "extra_total": extra_total,
        "new_today": len(new_today),
        **{cat: len(categorized[cat]) for cat in ALL_CATEGORY_ORDER},
    }
    new_counts = {
        cat: sum(1 for item in categorized[cat] if item["is_new"])
        for cat in CORE_CATEGORY_ORDER
    }

    output_data = {
        "date": shop_date_str,
        "date_formatted": format_date_ru(shop_date_str),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "vbuck_icon": VBUCK_ICON_URL,
        "counts": counts,
        "new_counts": new_counts,
        "sections": sections_list,
        "categories": categorized,
        "new_today": new_today,
    }

    WEB_DIR.mkdir(parents=True, exist_ok=True)
    with SHOP_DATA_PATH.open("w", encoding="utf-8") as f:
        json.dump(output_data, f, ensure_ascii=False, separators=(",", ":"))
    log.info(
        "Saved %s — Core: %d (+%d extras), New: %d, Sections: %d",
        SHOP_DATA_PATH,
        core_total,
        extra_total,
        len(new_today),
        len(sections_list),
    )

    if same_day_rerun:
        updated_history = {
            "last_date": shop_date_str,
            "prev_date": history.get("prev_date", ""),
            "last_notified_date": history.get("last_notified_date", ""),
            "items": new_history_items,
            "prev_items": history.get("prev_items", {}),
        }
    else:
        updated_history = {
            "last_date": shop_date_str,
            "prev_date": history.get("last_date", ""),
            "last_notified_date": history.get("last_notified_date", ""),
            "items": new_history_items,
            "prev_items": history.get("items", {}),
        }
    save_history(updated_history)
    save_prices_db(prices_db)

    if build_extras:
        with ThreadPoolExecutor(max_workers=4) as pool:
            pool.submit(build_fx_rates, shop_date_str)
            pool.submit(build_upcoming_data, shop_date_str, prices_db)
            pool.submit(build_cosmetics_index, shop_date_str, raw_br_list, prices_db)
            pool.submit(update_shop_archive, output_data)

    return output_data


# ---------------------------------------------------------------------------
# Telegram Notification (Idempotent — zero duplicate pushes!)
# ---------------------------------------------------------------------------

def pick_top_highlights(shop_data: dict[str, Any], limit: int = 5) -> list[dict[str, Any]]:
    pool = shop_data.get("new_today") or []
    if not pool:
        pool = [
            item
            for cat in CORE_CATEGORY_ORDER
            for item in (shop_data.get("categories") or {}).get(cat, [])
        ]

    def highlight_key(item: dict[str, Any]) -> tuple[int, int, int, int]:
        btype = item.get("badge_type", "")
        tier = {"debut": 0, "vaulted": 1, "new": 2}.get(btype, 3)
        return (
            tier,
            -int(item.get("days_absent") or 0),
            int(item.get("group_rank", 16)),
            -int(item.get("price") or 0),
        )

    return sorted(pool, key=highlight_key)[:limit]


def find_wishlist_matches(shop_data: dict[str, Any]) -> list[dict[str, Any]]:
    wished = load_repo_wishlist()
    if not wished:
        return []
    matches: list[dict[str, Any]] = []
    seen: set[str] = set()
    for cat in ALL_CATEGORY_ORDER:
        for item in (shop_data.get("categories") or {}).get(cat, []):
            keys = {
                str(item.get("id") or "").lower(),
                str(item.get("cosmetic_id") or "").lower(),
                str(item.get("name") or "").lower(),
                str(item.get("name_en") or "").lower(),
                *(str(c).lower() for c in (item.get("cosmetic_ids") or [])),
            }
            if keys & wished and item["id"] not in seen:
                seen.add(item["id"])
                matches.append(item)
    return matches


def build_telegram_message(shop_data: dict[str, Any]) -> str:
    date_ru = shop_data.get("date_formatted") or shop_data.get("date", "")
    counts = shop_data.get("counts") or {}
    new_counts = shop_data.get("new_counts") or {}

    total = counts.get("total", 0)
    new_total = counts.get("new_today", 0)

    lines = [
        f"🛒 <b>Магазин Fortnite — {html.escape(date_ru)}</b>",
        "",
        f"📦 Позиций: <b>{total}</b>  |  🔥 Новинок сегодня: <b>{new_total}</b>",
    ]

    if new_total > 0:
        icons = {
            "bundles": "📦 Наборы",
            "outfits": "👕 Скины",
            "emotes": "💃 Эмоции",
            "pickaxes": "⛏ Кирки",
            "gliders": "🪂 Дельтапланы",
        }
        parts = [f"{icons[c]}: <b>{new_counts.get(c, 0)}</b>" for c in CORE_CATEGORY_ORDER if new_counts.get(c, 0) > 0]
        if parts:
            lines.append("└ " + " · ".join(parts))

    wishlist_hits = find_wishlist_matches(shop_data)
    if wishlist_hits:
        lines.append("")
        lines.append("🎯 <b>Совпадения из твоего вишлиста:</b>")
        for item in wishlist_hits[:5]:
            name = html.escape(item.get("name", ""))
            price = format_price_ru(int(item.get("price") or 0))
            lines.append(f"• <b>{name}</b> ({price} V) — уже в магазине!")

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
                tag = f"НОВОЕ ({days_absent} дн.)" if days_absent > 0 else "НОВОЕ"
            else:
                tag = item.get("badge_text", "")
            lines.append(f"• <b>{name}</b> ({price} V) — {html.escape(tag)}")

    lines.append("")
    lines.append("👇 Открой Mini App (витрина как в игре, корзина, шкафчик и видео-обзоры):")
    return "\n".join(lines)


def build_inline_keyboard(shop_date: str, chat_id: str) -> dict[str, Any] | None:
    tg_app_link = os.getenv("TG_APP_LINK", "").strip()
    webapp_url = os.getenv("WEBAPP_URL", "").strip()

    if tg_app_link:
        sep = "&" if "?" in tg_app_link else "?"
        url = f"{tg_app_link.rstrip('/')}{sep}startapp={shop_date}"
        return {"inline_keyboard": [[{"text": "🛒 Открыть магазин", "url": url}]]}

    if webapp_url:
        sep = "&" if "?" in webapp_url else "?"
        url = f"{webapp_url}{sep}v={shop_date}"
        chat_str = str(chat_id).strip()
        is_channel_or_group = chat_str.startswith("-100") or chat_str.startswith("-") or chat_str.startswith("@")
        button = {"text": "🛒 Открыть магазин", "url": url} if is_channel_or_group else {"text": "🛒 Открыть магазин", "web_app": {"url": url}}
        return {"inline_keyboard": [[button]]}

    return None


def send_telegram_notification(shop_data: dict[str, Any] | None = None, force: bool = False) -> None:
    token = os.getenv("TG_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TG_CHAT_ID", "").strip()
    if not token or not chat_id:
        raise RuntimeError("TG_BOT_TOKEN and TG_CHAT_ID environment variables are required.")

    if shop_data is None:
        if not SHOP_DATA_PATH.exists():
            raise FileNotFoundError(f"{SHOP_DATA_PATH} not found. Run --build-only first.")
        with SHOP_DATA_PATH.open("r", encoding="utf-8") as f:
            shop_data = json.load(f)

    shop_date = str(shop_data.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))

    # Anti-duplicate guard: never notify twice for the same shop date unless --force-notify
    history = load_history()
    if not force and history.get("last_notified_date") == shop_date:
        log.info("Shop date %s already notified in Telegram — skipping duplicate push.", shop_date)
        return

    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": build_telegram_message(shop_data),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    reply_markup = build_inline_keyboard(shop_date, chat_id)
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

    history["last_notified_date"] = shop_date
    save_history(history)
    log.info("Telegram notification sent to %s (message_id=%s).", chat_id, result["result"]["message_id"])


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Fortnite Hub v5.0 builder & Telegram notifier")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build-only", action="store_true", help="Build shop, tiles, upcoming, encyclopedia, rates & archive")
    mode.add_argument("--notify-only", action="store_true", help="Send Telegram notification from existing shop_data.json")
    parser.add_argument("--no-poll", action="store_true", help="Disable UTC date polling")
    parser.add_argument("--force-notify", action="store_true", help="Send notification even if already sent today")
    args = parser.parse_args()

    try:
        if args.notify_only:
            send_telegram_notification(force=args.force_notify)
        elif args.build_only:
            build_shop_data(poll_utc_today=not args.no_poll, build_extras=True)
        else:
            data = build_shop_data(poll_utc_today=not args.no_poll, build_extras=True)
            send_telegram_notification(data, force=args.force_notify)
    except Exception as exc:
        log.exception("Fatal error: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
