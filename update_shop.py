#!/usr/bin/env python3
"""
Fortnite Item Shop -> Telegram Mini App (GitHub Pages) + Telegram Channel Notifier.

Features:
- Polls fortnite-api.com/v2/shop?language=ru (plus EN enrichment) with UTC cache protection.
- Fetches BOTH fortnite.gg/api/items.json and fortnite.gg/api/bundles.json via curl_cffi (chrome124).
- Downloads original fortnite.gg bg.jpg tiles and series textures locally into web/tiles/ in parallel
  (ThreadPoolExecutor(max_workers=16)) so Telegram WebView never hits Cloudflare 403/hotlink blocks.
- Composites 1:1 in-game tiles via Pillow for bundles/items lacking a unified bg.jpg using official
  series textures or canonical Fortnite rarity/shop dark-blue (#1B6AC9 -> #0A234A) backgrounds
  (never acidic tab colors from entry['colors']).
- Strict unified (group_rank, -finalPrice, name_ru) sorting across all 5 categories.

Modes:
  python update_shop.py                # Build web/shop_data.json + web/tiles/ + history.json AND notify
  python update_shop.py --build-only   # Build data & local tiles only
  python update_shop.py --notify-only  # Send Telegram notification only
  python update_shop.py --no-poll      # Skip UTC date polling (local debug)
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
SHOP_DATA_PATH = WEB_DIR / "shop_data.json"
HISTORY_PATH = BASE_DIR / "history.json"

FORTNITE_API_SHOP_URL = "https://fortnite-api.com/v2/shop"
FORTNITE_GG_ITEMS_URL = "https://fortnite.gg/api/items.json"
FORTNITE_GG_BUNDLES_URL = "https://fortnite.gg/api/bundles.json"
FORTNITE_GG_IMG_TEMPLATE = "https://fortnite.gg/img/items/{fngg_id}/bg.jpg"
VBUCK_ICON_URL = "https://fortnite-api.com/images/vbuck.png"

POLL_MAX_ATTEMPTS = 10
POLL_INTERVAL_SECONDS = 25
HTTP_TIMEOUT = 25
DOWNLOAD_WORKERS = 16

# 276:296 aspect ratio @ 2x Retina
TILE_WIDTH = 552
TILE_HEIGHT = 592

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

# Unified group_rank hierarchy (1..17, lower = higher priority)
SERIES_GROUP_RANK: dict[str, int] = {
    "marvelseries": 1,
    "columbusseries": 2,       # Star Wars
    "dcuseries": 3,            # DC
    "platformseries": 4,       # Gaming Legends
    "creatorcollabseries": 5,  # Icon Series
    "cubeseries": 6,           # Dark Series
    "lavaseries": 7,           # Lava Series
    "frozenseries": 8,         # Frozen Series
    "shadowseries": 9,         # Shadow Series
    "slurpseries": 10,         # Slurp Series
}
OTHER_SERIES_RANK = 11

RARITY_GROUP_RANK: dict[str, int] = {
    "mythic": 12,
    "legendary": 13,
    "epic": 14,
    "rare": 15,
    "standardshop": 16,  # Modern Chapter 5-7 skins / collabs with Common or missing rarity
    "uncommon": 17,      # Classic green Uncommon
}

# Canonical in-game Fortnite radial gradient backgrounds (center -> edge)
# Strictly NO acidic entry['colors'] and NO green/gray for modern StandardShop skins!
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

# Cache pre-rendered radial gradient backgrounds by palette key
_GRADIENT_CACHE: dict[str, Image.Image] = {}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    s = hex_str.strip().lstrip("#")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def make_safe_filename(raw_id: str) -> str:
    """Produce a short, filesystem-safe, deterministic identifier."""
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
    if val in ALLOWED_SINGLE_TYPE_MAP:
        return ALLOWED_SINGLE_TYPE_MAP[val]
    if backend in ALLOWED_SINGLE_TYPE_MAP:
        return ALLOWED_SINGLE_TYPE_MAP[backend]
    return None


def get_series_key(item: dict[str, Any] | None) -> str:
    if not isinstance(item, dict):
        return ""
    series = item.get("series")
    if not isinstance(series, dict):
        return ""
    return str(series.get("backendValue") or series.get("value") or "").strip().lower()


def get_rarity_key(item: dict[str, Any] | None) -> str:
    """
    Extract normalized rarity key.
    Modern Chapter 5-7 items with 'common' or missing rarity map to 'standardshop'
    (canonical dark-blue shop background, ranked above green 'uncommon').
    """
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
    """Unified 1..17 group rank for strict sorting."""
    if series_key:
        return SERIES_GROUP_RANK.get(series_key, OTHER_SERIES_RANK)
    return RARITY_GROUP_RANK.get(rarity_key, RARITY_GROUP_RANK["standardshop"])


def get_canonical_colors(series_key: str, rarity_key: str) -> dict[str, str]:
    """Return canonical in-game palette colors (never acidic entry['colors'])."""
    key = series_key if series_key in CANONICAL_BG_PALETTES else rarity_key
    c1, c2, c3 = CANONICAL_BG_PALETTES.get(key, CANONICAL_BG_PALETTES["standardshop"])
    return {"color1": c1, "color2": c2, "color3": c3}


# ---------------------------------------------------------------------------
# HTTP Helpers (curl_cffi chrome124 + requests fallback)
# ---------------------------------------------------------------------------

def http_get_bytes(url: str, use_cffi: bool = True, timeout: int = HTTP_TIMEOUT) -> bytes | None:
    """Download raw bytes from URL using curl_cffi (chrome124) with requests fallback."""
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
    headers = {"User-Agent": "fortnite-shop-tma/3.0"}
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


def fetch_fngg_mappings() -> tuple[dict[str, str], dict[str, str]]:
    """
    Fetch BOTH https://fortnite.gg/api/items.json and https://fortnite.gg/api/bundles.json
    via curl_cffi (chrome124) with requests fallback. Keys are normalized to lowercase.
    """
    items_map: dict[str, str] = {}
    bundles_map: dict[str, str] = {}

    raw_items = http_get_json(FORTNITE_GG_ITEMS_URL, use_cffi=True)
    if isinstance(raw_items, dict):
        for k, v in raw_items.items():
            if isinstance(k, str) and v is not None:
                items_map[k.strip().lower()] = str(v)
    log.info("Loaded %d entries from fortnite.gg/api/items.json", len(items_map))

    raw_bundles = http_get_json(FORTNITE_GG_BUNDLES_URL, use_cffi=True)
    if isinstance(raw_bundles, dict):
        for k, v in raw_bundles.items():
            if not isinstance(k, str):
                continue
            kl = k.strip().lower()
            if isinstance(v, (int, str)):
                bundles_map[kl] = str(v)
            elif isinstance(v, dict):
                fngg_id = v.get("id") or v.get("itemId")
                if fngg_id is not None:
                    bundles_map[kl] = str(fngg_id)
                for alias_field in ("name", "devName", "displayAsset", "id"):
                    alias = v.get(alias_field)
                    if isinstance(alias, str) and alias.strip() and fngg_id is not None:
                        bundles_map[alias.strip().lower()] = str(fngg_id)
    elif isinstance(raw_bundles, list):
        for obj in raw_bundles:
            if not isinstance(obj, dict):
                continue
            fngg_id = obj.get("id") or obj.get("itemId")
            if fngg_id is None:
                continue
            for alias_field in ("key", "devName", "name", "displayAsset", "offerId"):
                alias = obj.get(alias_field)
                if isinstance(alias, str) and alias.strip():
                    bundles_map[alias.strip().lower()] = str(fngg_id)
    log.info("Loaded %d entries from fortnite.gg/api/bundles.json", len(bundles_map))
    return items_map, bundles_map


# ---------------------------------------------------------------------------
# Priority Selection for Bundles & Single Items
# ---------------------------------------------------------------------------

def select_primary_br_item(br_items: list[dict[str, Any]], is_bundle: bool) -> tuple[dict[str, Any] | None, str | None]:
    """
    For single items: pick primary allowed BR item (outfit -> emote -> pickaxe -> glider).
    For bundles: pick the highest-priority item (lowest group_rank) among outfits first;
    if the bundle contains no outfits, pick the highest-priority item among all items in the bundle.
    """
    if not is_bundle:
        type_prio = {"outfits": 0, "emotes": 1, "pickaxes": 2, "gliders": 3}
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

    # Bundle: verify at least one allowed BR item (outfit / emote / pickaxe / glider)
    allowed_items = [item for item in br_items if classify_br_item_type(item) is not None]
    if not allowed_items:
        return None, None

    outfits = [item for item in br_items if classify_br_item_type(item) == "outfits"]
    pool = outfits if outfits else br_items

    def item_rank_key(item: dict[str, Any]) -> tuple[int, int]:
        sk = get_series_key(item)
        rk = get_rarity_key(item)
        has_series_img = 0 if (isinstance(item.get("series"), dict) and item["series"].get("image")) else 1
        return (compute_group_rank(sk, rk), has_series_img)

    best_item = min(pool, key=item_rank_key)
    return best_item, "bundles"


def resolve_fngg_ids(
    entry: dict[str, Any],
    primary_item: dict[str, Any],
    is_bundle: bool,
    items_map: dict[str, str],
    bundles_map: dict[str, str],
) -> tuple[str | None, str | None]:
    """
    Return (exact_fngg_id, skin_fallback_fngg_id).
    - exact_fngg_id: direct match for this offer/bundle/item in fortnite.gg mappings.
    - skin_fallback_fngg_id: primary skin's fngg_id (for bundles if bundle itself isn't on fortnite.gg).
    """
    candidates: list[str] = []

    def add_variants(val: Any) -> None:
        if not isinstance(val, str) or not val.strip():
            return
        low = val.strip().lower()
        candidates.append(low)
        for prefix in ("dav2_", "da_featured_", "da_m_", "da_", "cid_"):
            if low.startswith(prefix):
                candidates.append(low[len(prefix):])
        # Extract token like [VIRTUAL]1 x ... or devName tokens
        for token in re.findall(r"[a-z0-9_]{4,}", low):
            if token not in candidates:
                candidates.append(token)

    nda = entry.get("newDisplayAsset") or {}
    add_variants(nda.get("id"))
    add_variants(nda.get("cosmeticId"))
    add_variants(entry.get("devName"))

    offer_tag = entry.get("offerTag") or {}
    add_variants(offer_tag.get("id"))

    if is_bundle:
        bundle_obj = entry.get("bundle") or {}
        add_variants(bundle_obj.get("name"))

        exact_id = None
        for cand in candidates:
            if cand in bundles_map:
                exact_id = bundles_map[cand]
                break
            if cand in items_map:
                exact_id = items_map[cand]
                break

        # Primary skin fallback ID
        skin_id_raw = str(primary_item.get("id") or "").strip().lower()
        skin_fallback = items_map.get(skin_id_raw)
        if not skin_fallback and skin_id_raw.startswith("cid_"):
            skin_fallback = items_map.get(skin_id_raw[4:])
        return exact_id, skin_fallback

    # Single item: check brItems[0].id / primary_item.id first, then displayAsset variants
    primary_id_raw = str(primary_item.get("id") or "").strip().lower()
    single_cands = [primary_id_raw]
    if primary_id_raw.startswith("cid_"):
        single_cands.append(primary_id_raw[4:])
    single_cands.extend(candidates)

    for cand in single_cands:
        if cand in items_map:
            return items_map[cand], None
    return None, None


def resolve_fallback_image(entry: dict[str, Any], primary_item: dict[str, Any] | None) -> str:
    bundle = entry.get("bundle")
    if isinstance(bundle, dict):
        b_img = bundle.get("image")
        if isinstance(b_img, str) and b_img.strip():
            return b_img.strip()

    nda = entry.get("newDisplayAsset")
    if isinstance(nda, dict):
        render_images = nda.get("renderImages") or []
        if isinstance(render_images, list):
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
        for field in ("featured", "icon", "smallIcon"):
            url = images.get(field)
            if isinstance(url, str) and url.strip():
                return url.strip()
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
# Local Tile Baking (Pillow) & Multi-threaded Downloading
# ---------------------------------------------------------------------------

def render_canonical_gradient(palette_key: str, width: int = TILE_WIDTH, height: int = TILE_HEIGHT) -> Image.Image:
    """
    Generate a smooth, canonical Fortnite radial gradient background with soft studio glow.
    Cached per palette_key for speed.
    """
    if palette_key in _GRADIENT_CACHE:
        return _GRADIENT_CACHE[palette_key].copy()

    c1_hex, c2_hex, c3_hex = CANONICAL_BG_PALETTES.get(
        palette_key, CANONICAL_BG_PALETTES["standardshop"]
    )
    c1 = hex_to_rgb(c1_hex)
    c2 = hex_to_rgb(c2_hex)
    c3 = hex_to_rgb(c3_hex)

    # Render at 1/4 resolution then upscale smoothly with BICUBIC for ultra-fast smooth gradients
    gw, gh = width // 4, height // 4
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

    # Soft studio top-center spotlight glow
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow)
    draw.ellipse(
        (int(width * 0.12), int(-height * 0.10), int(width * 0.88), int(height * 0.55)),
        fill=(255, 255, 255, 34),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(radius=48))
    bg_rgba = bg.convert("RGBA")
    bg_rgba.alpha_composite(glow)
    final_bg = bg_rgba.convert("RGB")
    _GRADIENT_CACHE[palette_key] = final_bg
    return final_bg.copy()


def load_image_from_bytes(raw: bytes) -> Image.Image | None:
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
        return im
    except Exception:
        return None


def fit_cover(im: Image.Image, width: int, height: int) -> Image.Image:
    """Resize and center-crop image to cover (width, height)."""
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
) -> Image.Image:
    """
    Composite a transparent render (e.g. bundle.image or renderImage) over the official
    downloaded series texture or canonical Fortnite rarity/shop dark-blue gradient.
    """
    palette_key = series_key if series_key in CANONICAL_BG_PALETTES else rarity_key
    if series_key and series_key in series_textures:
        bg = fit_cover(series_textures[series_key].convert("RGB"), TILE_WIDTH, TILE_HEIGHT).convert("RGBA")
    else:
        bg = render_canonical_gradient(palette_key, TILE_WIDTH, TILE_HEIGHT).convert("RGBA")

    fg = foreground_im.convert("RGBA")
    # Crop fully transparent padding around character/bundle render
    bbox = fg.getbbox()
    if bbox:
        fg = fg.crop(bbox)

    # Fit nicely inside tile (slight breathing room on top/sides, anchored near bottom)
    max_w = int(TILE_WIDTH * 0.96)
    max_h = int(TILE_HEIGHT * 0.94)
    scale = min(max_w / fg.width, max_h / fg.height)
    new_w = max(1, int(round(fg.width * scale)))
    new_h = max(1, int(round(fg.height * scale)))
    fg_resized = fg.resize((new_w, new_h), Image.Resampling.LANCZOS)

    paste_x = (TILE_WIDTH - new_w) // 2
    paste_y = max(int(TILE_HEIGHT * 0.04), TILE_HEIGHT - new_h - int(TILE_HEIGHT * 0.02))

    bg.alpha_composite(fg_resized, (paste_x, paste_y))
    return bg.convert("RGB")


def download_series_textures(items: list[dict[str, Any]]) -> dict[str, Image.Image]:
    """Download all unique official series['image'] textures locally into web/tiles/series_<key>.png."""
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
        out_path = TILES_DIR / f"series_{re.sub(r'[^a-z0-9_]+', '_', sk)}.png"
        try:
            im.save(out_path, format="PNG")
        except Exception:
            pass
        return sk, im

    with ThreadPoolExecutor(max_workers=min(8, len(unique_urls))) as pool:
        futures = [pool.submit(_fetch_one, sk, url) for sk, url in unique_urls.items()]
        for fut in as_completed(futures):
            sk, im = fut.result()
            if im is not None:
                textures[sk] = im

    log.info("Downloaded %d/%d official series textures into %s", len(textures), len(unique_urls), TILES_DIR)
    return textures


def bake_single_item_tile(
    item: dict[str, Any],
    series_textures: dict[str, Image.Image],
) -> tuple[str, str]:
    """
    Ensure a 100% valid local JPEG tile exists at web/tiles/{safe_id}.jpg:
    1. Try downloading exact fortnite.gg bg.jpg via curl_cffi (chrome124).
    2. For bundles without an exact fortnite.gg bg.jpg: composite transparent bundle.image / renderImage
       over the official series texture or canonical Fortnite dark-blue/rarity gradient via Pillow.
    3. If bundle.image unavailable, try primary skin's fortnite.gg bg.jpg.
    4. Final fallback: composite fallback_img onto canonical gradient via Pillow (or pure canonical gradient).
    Returns (item_id, relative_tile_url).
    """
    safe_id = make_safe_filename(item["id"])
    tile_path = TILES_DIR / f"{safe_id}.jpg"
    rel_url = f"tiles/{safe_id}.jpg"

    exact_fngg_id = item.get("fngg_id")
    skin_fallback_fngg_id = item.get("_skin_fngg_id")
    fallback_img_url = item.get("fallback_img") or ""
    is_bundle = bool(item.get("is_bundle"))
    series_key = item.get("series_key") or ""
    rarity_key = item.get("rarity_key") or "standardshop"

    # Step 1: Exact fortnite.gg bg.jpg
    if exact_fngg_id:
        bg_url = FORTNITE_GG_IMG_TEMPLATE.format(fngg_id=exact_fngg_id)
        raw = http_get_bytes(bg_url, use_cffi=True)
        if raw:
            im = load_image_from_bytes(raw)
            if im is not None:
                im.convert("RGB").save(tile_path, format="JPEG", quality=90, optimize=True)
                return item["id"], rel_url

    # Step 2: For bundles without exact bg.jpg, prefer compositing group bundle.image/renderImage via Pillow
    if is_bundle and fallback_img_url:
        raw_fg = http_get_bytes(fallback_img_url, use_cffi=False)
        if raw_fg:
            fg_im = load_image_from_bytes(raw_fg)
            if fg_im is not None:
                baked = compose_ingame_tile(fg_im, series_key, rarity_key, series_textures)
                baked.save(tile_path, format="JPEG", quality=90, optimize=True)
                return item["id"], rel_url

    # Step 3: Bundle fallback to main skin's fortnite.gg bg.jpg
    if is_bundle and skin_fallback_fngg_id:
        bg_url = FORTNITE_GG_IMG_TEMPLATE.format(fngg_id=skin_fallback_fngg_id)
        raw = http_get_bytes(bg_url, use_cffi=True)
        if raw:
            im = load_image_from_bytes(raw)
            if im is not None:
                im.convert("RGB").save(tile_path, format="JPEG", quality=90, optimize=True)
                return item["id"], rel_url

    # Step 4: Single item (or remaining bundle) Pillow composite from fallback_img
    if fallback_img_url:
        raw_fg = http_get_bytes(fallback_img_url, use_cffi=False)
        if raw_fg:
            fg_im = load_image_from_bytes(raw_fg)
            if fg_im is not None:
                baked = compose_ingame_tile(fg_im, series_key, rarity_key, series_textures)
                baked.save(tile_path, format="JPEG", quality=90, optimize=True)
                return item["id"], rel_url

    # Step 5: Emergency canonical background tile so no broken image ever appears
    palette_key = series_key if series_key in CANONICAL_BG_PALETTES else rarity_key
    bg = render_canonical_gradient(palette_key, TILE_WIDTH, TILE_HEIGHT)
    bg.save(tile_path, format="JPEG", quality=88, optimize=True)
    return item["id"], rel_url


def materialize_all_tiles(all_items: list[dict[str, Any]]) -> None:
    """Clean web/tiles/, download series textures, and bake/download all item tiles in parallel."""
    if TILES_DIR.exists():
        shutil.rmtree(TILES_DIR)
    TILES_DIR.mkdir(parents=True, exist_ok=True)

    series_textures = download_series_textures(all_items)

    # Deduplicate by item['id'] just in case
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
                log.warning("Tile generation failed for an item: %s", exc)

    for item in all_items:
        item["tile_url"] = tile_map.get(item["id"], "")
        item.pop("_skin_fngg_id", None)

    log.info("Materialized %d local tiles in %s", len(tile_map), TILES_DIR)


# ---------------------------------------------------------------------------
# History & Badge Analytics
# ---------------------------------------------------------------------------

def compute_history_stats(
    entry: dict[str, Any],
    primary_item: dict[str, Any] | None,
    br_items: list[dict[str, Any]],
    shop_date_obj: date,
    is_new: bool,
    days_in_row: int,
) -> dict[str, Any]:
    all_dates: set[date] = set()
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

    streak_cutoff = shop_date_obj
    if not is_new and days_in_row > 1:
        streak_cutoff = shop_date_obj - timedelta(days=days_in_row - 1)

    past_before_streak = [d for d in sorted_dates if d < streak_cutoff]

    if sorted_dates:
        first_release = sorted_dates[0].isoformat()
    elif in_date_obj:
        first_release = in_date_obj.isoformat()
    else:
        first_release = shop_date_obj.isoformat()

    is_debut = False
    if len(sorted_dates) <= 1 and not past_before_today:
        if in_date_obj is None or in_date_obj >= shop_date_obj:
            is_debut = True
        elif not sorted_dates:
            is_debut = in_date_obj == shop_date_obj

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

def build_shop_data(poll_utc_today: bool = True) -> dict[str, Any]:
    ru_payload = fetch_fortnite_shop(language="ru", poll_utc_today=poll_utc_today)

    en_payload = None
    try:
        en_payload = fetch_fortnite_shop(language="en", poll_utc_today=False)
    except Exception as exc:
        log.warning("Optional EN shop fetch skipped: %s", exc)

    en_by_offer, en_by_item_id = build_en_lookup(en_payload)
    items_map, bundles_map = fetch_fngg_mappings()

    shop_data_raw = ru_payload.get("data") or {}
    shop_date_iso = str(shop_data_raw.get("date") or datetime.now(timezone.utc).isoformat())
    shop_date_str = shop_date_iso[:10]
    shop_date_obj = parse_iso_date(shop_date_str) or datetime.now(timezone.utc).date()

    entries = shop_data_raw.get("entries") or []
    log.info("Raw shop entries received: %d (date: %s)", len(entries), shop_date_str)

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

        br_items = entry.get("brItems")
        if not isinstance(br_items, list) or not br_items:
            continue

        is_bundle = isinstance(entry.get("bundle"), dict) and entry.get("bundle") is not None
        primary_item, category = select_primary_br_item(br_items, is_bundle=is_bundle)
        if primary_item is None or category is None:
            continue

        offer_id = str(entry.get("offerId") or "").strip()
        final_price = int(entry.get("finalPrice") or 0)
        regular_price = int(entry.get("regularPrice") or final_price)

        bundle_obj = entry.get("bundle") if is_bundle else None
        if is_bundle:
            name = str(bundle_obj.get("name") or primary_item.get("name") or "").strip()
            description = str(bundle_obj.get("info") or primary_item.get("description") or "").strip()
        else:
            name = str(primary_item.get("name") or "").strip()
            description = str(primary_item.get("description") or "").strip()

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

        # Series, Rarity & Unified group_rank (computed from highest-priority item in bundle/offer)
        series_obj = primary_item.get("series") if isinstance(primary_item.get("series"), dict) else None
        rarity_obj = primary_item.get("rarity") if isinstance(primary_item.get("rarity"), dict) else None
        series_key = get_series_key(primary_item)
        rarity_key = get_rarity_key(primary_item)
        group_rank = compute_group_rank(series_key, rarity_key)

        series_name = str(series_obj.get("value") or "").strip() if series_obj else ""
        rarity_name = str(rarity_obj.get("value") or "").strip() if rarity_obj else ""
        if not series_name and rarity_key == "standardshop":
            rarity_name = "Стандартная"

        set_obj = primary_item.get("set") if isinstance(primary_item.get("set"), dict) else None
        set_name = str(set_obj.get("value") or set_obj.get("text") or "").strip() if set_obj else ""
        en_set_obj = en_primary.get("set") if isinstance(en_primary, dict) and isinstance(en_primary.get("set"), dict) else None
        set_name_en = str(en_set_obj.get("value") or "").strip() if en_set_obj else ""

        if is_bundle:
            nda_id = str((entry.get("newDisplayAsset") or {}).get("id") or "").strip().lower()
            track_key = f"bundle:{nda_id}" if nda_id else f"bundle:{name.lower()}"
        else:
            track_key = f"item:{str(primary_item.get('id') or name).strip().lower()}"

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
            items_map=items_map,
            bundles_map=bundles_map,
        )
        fallback_img = resolve_fallback_image(entry, primary_item)
        series_bg = resolve_series_bg(br_items, primary_item)
        colors = get_canonical_colors(series_key, rarity_key)

        hist_stats = compute_history_stats(
            entry=entry,
            primary_item=primary_item,
            br_items=br_items,
            shop_date_obj=shop_date_obj,
            is_new=is_new,
            days_in_row=days_in_row,
        )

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

        categorized[category].append({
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
            "group_rank": group_rank,
            "sort_index": 0,
            "fngg_id": exact_fngg_id,
            "_skin_fngg_id": skin_fallback_fngg_id,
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
            "items_inside": items_inside,
        })

    # Strict unified sorting in EVERY category: (group_rank, -finalPrice, name_ru)
    all_items: list[dict[str, Any]] = []
    for cat in CATEGORY_ORDER:
        categorized[cat].sort(
            key=lambda x: (
                x["group_rank"],
                -x["price"],
                x["name"].lower(),
            )
        )
        for idx, item in enumerate(categorized[cat]):
            item["sort_index"] = idx
            all_items.append(item)

    # Download & bake 100% local tiles into web/tiles/
    materialize_all_tiles(all_items)

    # Virtual 6th list: new_today strictly preserving category order and sort_index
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
    pool = shop_data.get("new_today") or []
    if not pool:
        pool = [
            item
            for cat in CATEGORY_ORDER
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
        icons = {
            "bundles": "📦 Наборы",
            "outfits": "👕 Скины",
            "emotes": "💃 Эмоции",
            "pickaxes": "⛏ Кирки",
            "gliders": "🪂 Дельтапланы",
        }
        parts = [f"{icons[c]}: <b>{new_counts.get(c, 0)}</b>" for c in CATEGORY_ORDER if new_counts.get(c, 0) > 0]
        if parts:
            lines.append("└ " + " · ".join(parts))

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
        raise RuntimeError("TG_BOT_TOKEN and TG_CHAT_ID environment variables are required.")

    if shop_data is None:
        if not SHOP_DATA_PATH.exists():
            raise FileNotFoundError(f"{SHOP_DATA_PATH} not found. Run --build-only first.")
        with SHOP_DATA_PATH.open("r", encoding="utf-8") as f:
            shop_data = json.load(f)

    shop_date = str(shop_data.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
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

    log.info("Telegram notification sent to %s (message_id=%s).", chat_id, result["result"]["message_id"])


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Fortnite Shop TMA builder & Telegram notifier")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build-only", action="store_true", help="Build web/shop_data.json, web/tiles/ and history.json")
    mode.add_argument("--notify-only", action="store_true", help="Send Telegram notification from existing shop_data.json")
    parser.add_argument("--no-poll", action="store_true", help="Disable UTC date polling")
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
