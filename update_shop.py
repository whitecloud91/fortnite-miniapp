#!/usr/bin/env python3
"""
Fortnite Hub — Automated Daily Shop Collector, Tile Baker & Telegram Notifier.
Zero Epic Games login / Device Auth required (100% ban-safe public APIs).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import hashlib
import html
import io
import json
import logging
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageOps

try:
    from curl_cffi import requests as cffi_requests  # type: ignore

    HAS_CURL_CFFI = True
except ImportError:
    cffi_requests = None
    HAS_CURL_CFFI = False

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("fortnite_hub")

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
TILES_DIR = WEB_DIR / "tiles"
ARCHIVE_DIR = WEB_DIR / "archive"

HISTORY_FILE = BASE_DIR / "history.json"
PRICES_DB_FILE = BASE_DIR / "prices_db.json"
WISHLIST_FILE = BASE_DIR / "wishlist.json"

SHOP_DATA_FILE = WEB_DIR / "shop_data.json"
COSMETICS_INDEX_FILE = WEB_DIR / "cosmetics_index.json"
UPCOMING_DATA_FILE = WEB_DIR / "upcoming_data.json"
RATES_FILE = WEB_DIR / "rates.json"
ARCHIVE_INDEX_FILE = ARCHIVE_DIR / "index.json"

URL_SHOP_RU = "https://fortnite-api.com/v2/shop?language=ru"
URL_SHOP_EN = "https://fortnite-api.com/v2/shop?language=en"
URL_COSMETICS_BR = "https://fortnite-api.com/v2/cosmetics/br?language=ru"
URL_COSMETICS_NEW = "https://fortnite-api.com/v2/cosmetics/new?language=ru"
URL_FNGG_ITEMS = "https://fortnite.gg/api/items.json"
URL_FNGG_BUNDLES = "https://fortnite.gg/api/bundles.json"
URL_RATES = "https://open.er-api.com/v6/latest/USD"

TILE_SINGLE_SIZE = (384, 440)
TILE_BUNDLE_SIZE = (768, 440)
MAX_ARCHIVE_DAYS = 30
DEBUT_MAX_ADDED_DAYS = 45

POLL_MAX_ATTEMPTS = int(os.environ.get("SHOP_POLL_ATTEMPTS", "10"))
POLL_INTERVAL_SEC = int(os.environ.get("SHOP_POLL_INTERVAL", "25"))

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

# Canonical Fortnite deep-blue & series fallback palettes (no acid entry.colors)
CANONICAL_BG_TOP = (27, 106, 201)     # #1B6AC9
CANONICAL_BG_BOT = (10, 35, 74)       # #0A234A

SERIES_FALLBACK_GRADIENTS: Dict[str, Tuple[Tuple[int, int, int], Tuple[int, int, int]]] = {
    "marvel": ((166, 27, 34), (72, 11, 18)),
    "dc": ((35, 78, 152), (14, 29, 68)),
    "starwars": ((28, 63, 128), (9, 17, 42)),
    "icon": ((23, 137, 158), (11, 47, 74)),
    "gaming": ((75, 58, 158), (27, 19, 69)),
    "shadow": ((64, 52, 92), (19, 16, 30)),
    "slurp": ((22, 138, 178), (10, 52, 82)),
    "lava": ((176, 62, 24), (66, 20, 12)),
    "frozen": ((74, 156, 212), (24, 62, 104)),
    "dark": ((124, 42, 164), (42, 14, 68)),
    "creatorcollab": ((23, 137, 158), (11, 47, 74)),
    "legendary": ((184, 104, 34), (78, 38, 14)),
    "epic": ((128, 56, 178), (48, 20, 78)),
    "rare": ((34, 114, 204), (13, 44, 92)),
    "uncommon": ((54, 142, 68), (18, 58, 30)),
}

SECTION_PALETTES: List[Tuple[str, str]] = [
    ("#1e3a6e", "#102040"),
    ("#3b2667", "#1c1338"),
    ("#164e63", "#0c2838"),
    ("#5c2434", "#2a111a"),
    ("#1f4d3a", "#0f271f"),
    ("#4c3219", "#24170c"),
    ("#253766", "#131c38"),
    ("#4a2559", "#23122d"),
]

RU_MONTHS_GEN = [
    "", "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]

DEFAULT_RATES = {
    "updated": "",
    "USD_RUB": 92.0,
    "USD_TRY": 36.5,
    "TRY_RUB": round(92.0 / 36.5, 4),
}

_thread_local = threading.local()
_bg_cache: Dict[str, Optional[Image.Image]] = {}
_bg_cache_lock = threading.Lock()


def get_http_session() -> requests.Session:
    sess = getattr(_thread_local, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json, */*"})
        _thread_local.session = sess
    return sess


def fetch_bytes(url: str, use_cffi: bool = False, timeout: int = 25) -> Optional[bytes]:
    if not url:
        return None
    if use_cffi and HAS_CURL_CFFI and cffi_requests is not None:
        try:
            resp = cffi_requests.get(
                url,
                impersonate="chrome124",
                timeout=timeout,
                headers={"Referer": "https://fortnite.gg/"},
            )
            if resp.status_code == 200 and resp.content:
                return resp.content
        except Exception as exc:
            log.debug("curl_cffi fetch failed for %s: %s", url, exc)
    try:
        sess = get_http_session()
        headers = {"Referer": "https://fortnite.gg/"} if "fortnite.gg" in url else {}
        resp = sess.get(url, timeout=timeout, headers=headers)
        if resp.status_code == 200 and resp.content:
            return resp.content
    except Exception as exc:
        log.debug("requests fetch failed for %s: %s", url, exc)
    return None


def fetch_json(url: str, use_cffi: bool = False, timeout: int = 35) -> Optional[Any]:
    raw = fetch_bytes(url, use_cffi=use_cffi, timeout=timeout)
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception as exc:
        log.warning("JSON decode failed for %s: %s", url, exc)
        return None


def load_json_file(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        log.warning("Failed to load %s: %s", path, exc)
        return default


def save_json_file(path: Path, data: Any, compact: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        if compact:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


def normalize_name(name: str) -> str:
    if not name:
        return ""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def extract_dev_name_clean(dev_name: str) -> str:
    """Extract clean English name from '[VIRTUAL]1 x Cool Skin for 1200 MtxCurrency'."""
    if not dev_name:
        return ""
    cleaned = re.sub(r"^\[VIRTUAL\]\s*\d+\s*x\s*", "", dev_name, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+for\s+\d+\s+MtxCurrency.*$", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.split(",")[0].strip()
    return cleaned


def parse_iso_date(value: Optional[str]) -> Optional[dt.date]:
    if not value or not isinstance(value, str):
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", value.strip())
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def format_ru_date(date_str: str) -> str:
    d = parse_iso_date(date_str)
    if not d:
        return date_str
    return f"{d.day:02d} {RU_MONTHS_GEN[d.month]} {d.year}"


def sanitize_filename(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", raw)
    if len(cleaned) > 64:
        digest = hashlib.md5(raw.encode("utf-8")).hexdigest()[:10]
        cleaned = f"{cleaned[:50]}_{digest}"
    return cleaned or "tile"


# ---------------------------------------------------------------------------
# Data Fetchers
# ---------------------------------------------------------------------------

def fetch_shop_ru_with_polling(
    target_utc_date: Optional[dt.date] = None,
    max_attempts: int = POLL_MAX_ATTEMPTS,
    interval_sec: int = POLL_INTERVAL_SEC,
) -> Dict[str, Any]:
    """Poll fortnite-api RU shop up to max_attempts x interval_sec until data.date == UTC today."""
    today_utc = target_utc_date or dt.datetime.now(dt.timezone.utc).date()
    today_str = today_utc.isoformat()
    last_payload: Optional[Dict[str, Any]] = None

    for attempt in range(1, max(1, max_attempts) + 1):
        payload = fetch_json(URL_SHOP_RU, use_cffi=False, timeout=30)
        if isinstance(payload, dict) and payload.get("data"):
            last_payload = payload
            shop_date = parse_iso_date(payload["data"].get("date"))
            if shop_date == today_utc:
                log.info("RU shop matched UTC date %s on attempt %d/%d", today_str, attempt, max_attempts)
                return payload
            log.info(
                "RU shop date is %s (waiting for %s), attempt %d/%d",
                shop_date,
                today_str,
                attempt,
                max_attempts,
            )
        else:
            log.warning("RU shop fetch failed on attempt %d/%d", attempt, max_attempts)

        if attempt < max_attempts:
            time.sleep(interval_sec)

    if last_payload is not None:
        log.warning("Proceeding with latest available RU shop after %d polling attempts", max_attempts)
        return last_payload
    raise RuntimeError("Failed to fetch Fortnite shop from fortnite-api.com")


def fetch_rates() -> Dict[str, Any]:
    existing = load_json_file(RATES_FILE, DEFAULT_RATES.copy())
    payload = fetch_json(URL_RATES, use_cffi=False, timeout=20)
    if isinstance(payload, dict) and isinstance(payload.get("rates"), dict):
        rates = payload["rates"]
        usd_rub = float(rates.get("RUB") or existing.get("USD_RUB") or DEFAULT_RATES["USD_RUB"])
        usd_try = float(rates.get("TRY") or existing.get("USD_TRY") or DEFAULT_RATES["USD_TRY"])
        try_rub = round(usd_rub / usd_try, 4) if usd_try > 0 else DEFAULT_RATES["TRY_RUB"]
        return {
            "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "USD_RUB": round(usd_rub, 4),
            "USD_TRY": round(usd_try, 4),
            "TRY_RUB": try_rub,
        }
    log.warning("Using cached/default exchange rates")
    if not existing.get("TRY_RUB") and existing.get("USD_TRY"):
        existing["TRY_RUB"] = round(existing["USD_RUB"] / existing["USD_TRY"], 4)
    return existing


def build_fngg_lookup(items_raw: Any, bundles_raw: Any) -> Dict[str, Dict[str, str]]:
    """
    Build tolerant lookup maps for fortnite.gg IDs from items.json & bundles.json.
    Supports dict-of-dicts, dict-of-ids, and list-of-dicts API formats.
    """
    by_id: Dict[str, str] = {}
    by_name: Dict[str, str] = {}

    def ingest(raw: Any) -> None:
        if not raw:
            return
        if isinstance(raw, dict):
            for key, val in raw.items():
                key_str = str(key).strip()
                if isinstance(val, dict):
                    fngg_id = str(val.get("id") or val.get("fnggId") or key_str).strip()
                    cosmetic_id = str(
                        val.get("cosmeticId")
                        or val.get("iid")
                        or val.get("cid")
                        or (key_str if not key_str.isdigit() else "")
                    ).strip()
                    # Handle case where dict key is cosmetic_id and val['id'] is numeric fngg_id
                    if key_str.isdigit():
                        fngg_id = key_str
                        if isinstance(val.get("id"), str) and not val["id"].isdigit():
                            cosmetic_id = val["id"].strip()
                    elif fngg_id.isdigit():
                        cosmetic_id = cosmetic_id or key_str
                    if fngg_id and fngg_id.isdigit():
                        if cosmetic_id:
                            by_id[cosmetic_id.lower()] = fngg_id
                        for extra_key in ("displayAsset", "da", "offerId", "bundleId"):
                            ev = val.get(extra_key)
                            if isinstance(ev, str) and ev.strip():
                                by_id[ev.strip().lower()] = fngg_id
                        name = val.get("name") or val.get("title")
                        if isinstance(name, str) and name.strip():
                            norm = normalize_name(name)
                            if norm and norm not in by_name:
                                by_name[norm] = fngg_id
                elif isinstance(val, (int, str)):
                    # Format: {"CID_001_...": 12345} or {"12345": "Cool Skin"}
                    val_str = str(val).strip()
                    if val_str.isdigit() and not key_str.isdigit():
                        by_id[key_str.lower()] = val_str
                    elif key_str.isdigit() and val_str:
                        if "_" in val_str and " " not in val_str:
                            by_id[val_str.lower()] = key_str
                        else:
                            norm = normalize_name(val_str)
                            if norm and norm not in by_name:
                                by_name[norm] = key_str
        elif isinstance(raw, list):
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                fngg_id = str(entry.get("fnggId") or entry.get("iid") or entry.get("id") or "").strip()
                if not fngg_id.isdigit():
                    continue
                for cid_key in ("cosmeticId", "cid", "backendId", "displayAsset", "offerId"):
                    cv = entry.get(cid_key)
                    if isinstance(cv, str) and cv.strip():
                        by_id[cv.strip().lower()] = fngg_id
                name = entry.get("name") or entry.get("title")
                if isinstance(name, str) and name.strip():
                    norm = normalize_name(name)
                    if norm and norm not in by_name:
                        by_name[norm] = fngg_id

    ingest(items_raw)
    ingest(bundles_raw)
    log.info("Loaded fortnite.gg lookup: %d IDs, %d normalized names", len(by_id), len(by_name))
    return {"by_id": by_id, "by_name": by_name}


def resolve_fngg_id(
    lookup: Dict[str, Dict[str, str]],
    candidate_ids: List[str],
    candidate_names: List[str],
) -> Optional[str]:
    by_id = lookup["by_id"]
    by_name = lookup["by_name"]
    for cid in candidate_ids:
        if cid:
            hit = by_id.get(cid.strip().lower())
            if hit:
                return hit
    for name in candidate_names:
        norm = normalize_name(name)
        if norm:
            hit = by_name.get(norm)
            if hit:
                return hit
    return None


# ---------------------------------------------------------------------------
# Cosmetics Classification & Metadata Helpers
# ---------------------------------------------------------------------------

def classify_source_tag(item: Dict[str, Any]) -> str:
    """
    Determine item acquisition source from gameplayTags / description / shopHistory:
    'bp' | 'crew' | 'pack' | 'excl' | 'shop'
    """
    tags = [str(t).lower() for t in (item.get("gameplayTags") or [])]
    tags_joined = " ".join(tags)
    desc = str(item.get("description") or "").lower()
    intro = item.get("introduction") or {}
    intro_text = str(intro.get("text") or "").lower()

    if (
        "battlepass" in tags_joined
        or "cosmetics.source.season" in tags_joined and "battlepass" in tags_joined
        or "боевого пропуска" in desc
        or "боевой пропуск" in desc
        or "боевого пропуска" in intro_text
    ):
        return "bp"

    if (
        "crewpack" in tags_joined
        or "fortnitecrew" in tags_joined
        or "отряда fortnite" in desc
        or "отряд fortnite" in desc
    ):
        return "crew"

    if (
        "starterpack" in tags_joined
        or "source.rmt" in tags_joined
        or "realmoney" in tags_joined
        or "challengebundle" in tags_joined
        or "levelupquest" in tags_joined
        or "стартовый набор" in desc
    ):
        return "pack"

    if (
        "source.promo" in tags_joined
        or "source.platform" in tags_joined
        or "source.event" in tags_joined
        or "rebootrally" in tags_joined
        or "fncs" in tags_joined
        or "twitch" in tags_joined
        or "exclusive" in tags_joined
    ):
        if not item.get("shopHistory"):
            return "excl"

    return "shop"


def format_season_code(item: Dict[str, Any]) -> str:
    intro = item.get("introduction") or {}
    ch = str(intro.get("chapter") or "").strip()
    se = str(intro.get("season") or "").strip()
    if not ch and not se:
        return ""
    if ch.upper() == "OG":
        return f"OG С{se}" if se else "OG"
    if ch and se:
        return f"Г{ch}С{se}"
    return ch or se


def map_cosmetic_type(type_val: str, backend_val: str = "") -> str:
    t = (type_val or "").lower()
    b = (backend_val or "").lower()
    if t in ("outfit", "character") or "character" in b:
        return "outfit"
    if t in ("emote", "dance", "emoji", "spray", "toy") or "dance" in b:
        return "emote"
    if t in ("pickaxe",) or "pickaxe" in b:
        return "pickaxe"
    if t in ("glider",) or "glider" in b:
        return "glider"
    if t in ("backpack", "backbling") or "backpack" in b:
        return "backpack"
    if t in ("wrap",) or "wrap" in b:
        return "wrap"
    if t in ("shoe", "shoes", "kicks") or "shoes" in b:
        return "kicks"
    if t in ("music", "jamtrack", "track") or "music" in b:
        return "track"
    if t in ("car", "vehicle", "body", "wheels", "decal", "boost", "drift") or "vehicle" in b:
        return "car"
    if t in ("bundle",):
        return "bundle"
    return "other"


def is_entry_extra(entry: Dict[str, Any], primary_type: str) -> bool:
    """Mark kicks (shoes), cars (vehicles), and jam tracks as is_extra=True."""
    if primary_type in ("kicks", "car", "track"):
        return True
    br_items = entry.get("brItems") or []
    tracks = entry.get("tracks") or []
    cars = entry.get("cars") or []
    if not br_items and (tracks or cars):
        return True
    if br_items and all(
        map_cosmetic_type(
            (bi.get("type") or {}).get("value", ""),
            (bi.get("type") or {}).get("backendValue", ""),
        )
        == "kicks"
        for bi in br_items
    ):
        return True
    layout = entry.get("layout") or {}
    layout_id = str(layout.get("id") or "").lower()
    if any(k in layout_id for k in ("jamtrack", "kicks", "shoes", "vehicle", "carbody", "rocketleague")):
        if not br_items or primary_type in ("kicks", "car", "track"):
            return True
    return False


def get_rarity_and_series(item: Optional[Dict[str, Any]]) -> Tuple[str, str, str, Optional[str]]:
    """Return (rarity_value, series_value, series_display, series_image_url)."""
    if not item:
        return ("rare", "", "", None)
    rarity_obj = item.get("rarity") or {}
    rarity_val = str(rarity_obj.get("value") or "rare").lower()
    series_obj = item.get("series") or {}
    series_val = str(series_obj.get("backendValue") or series_obj.get("value") or "").lower()
    series_disp = str(series_obj.get("value") or "")
    series_img = series_obj.get("image")
    # Normalize backend series strings like "MarvelSeries" -> "marvel"
    series_norm = re.sub(r"series$", "", series_val).strip()
    return (rarity_val, series_norm, series_disp, series_img)


def get_group_rank(is_bundle: bool, series_norm: str, rarity_val: str) -> int:
    """Lower rank appears higher in sorted category lists."""
    if is_bundle:
        return 0
    if series_norm:
        return 1
    ranks = {
        "mythic": 2,
        "legendary": 3,
        "epic": 4,
        "rare": 5,
        "uncommon": 6,
        "common": 7,
    }
    return ranks.get(rarity_val, 5)


def pick_section_colors(section_id: str, section_name: str) -> Tuple[str, str]:
    seed = f"{section_id}:{section_name}".lower()
    if "star wars" in seed or "звёздные войны" in seed or "звездные войны" in seed:
        return ("#1b2f5c", "#0b1429")
    if "marvel" in seed:
        return ("#6e1b26", "#2c0b12")
    if "dc" in seed:
        return ("#1c386e", "#0c1833")
    if "icon" in seed or "звёздн" in seed or "звездн" in seed or "drake" in seed or "эминем" in seed or "eminem" in seed:
        return ("#15576b", "#0b2938")
    if "winter" in seed or "зимн" in seed or "frozen" in seed:
        return ("#21537a", "#0f2740")
    if "hololive" in seed or "anime" in seed or "аниме" in seed:
        return ("#24567c", "#14274f")
    idx = int(hashlib.md5(seed.encode("utf-8")).hexdigest()[:8], 16) % len(SECTION_PALETTES)
    return SECTION_PALETTES[idx]


# ---------------------------------------------------------------------------
# Pillow Tile Baker (16 threads, zero empty bundle backgrounds)
# ---------------------------------------------------------------------------

def make_vertical_gradient(
    size: Tuple[int, int],
    top_rgb: Tuple[int, int, int],
    bot_rgb: Tuple[int, int, int],
) -> Image.Image:
    w, h = size
    grad = Image.new("RGB", (1, h))
    pixels = []
    denom = max(1, h - 1)
    for y in range(h):
        t = y / denom
        r = int(top_rgb[0] + (bot_rgb[0] - top_rgb[0]) * t)
        g = int(top_rgb[1] + (bot_rgb[1] - top_rgb[1]) * t)
        b = int(top_rgb[2] + (bot_rgb[2] - top_rgb[2]) * t)
        pixels.append((r, g, b))
    grad.putdata(pixels)
    return grad.resize((w, h), Image.Resampling.BILINEAR)


def apply_bottom_legibility_fade(img: Image.Image) -> Image.Image:
    """Soft bottom dark gradient without harsh borders for crisp text overlay."""
    w, h = img.size
    fade_h = int(h * 0.42)
    overlay = Image.new("RGBA", (1, fade_h))
    px = []
    denom = max(1, fade_h - 1)
    for y in range(fade_h):
        t = (y / denom) ** 1.4
        alpha = int(175 * t)
        px.append((6, 11, 24, alpha))
    overlay.putdata(px)
    overlay = overlay.resize((w, fade_h), Image.Resampling.BILINEAR)
    base = img.convert("RGBA")
    base.alpha_composite(overlay, (0, h - fade_h))
    return base


def download_pil_image(url: Optional[str], use_cffi: bool = False) -> Optional[Image.Image]:
    if not url:
        return None
    raw = fetch_bytes(url, use_cffi=use_cffi, timeout=20)
    if not raw:
        return None
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
        return im
    except Exception as exc:
        log.debug("Invalid image from %s: %s", url, exc)
        return None


def get_cached_bg_texture(url: Optional[str]) -> Optional[Image.Image]:
    if not url:
        return None
    with _bg_cache_lock:
        if url in _bg_cache:
            cached = _bg_cache[url]
            return cached.copy() if cached is not None else None
    im = download_pil_image(url, use_cffi=False)
    with _bg_cache_lock:
        _bg_cache[url] = im
    return im.copy() if im is not None else None


def extract_bundle_foreground_urls(entry: Dict[str, Any]) -> List[str]:
    """
    CRITICAL RULE: Never confuse layout.background with foreground render!
    Foreground render comes STRICTLY from bundle.image and newDisplayAsset.renderImages
    (excluding anything labeled background), with secondary fallback to brItems icons.
    """
    urls: List[str] = []
    bundle = entry.get("bundle") or {}
    if isinstance(bundle.get("image"), str) and bundle["image"].strip():
        urls.append(bundle["image"].strip())

    nda = entry.get("newDisplayAsset") or {}
    render_images = nda.get("renderImages") or []
    # Prioritize non-background render images
    for ri in render_images:
        if not isinstance(ri, dict):
            continue
        img_url = ri.get("image")
        tag = str(ri.get("productTag") or "").lower()
        if isinstance(img_url, str) and img_url.strip() and "background" not in tag:
            if img_url.strip() not in urls:
                urls.append(img_url.strip())

    # Material instances OfferImage (strictly never Background)
    for mi in nda.get("materialInstances") or []:
        if not isinstance(mi, dict):
            continue
        images = mi.get("images") or {}
        for k in ("OfferImage", "Featured", "Image"):
            u = images.get(k)
            if isinstance(u, str) and u.strip() and u.strip() not in urls:
                urls.append(u.strip())

    return urls


def extract_single_portrait_urls(entry: Dict[str, Any]) -> List[str]:
    """Uniform portrait scale: prioritize brItems.images.icon over full-body featured renders."""
    urls: List[str] = []
    br_items = entry.get("brItems") or []
    if br_items:
        imgs = (br_items[0].get("images") or {})
        for key in ("icon", "smallIcon", "featured"):
            u = imgs.get(key)
            if isinstance(u, str) and u.strip() and u.strip() not in urls:
                urls.append(u.strip())

    for key_list in ("tracks", "cars", "instruments", "legoKits"):
        arr = entry.get(key_list) or []
        if arr and isinstance(arr[0], dict):
            u = arr[0].get("albumArt") or (arr[0].get("images") or {}).get("icon") or (arr[0].get("images") or {}).get("large") or (arr[0].get("images") or {}).get("small")
            if isinstance(u, str) and u.strip() and u.strip() not in urls:
                urls.append(u.strip())

    # Last resort: non-background renderImages
    nda = entry.get("newDisplayAsset") or {}
    for ri in nda.get("renderImages") or []:
        if isinstance(ri, dict):
            u = ri.get("image")
            tag = str(ri.get("productTag") or "").lower()
            if isinstance(u, str) and u.strip() and "background" not in tag and u.strip() not in urls:
                urls.append(u.strip())
    return urls


def build_background_layer(
    size: Tuple[int, int],
    series_img_url: Optional[str],
    layout_bg_url: Optional[str],
    series_norm: str,
    rarity_val: str,
    allow_layout_bg: bool,
) -> Image.Image:
    """
    Background priority:
    series.image -> (layout.background for bundles) -> canonical Fortnite dark-blue / series gradient.
    Never uses acid entry.colors.
    """
    if series_img_url:
        tex = get_cached_bg_texture(series_img_url)
        if tex is not None:
            return ImageOps.fit(tex.convert("RGB"), size, method=Image.Resampling.LANCZOS)

    if allow_layout_bg and layout_bg_url:
        tex = get_cached_bg_texture(layout_bg_url)
        if tex is not None:
            return ImageOps.fit(tex.convert("RGB"), size, method=Image.Resampling.LANCZOS)

    top_c, bot_c = SERIES_FALLBACK_GRADIENTS.get(
        series_norm,
        SERIES_FALLBACK_GRADIENTS.get(rarity_val, (CANONICAL_BG_TOP, CANONICAL_BG_BOT)),
    )
    return make_vertical_gradient(size, top_c, bot_c)


def trim_transparent_borders(im: Image.Image) -> Image.Image:
    rgba = im.convert("RGBA")
    bbox = rgba.getbbox()
    if bbox:
        return rgba.crop(bbox)
    return rgba


def composite_foreground_on_canvas(
    bg: Image.Image,
    fg: Image.Image,
    is_bundle: bool,
) -> Image.Image:
    w, h = bg.size
    canvas = bg.convert("RGBA")
    fg_rgba = fg.convert("RGBA")

    # Check if foreground has real transparency; if opaque, fit nicely
    extrema = fg_rgba.getchannel("A").getextrema()
    has_alpha = extrema is not None and extrema[0] < 245

    if has_alpha:
        fg_trimmed = trim_transparent_borders(fg_rgba)
        fw, fh = fg_trimmed.size
        if is_bundle:
            max_w = int(w * 0.96)
            max_h = int(h * 0.96)
        else:
            max_w = int(w * 0.90)
            max_h = int(h * 0.88)
        scale = min(max_w / max(1, fw), max_h / max(1, fh))
        new_w = max(1, int(fw * scale))
        new_h = max(1, int(fh * scale))
        resized = fg_trimmed.resize((new_w, new_h), Image.Resampling.LANCZOS)
        x = (w - new_w) // 2
        y = h - new_h if is_bundle else max(10, (h - new_h) // 2 - 6)
        canvas.alpha_composite(resized, (x, y))
    else:
        # Opaque artwork (e.g., jam track album art or pre-composed bundle graphic)
        if is_bundle:
            fitted = ImageOps.fit(fg_rgba, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.35))
            canvas = fitted
        else:
            pad = 22
            max_dim = min(w - pad * 2, h - 78)
            fitted = ImageOps.fit(fg_rgba, (max_dim, max_dim), method=Image.Resampling.LANCZOS)
            x = (w - max_dim) // 2
            y = 22
            canvas.alpha_composite(fitted, (x, y))

    return apply_bottom_legibility_fade(canvas)


def bake_single_tile(task: Dict[str, Any]) -> Tuple[str, str]:
    """
    Build or download a local JPEG tile inside web/tiles/ and return (offer_key, relative_tile_path).
    """
    tile_key = task["tile_key"]
    filename = f"{tile_key}.jpg"
    out_path = TILES_DIR / filename
    rel_path = f"tiles/{filename}"

    is_bundle: bool = task["is_bundle"]
    fngg_id: Optional[str] = task.get("fngg_id")
    series_img: Optional[str] = task.get("series_img")
    layout_bg: Optional[str] = task.get("layout_bg")
    series_norm: str = task.get("series_norm", "")
    rarity_val: str = task.get("rarity_val", "rare")

    if not is_bundle:
        # 1. Try authentic fortnite.gg bg.jpg first
        if fngg_id:
            fngg_url = f"https://fortnite.gg/img/items/{fngg_id}/bg.jpg"
            im = download_pil_image(fngg_url, use_cffi=True)
            if im is not None:
                fitted = ImageOps.fit(
                    im.convert("RGB"),
                    TILE_SINGLE_SIZE,
                    method=Image.Resampling.LANCZOS,
                    centering=(0.5, 0.32),
                )
                final = apply_bottom_legibility_fade(fitted).convert("RGB")
                final.save(out_path, "JPEG", quality=84, optimize=True, progressive=True)
                return (tile_key, rel_path)

        # 2. Fallback Pillow render on series texture / canonical Fortnite gradient with uniform portrait icon
        bg = build_background_layer(
            TILE_SINGLE_SIZE,
            series_img_url=series_img,
            layout_bg_url=None,
            series_norm=series_norm,
            rarity_val=rarity_val,
            allow_layout_bg=False,
        )
        fg_im: Optional[Image.Image] = None
        for u in task.get("fg_urls") or []:
            fg_im = download_pil_image(u, use_cffi=False)
            if fg_im is not None:
                break

        if fg_im is not None:
            final = composite_foreground_on_canvas(bg, fg_im, is_bundle=False).convert("RGB")
        else:
            final = apply_bottom_legibility_fade(bg).convert("RGB")
        final.save(out_path, "JPEG", quality=84, optimize=True, progressive=True)
        return (tile_key, rel_path)

    # Bundle tile: wide 2x 768x440
    bg = build_background_layer(
        TILE_BUNDLE_SIZE,
        series_img_url=series_img,
        layout_bg_url=layout_bg,
        series_norm=series_norm,
        rarity_val=rarity_val,
        allow_layout_bg=True,
    )

    fg_im = None
    for u in task.get("fg_urls") or []:
        fg_im = download_pil_image(u, use_cffi=False)
        if fg_im is not None:
            break

    if fg_im is not None:
        final = composite_foreground_on_canvas(bg, fg_im, is_bundle=True).convert("RGB")
    else:
        # Anti-empty-bundle safeguard: collage up to 3 constituent item icons on top of bg
        fallback_icons: List[Image.Image] = []
        for u in (task.get("fallback_icon_urls") or [])[:3]:
            ic = download_pil_image(u, use_cffi=False)
            if ic is not None:
                fallback_icons.append(ic)

        canvas = bg.convert("RGBA")
        if fallback_icons:
            count = len(fallback_icons)
            slot_w = int(TILE_BUNDLE_SIZE[0] / count)
            for idx, ic in enumerate(fallback_icons):
                trimmed = trim_transparent_borders(ic)
                scale = min((slot_w * 0.92) / max(1, trimmed.width), (TILE_BUNDLE_SIZE[1] * 0.86) / max(1, trimmed.height))
                nw = max(1, int(trimmed.width * scale))
                nh = max(1, int(trimmed.height * scale))
                resized = trimmed.resize((nw, nh), Image.Resampling.LANCZOS)
                cx = idx * slot_w + (slot_w - nw) // 2
                cy = TILE_BUNDLE_SIZE[1] - nh
                canvas.alpha_composite(resized, (cx, cy))
        final = apply_bottom_legibility_fade(canvas).convert("RGB")

    final.save(out_path, "JPEG", quality=85, optimize=True, progressive=True)
    return (tile_key, rel_path)


# ---------------------------------------------------------------------------
# Build Pipeline (--build-only)
# ---------------------------------------------------------------------------

def build_cosmetics_index(
    cosmetics_br: List[Dict[str, Any]],
    prices_db: Dict[str, int],
    fngg_lookup: Dict[str, Dict[str, str]],
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Build:
      1) fast lookup dict by cosmetic id for shop processing
      2) compact cosmetics_index.json for web encyclopedia & locker
    """
    by_id: Dict[str, Dict[str, Any]] = {}
    compact_items: List[Dict[str, Any]] = []
    sets_counter: Dict[str, int] = {}

    for item in cosmetics_br:
        cid = item.get("id")
        if not cid:
            continue
        by_id[cid.lower()] = item

        name = item.get("name") or cid
        type_obj = item.get("type") or {}
        ctype = map_cosmetic_type(type_obj.get("value", ""), type_obj.get("backendValue", ""))
        rarity_val, series_norm, _, _ = get_rarity_and_series(item)
        src_tag = classify_source_tag(item)
        season_code = format_season_code(item)
        set_obj = item.get("set") or {}
        set_name = str(set_obj.get("value") or "").strip()
        if set_name:
            sets_counter[set_name] = sets_counter.get(set_name, 0) + 1

        shop_hist = item.get("shopHistory") or []
        hist_dates = sorted(d for d in (parse_iso_date(s) for s in shop_hist) if d is not None)
        last_seen = hist_dates[-1].isoformat() if hist_dates else ""
        added_d = parse_iso_date(item.get("added"))
        added_str = added_d.isoformat() if added_d else ""

        imgs = item.get("images") or {}
        icon_url = imgs.get("smallIcon") or imgs.get("icon") or imgs.get("featured") or ""

        fngg_id = resolve_fngg_id(fngg_lookup, [cid], [])
        price = int(prices_db.get(cid, 0)) if src_tag == "shop" else 0

        compact_items.append({
            "i": cid,
            "n": name,
            "t": ctype,
            "r": series_norm or rarity_val,
            "st": set_name,
            "p": price,
            "src": src_tag,
            "se": season_code,
            "fg": fngg_id or "",
            "img": icon_url,
            "a": added_str,
            "ls": last_seen,
            "c": len(hist_dates),
        })

    top_sets = sorted(sets_counter.keys())
    index_payload = {
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(compact_items),
        "sets": top_sets,
        "items": compact_items,
    }
    return by_id, index_payload


def build_upcoming_data(
    cosmetics_new_payload: Optional[Dict[str, Any]],
    fngg_lookup: Dict[str, Dict[str, str]],
) -> Dict[str, Any]:
    items_out: List[Dict[str, Any]] = []
    build_ver = ""
    if isinstance(cosmetics_new_payload, dict) and isinstance(cosmetics_new_payload.get("data"), dict):
        data = cosmetics_new_payload["data"]
        build_ver = str(data.get("build") or "")
        raw_items = (data.get("items") or {}).get("br") or []
        for item in raw_items:
            cid = item.get("id")
            if not cid:
                continue
            type_obj = item.get("type") or {}
            rarity_val, series_norm, series_disp, _ = get_rarity_and_series(item)
            imgs = item.get("images") or {}
            icon_url = imgs.get("icon") or imgs.get("smallIcon") or imgs.get("featured") or ""
            set_name = str((item.get("set") or {}).get("value") or "")
            fngg_id = resolve_fngg_id(fngg_lookup, [cid], [])
            items_out.append({
                "id": cid,
                "name": item.get("name") or cid,
                "description": item.get("description") or "",
                "type": map_cosmetic_type(type_obj.get("value", ""), type_obj.get("backendValue", "")),
                "type_display": type_obj.get("displayValue") or "",
                "rarity": series_norm or rarity_val,
                "series": series_disp,
                "set": set_name,
                "added": (parse_iso_date(item.get("added")) or dt.date.today()).isoformat(),
                "image": icon_url,
                "fngg_id": fngg_id or "",
            })
    return {
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "build": build_ver,
        "count": len(items_out),
        "items": items_out,
    }


def evaluate_history_and_debut(
    entry: Dict[str, Any],
    is_bundle: bool,
    br_cosmetics_by_id: Dict[str, Dict[str, Any]],
    local_history_items: Dict[str, Any],
    shop_date: dt.date,
    primary_key: str,
) -> Tuple[bool, Optional[int], int, str]:
    """
    Compute accurate (is_debut, days_absent, appearances, last_seen_str)
    using global shopHistory + added from /v2/cosmetics/br + entry.banner.
    Prevents false debut flags!
    """
    banner = entry.get("banner") or {}
    banner_bv = str(banner.get("backendValue") or "").lower()
    banner_val = str(banner.get("value") or "").strip().lower()
    banner_is_new = (
        "new" in banner_bv
        or banner_val in ("new", "new!", "новинка", "новинка!")
    )

    br_items = entry.get("brItems") or []
    global_past_dates: List[dt.date] = []
    added_dates: List[dt.date] = []
    appearances_list: List[int] = []
    any_old_item = False
    any_seen_before = False

    for bi in br_items:
        cid = str(bi.get("id") or "").lower()
        global_item = br_cosmetics_by_id.get(cid) or bi
        added_d = parse_iso_date(global_item.get("added"))
        if added_d is not None:
            added_dates.append(added_d)
            if (shop_date - added_d).days > DEBUT_MAX_ADDED_DAYS:
                any_old_item = True

        sh = global_item.get("shopHistory") or []
        past = [d for d in (parse_iso_date(s) for s in sh) if d is not None and d < shop_date]
        appearances_list.append(len(sh) if sh else (1 if past else 0))
        if past:
            any_seen_before = True
            global_past_dates.append(max(past))

    # Local history.json fallback (especially useful for bundles, cars, tracks, kicks)
    local_rec = local_history_items.get(primary_key) or {}
    local_dates = [
        d for d in (parse_iso_date(s) for s in (local_rec.get("dates") or []))
        if d is not None and d < shop_date
    ]
    if local_dates:
        any_seen_before = True

    # Determine most recent prior appearance
    last_seen_date: Optional[dt.date] = None
    if local_dates and is_bundle:
        last_seen_date = max(local_dates)
    elif global_past_dates:
        # For bundles without local bundle history, use the most recently seen main item
        last_seen_date = max(global_past_dates)
    elif local_dates:
        last_seen_date = max(local_dates)

    days_absent: Optional[int] = (shop_date - last_seen_date).days if last_seen_date else None
    appearances = max(appearances_list) if appearances_list else len(local_dates) + 1
    if appearances == 0:
        appearances = 1

    # Strict debut check: NO false debuts
    if banner_is_new:
        is_debut = True
    elif any_seen_before or any_old_item:
        is_debut = False
    elif added_dates:
        newest_added = max(added_dates)
        is_debut = (shop_date - newest_added).days <= DEBUT_MAX_ADDED_DAYS
    else:
        # Non-BR item (e.g. jam track / car) with no added metadata: require explicit banner for debut
        is_debut = False

    last_seen_str = last_seen_date.isoformat() if last_seen_date else ""
    return is_debut, days_absent, appearances, last_seen_str


def update_archive(shop_data: Dict[str, Any]) -> None:
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    shop_date = shop_data["date"]

    # Lightweight archive snapshot (keeps repo tiny while preserving full browsing)
    compact_archive_items = []
    for it in shop_data["items"]:
        compact_archive_items.append({
            "id": it["id"],
            "name": it["name"],
            "type": it["type"],
            "is_bundle": it["is_bundle"],
            "is_extra": it["is_extra"],
            "final_price": it["final_price"],
            "regular_price": it["regular_price"],
            "discount_v": it["discount_v"],
            "rarity": it["rarity"],
            "is_debut": it["is_debut"],
            "days_absent": it["days_absent"],
            "section_name": it["section_name"],
            "image": it["fallback_icon"],
            "fngg_id": it["fngg_id"],
        })

    archive_snapshot = {
        "date": shop_date,
        "stats": shop_data["stats"],
        "items": compact_archive_items,
    }
    save_json_file(ARCHIVE_DIR / f"{shop_date}.json", archive_snapshot, compact=True)

    # Prune archive to MAX_ARCHIVE_DAYS
    existing_dates: List[str] = []
    for p in ARCHIVE_DIR.glob("*.json"):
        if p.name == "index.json":
            continue
        if re.match(r"^\d{4}-\d{2}-\d{2}\.json$", p.name):
            existing_dates.append(p.stem)

    existing_dates.sort(reverse=True)
    keep = existing_dates[:MAX_ARCHIVE_DAYS]
    for old_date in existing_dates[MAX_ARCHIVE_DAYS:]:
        old_file = ARCHIVE_DIR / f"{old_date}.json"
        if old_file.exists():
            old_file.unlink()

    save_json_file(ARCHIVE_INDEX_FILE, {"dates": keep})


def run_build(
    poll_attempts: int = POLL_MAX_ATTEMPTS,
    poll_interval: int = POLL_INTERVAL_SEC,
) -> Dict[str, Any]:
    log.info("Starting Fortnite Hub --build-only pipeline...")
    TILES_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    # Fetch external sources in parallel
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        fut_shop_ru = pool.submit(fetch_shop_ru_with_polling, None, poll_attempts, poll_interval)
        fut_cosmetics_br = pool.submit(fetch_json, URL_COSMETICS_BR, False, 45)
        fut_cosmetics_new = pool.submit(fetch_json, URL_COSMETICS_NEW, False, 30)
        fut_fngg_items = pool.submit(fetch_json, URL_FNGG_ITEMS, True, 30)
        fut_fngg_bundles = pool.submit(fetch_json, URL_FNGG_BUNDLES, True, 30)
        fut_rates = pool.submit(fetch_rates)

        shop_ru_payload = fut_shop_ru.result()
        # Fetch EN shop right after RU matched so both belong to identical UTC rotation
        shop_en_payload = fetch_json(URL_SHOP_EN, use_cffi=False, timeout=30)

        cosmetics_br_payload = fut_cosmetics_br.result()
        cosmetics_new_payload = fut_cosmetics_new.result()
        fngg_items_raw = fut_fngg_items.result()
        fngg_bundles_raw = fut_fngg_bundles.result()
        rates_data = fut_rates.result()

    # Save fresh currency rates
    save_json_file(RATES_FILE, rates_data)

    # Build fortnite.gg mapping
    fngg_lookup = build_fngg_lookup(fngg_items_raw, fngg_bundles_raw)

    # Load persistent databases
    history_data = load_json_file(HISTORY_FILE, {"last_notified_date": "", "last_updated_date": "", "items": {}})
    if not isinstance(history_data.get("items"), dict):
        history_data["items"] = {}
    prices_db: Dict[str, int] = load_json_file(PRICES_DB_FILE, {})
    if not isinstance(prices_db, dict):
        prices_db = {}

    # Index EN shop entries by offerId for exact English names & devName matching
    en_entries_by_offer: Dict[str, Dict[str, Any]] = {}
    if isinstance(shop_en_payload, dict) and isinstance(shop_en_payload.get("data"), dict):
        for en_entry in shop_en_payload["data"].get("entries") or []:
            oid = en_entry.get("offerId")
            if oid:
                en_entries_by_offer[oid] = en_entry

    # Global cosmetics DB
    cosmetics_br_list: List[Dict[str, Any]] = []
    if isinstance(cosmetics_br_payload, dict) and isinstance(cosmetics_br_payload.get("data"), list):
        cosmetics_br_list = cosmetics_br_payload["data"]

    shop_core = shop_ru_payload.get("data") or {}
    shop_date_obj = parse_iso_date(shop_core.get("date")) or dt.datetime.now(dt.timezone.utc).date()
    shop_date_str = shop_date_obj.isoformat()
    entries = shop_core.get("entries") or []

    # First pass: update prices_db with today's single shop item prices so encyclopedia immediately benefits
    for entry in entries:
        is_bundle = bool(entry.get("bundle"))
        br_items = entry.get("brItems") or []
        reg_price = int(entry.get("regularPrice") or 0)
        fin_price = int(entry.get("finalPrice") or 0)
        if not is_bundle and len(br_items) == 1:
            cid = br_items[0].get("id")
            p = reg_price if reg_price > 0 else fin_price
            if cid and p > 0:
                prices_db[cid] = p

    # Build global cosmetics encyclopedia & fast lookup
    br_cosmetics_by_id, cosmetics_index = build_cosmetics_index(cosmetics_br_list, prices_db, fngg_lookup)
    save_json_file(COSMETICS_INDEX_FILE, cosmetics_index, compact=True)

    # Build upcoming data ("Скоро в игре")
    upcoming_data = build_upcoming_data(cosmetics_new_payload, fngg_lookup)
    save_json_file(UPCOMING_DATA_FILE, upcoming_data, compact=True)

    # Process shop entries
    processed_items: List[Dict[str, Any]] = []
    sections_map: Dict[str, Dict[str, Any]] = {}
    tile_tasks: List[Dict[str, Any]] = []
    seen_item_ids: Set[str] = set()

    for idx, entry in enumerate(entries):
        offer_id = str(entry.get("offerId") or f"offer_{idx}")
        en_entry = en_entries_by_offer.get(offer_id) or {}

        bundle_obj = entry.get("bundle")
        is_bundle = bool(bundle_obj)
        br_items = entry.get("brItems") or []
        tracks = entry.get("tracks") or []
        cars = entry.get("cars") or []
        instruments = entry.get("instruments") or []
        lego_kits = entry.get("legoKits") or []

        # Determine display name, description, primary cosmetic ID & type
        primary_br = br_items[0] if br_items else None
        if is_bundle:
            name = str(bundle_obj.get("name") or (primary_br.get("name") if primary_br else "Набор"))
            description = str(bundle_obj.get("info") or (primary_br.get("description") if primary_br else ""))
            primary_type = "bundle"
            primary_id = str(
                (entry.get("newDisplayAsset") or {}).get("id")
                or (primary_br.get("id") if primary_br else offer_id)
            )
        elif primary_br:
            name = str(primary_br.get("name") or "Предмет")
            description = str(primary_br.get("description") or "")
            t_obj = primary_br.get("type") or {}
            primary_type = map_cosmetic_type(t_obj.get("value", ""), t_obj.get("backendValue", ""))
            primary_id = str(primary_br.get("id") or offer_id)
        elif tracks:
            tr = tracks[0]
            name = f"{tr.get('title', 'Трек')} — {tr.get('artist', '')}".strip(" —")
            description = f"Джем-трек • {tr.get('releaseYear', '')}".strip(" •")
            primary_type = "track"
            primary_id = str(tr.get("id") or offer_id)
        elif cars:
            cr = cars[0]
            name = str(cr.get("name") or "Транспорт")
            description = str(cr.get("description") or "")
            primary_type = "car"
            primary_id = str(cr.get("id") or offer_id)
        elif instruments:
            ins = instruments[0]
            name = str(ins.get("name") or "Инструмент")
            description = str(ins.get("description") or "")
            primary_type = "other"
            primary_id = str(ins.get("id") or offer_id)
        elif lego_kits:
            lk = lego_kits[0]
            name = str(lk.get("name") or "LEGO Набор")
            description = str(lk.get("description") or "")
            primary_type = "other"
            primary_id = str(lk.get("id") or offer_id)
        else:
            dev_clean = extract_dev_name_clean(str(entry.get("devName") or ""))
            name = dev_clean or f"Товар #{idx + 1}"
            description = ""
            primary_type = "other"
            primary_id = offer_id

        # Unique item_id for DOM & cart keys
        item_uid = primary_id
        if item_uid in seen_item_ids:
            item_uid = f"{primary_id}_{idx}"
        seen_item_ids.add(item_uid)

        # English name & devName candidates for fortnite.gg lookup
        en_names: List[str] = []
        if is_bundle and isinstance(en_entry.get("bundle"), dict) and en_entry["bundle"].get("name"):
            en_names.append(str(en_entry["bundle"]["name"]))
        en_br = en_entry.get("brItems") or []
        if en_br and en_br[0].get("name"):
            en_names.append(str(en_br[0]["name"]))
        if en_entry.get("tracks"):
            en_names.append(str(en_entry["tracks"][0].get("title") or ""))
        if en_entry.get("cars"):
            en_names.append(str(en_entry["cars"][0].get("name") or ""))
        dev_clean = extract_dev_name_clean(str(entry.get("devName") or en_entry.get("devName") or ""))
        if dev_clean:
            en_names.append(dev_clean)

        candidate_ids = [
            primary_id,
            str((entry.get("newDisplayAsset") or {}).get("id") or ""),
            offer_id,
        ]
        if primary_br and primary_br.get("id"):
            candidate_ids.insert(0, str(primary_br["id"]))

        fngg_id = resolve_fngg_id(fngg_lookup, candidate_ids, en_names)

        # Rarity, series, set
        meta_source = primary_br or (cars[0] if cars else (instruments[0] if instruments else None))
        rarity_val, series_norm, series_disp, series_img = get_rarity_and_series(meta_source)
        set_name = str(((primary_br or {}).get("set") or {}).get("value") or "").strip()

        # Prices & discount
        regular_price = int(entry.get("regularPrice") or 0)
        final_price = int(entry.get("finalPrice") or 0)
        if regular_price < final_price:
            regular_price = final_price
        discount_v = max(0, regular_price - final_price)

        # Out date & leaving soon
        out_dt = parse_iso_date(entry.get("outDate"))
        out_date_ddmm = f"{out_dt.day:02d}.{out_dt.month:02d}" if out_dt else ""
        leaving_soon = bool(out_dt is not None and 0 <= (out_dt - shop_date_obj).days <= 1)

        # Global history, debut & days absent
        is_debut, days_absent, appearances, last_seen_str = evaluate_history_and_debut(
            entry=entry,
            is_bundle=is_bundle,
            br_cosmetics_by_id=br_cosmetics_by_id,
            local_history_items=history_data["items"],
            shop_date=shop_date_obj,
            primary_key=primary_id,
        )

        # Record today's appearance into local history.json
        hist_rec = history_data["items"].setdefault(primary_id, {"name": name, "dates": []})
        hist_rec["name"] = name
        if shop_date_str not in hist_rec["dates"]:
            hist_rec["dates"].append(shop_date_str)
            hist_rec["dates"] = sorted(hist_rec["dates"])[-60:]

        # Extras classification
        is_extra = is_entry_extra(entry, primary_type)

        # Section metadata
        layout = entry.get("layout") or {}
        sec_id = str(layout.get("id") or layout.get("name") or "featured")
        sec_name = str(layout.get("name") or "Рекомендуемые").strip() or "Рекомендуемые"
        sec_rank = int(layout.get("rank") or 0)
        sec_index = layout.get("index")
        sec_index_num = int(sec_index) if isinstance(sec_index, int) else 9999
        layout_bg_url = layout.get("background") if isinstance(layout.get("background"), str) else None

        if sec_id not in sections_map:
            c1, c2 = pick_section_colors(sec_id, sec_name)
            sections_map[sec_id] = {
                "id": sec_id,
                "name": sec_name,
                "rank": sec_rank,
                "index": sec_index_num,
                "c1": c1,
                "c2": c2,
                "is_extra": True,  # flipped to False if any non-extra item belongs here
                "item_ids": [],
            }
        sections_map[sec_id]["item_ids"].append(item_uid)
        if not is_extra:
            sections_map[sec_id]["is_extra"] = False

        # Bundle child items list
        bundle_items_meta: List[Dict[str, Any]] = []
        fallback_icons: List[str] = []
        for bi in br_items:
            bi_imgs = bi.get("images") or {}
            bi_icon = bi_imgs.get("smallIcon") or bi_imgs.get("icon") or bi_imgs.get("featured") or ""
            if bi_icon:
                fallback_icons.append(bi_icon)
            bi_type = map_cosmetic_type(
                (bi.get("type") or {}).get("value", ""),
                (bi.get("type") or {}).get("backendValue", ""),
            )
            bundle_items_meta.append({
                "id": bi.get("id") or "",
                "name": bi.get("name") or "",
                "type": bi_type,
                "image": bi_icon,
            })

        # Fallback icon URL for archive / secondary preview
        single_portraits = extract_single_portrait_urls(entry)
        fallback_icon = single_portraits[0] if single_portraits else (fallback_icons[0] if fallback_icons else "")

        # Queue tile generation
        tile_key = sanitize_filename(f"{'b' if is_bundle else 's'}_{item_uid}")
        fg_urls = extract_bundle_foreground_urls(entry) if is_bundle else single_portraits

        tile_tasks.append({
            "tile_key": tile_key,
            "is_bundle": is_bundle,
            "fngg_id": fngg_id,
            "series_img": series_img,
            "layout_bg": layout_bg_url,
            "series_norm": series_norm,
            "rarity_val": rarity_val,
            "fg_urls": fg_urls,
            "fallback_icon_urls": fallback_icons,
        })

        banner_text = str((entry.get("banner") or {}).get("value") or "").strip()

        processed_items.append({
            "id": item_uid,
            "cosmetic_id": primary_id,
            "offer_id": offer_id,
            "name": name,
            "en_name": en_names[0] if en_names else "",
            "description": description,
            "type": primary_type,
            "is_bundle": is_bundle,
            "is_extra": is_extra,
            "final_price": final_price,
            "regular_price": regular_price,
            "discount_v": discount_v,
            "rarity": series_norm or rarity_val,
            "series": series_disp,
            "set": set_name,
            "group_rank": get_group_rank(is_bundle, series_norm, rarity_val),
            "is_debut": is_debut,
            "days_absent": days_absent,
            "appearances": appearances,
            "last_seen": last_seen_str,
            "out_date": out_date_ddmm,
            "leaving_soon": leaving_soon,
            "banner": banner_text,
            "section_id": sec_id,
            "section_name": sec_name,
            "fngg_id": fngg_id or "",
            "vid_mp4": f"https://fortnite.gg/img/items/{fngg_id}/vid.mp4" if fngg_id else "",
            "vid_webm": f"https://fortnite.gg/img/items/{fngg_id}/vid.webm" if fngg_id else "",
            "tile": f"tiles/{tile_key}.jpg",
            "fallback_icon": fallback_icon,
            "cosmetic_ids": [bi["id"] for bi in bundle_items_meta if bi["id"]] or [primary_id],
            "bundle_items": bundle_items_meta if is_bundle else [],
        })

    # Bake / cache all tiles concurrently in 16 threads
    log.info("Baking %d game tiles in 16 threads...", len(tile_tasks))
    active_tile_files: Set[str] = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as tile_pool:
        futures = [tile_pool.submit(bake_single_tile, t) for t in tile_tasks]
        for fut in concurrent.futures.as_completed(futures):
            try:
                tile_key, _ = fut.result()
                active_tile_files.add(f"{tile_key}.jpg")
            except Exception as exc:
                log.warning("Tile bake error: %s", exc)

    # Remove stale tile files from previous days
    for old_tile in TILES_DIR.glob("*.jpg"):
        if old_tile.name not in active_tile_files:
            try:
                old_tile.unlink()
            except OSError:
                pass

    # Order sections matching game layout (index ascending, then rank descending)
    sections_list = sorted(
        sections_map.values(),
        key=lambda s: (s["index"], -s["rank"], s["name"]),
    )
    for sec in sections_list:
        sec.pop("index", None)

    non_extra = [it for it in processed_items if not it["is_extra"]]
    stats = {
        "total": len(processed_items),
        "main_total": len(non_extra),
        "extra_total": len(processed_items) - len(non_extra),
        "bundles": sum(1 for it in non_extra if it["is_bundle"]),
        "debuts": sum(1 for it in non_extra if it["is_debut"]),
        "rare_returns": sum(1 for it in non_extra if (it["days_absent"] or 0) >= 100),
    }

    shop_data = {
        "date": shop_date_str,
        "date_ru": format_ru_date(shop_date_str),
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stats": stats,
        "sections": sections_list,
        "items": processed_items,
    }

    history_data["last_updated_date"] = shop_date_str

    # Persist all outputs
    save_json_file(SHOP_DATA_FILE, shop_data, compact=True)
    save_json_file(HISTORY_FILE, history_data)
    save_json_file(PRICES_DB_FILE, prices_db)
    update_archive(shop_data)

    log.info(
        "Build finished for %s: %d total items (%d main, %d debuts, %d rare returns), %d sections",
        shop_date_str,
        stats["total"],
        stats["main_total"],
        stats["debuts"],
        stats["rare_returns"],
        len(sections_list),
    )
    return shop_data


# ---------------------------------------------------------------------------
# Telegram Idempotent Notification (--notify-only / --force-notify)
# ---------------------------------------------------------------------------

def append_query_param(base_url: str, key: str, value: str) -> str:
    parsed = urlparse(base_url.strip())
    q = dict(parse_qsl(parsed.query, keep_blank_values=True))
    q[key] = value
    return urlunparse(parsed._replace(query=urlencode(q)))


def load_wishlist_entries() -> List[Dict[str, str]]:
    raw = load_json_file(WISHLIST_FILE, {"items": []})
    items = raw.get("items", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    parsed: List[Dict[str, str]] = []
    for entry in items:
        if isinstance(entry, str) and entry.strip():
            parsed.append({"id": entry.strip(), "name": entry.strip()})
        elif isinstance(entry, dict):
            eid = str(entry.get("id") or "").strip()
            ename = str(entry.get("name") or eid).strip()
            if eid or ename:
                parsed.append({"id": eid, "name": ename})
    return parsed


def match_wishlist(shop_items: List[Dict[str, Any]], wishlist: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    if not wishlist:
        return []
    wish_ids = {w["id"].lower() for w in wishlist if w["id"]}
    wish_names = {w["name"].lower() for w in wishlist if w["name"]}

    matches: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for it in shop_items:
        item_ids = {cid.lower() for cid in (it.get("cosmetic_ids") or [])}
        item_ids.add(str(it.get("id") or "").lower())
        item_ids.add(str(it.get("cosmetic_id") or "").lower())

        name_l = str(it.get("name") or "").lower()
        en_name_l = str(it.get("en_name") or "").lower()

        hit = bool(item_ids & wish_ids) or any(
            wn and (wn == name_l or wn == en_name_l or wn in name_l)
            for wn in wish_names
        )
        if hit and it["id"] not in seen:
            seen.add(it["id"])
            matches.append(it)
    return matches


def build_telegram_message(
    shop_data: Dict[str, Any],
    wishlist_matches: List[Dict[str, Any]],
) -> str:
    date_ru = shop_data.get("date_ru") or format_ru_date(shop_data.get("date", ""))
    st = shop_data.get("stats") or {}

    lines = [
        f"🛒 <b>Магазин предметов Fortnite — {html.escape(date_ru)}</b>",
        (
            f"📦 Предложений: <b>{st.get('main_total', st.get('total', 0))}</b> "
            f"(наборов: {st.get('bundles', 0)}) • "
            f"✨ Дебютов: <b>{st.get('debuts', 0)}</b> • "
            f"⚡ Редких: <b>{st.get('rare_returns', 0)}</b>"
        ),
    ]

    if wishlist_matches:
        lines.append("")
        lines.append("⭐ <b>СНАЙПЕР ВИШЛИСТА — СЕГОДНЯ В МАГАЗИНЕ:</b>")
        for m in wishlist_matches[:8]:
            price_str = f"{m['final_price']:,}".replace(",", " ")
            lines.append(f"  🎯 <b>{html.escape(m['name'])}</b> — {price_str} V")

    # Top-5 debuts & rarest returns
    candidates = [it for it in shop_data.get("items", []) if not it.get("is_extra")]
    if not candidates:
        candidates = list(shop_data.get("items", []))

    def highlight_score(it: Dict[str, Any]) -> Tuple[int, int, int]:
        debut_flag = 1 if it.get("is_debut") else 0
        absent = int(it.get("days_absent") or 0)
        price = int(it.get("final_price") or 0)
        return (debut_flag, absent, price)

    top5 = sorted(candidates, key=highlight_score, reverse=True)[:5]
    if top5:
        lines.append("")
        lines.append("🔥 <b>Топ-5 новинок и возвратов:</b>")
        for it in top5:
            price_str = f"{it['final_price']:,}".replace(",", " ")
            if it.get("is_debut"):
                tag = "★ ДЕБЮТ"
            elif it.get("days_absent"):
                tag = f"⚡ {it['days_absent']} дн."
            else:
                tag = "🆕 В магазине"
            lines.append(f"  • <b>{html.escape(it['name'])}</b> ({tag}) — {price_str} V")

    return "\n".join(lines)


def send_telegram_notification(
    token: str,
    channel_id: str,
    text: str,
    shop_date: str,
    tg_app_link: str = "",
    webapp_url: str = "",
) -> bool:
    api_url = f"https://api.telegram.org/bot{token}/sendMessage"

    # Build direct link button (strictly type 'url' — never 'web_app' in channels to prevent BUTTON_TYPE_INVALID)
    button_urls: List[str] = []
    if tg_app_link.strip():
        button_urls.append(append_query_param(tg_app_link.strip(), "startapp", shop_date))
    if webapp_url.strip():
        button_urls.append(append_query_param(webapp_url.strip(), "date", shop_date))

    sess = get_http_session()

    for idx, btn_url in enumerate(button_urls + [""]):
        payload: Dict[str, Any] = {
            "chat_id": channel_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if btn_url:
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": "🎮 Открыть Fortnite Hub", "url": btn_url}]]
            }
        elif button_urls:
            # Final fallback if Telegram rejected every button format
            payload["text"] = f"{text}\n\n🔗 {html.escape(button_urls[0])}"

        try:
            resp = sess.post(api_url, json=payload, timeout=20)
            body = resp.json() if resp.content else {}
            if resp.status_code == 200 and body.get("ok"):
                log.info("Telegram notification sent successfully (attempt %d)", idx + 1)
                return True
            desc = str(body.get("description") or resp.text)
            log.warning("Telegram sendMessage failed (attempt %d): %s", idx + 1, desc)
            if "BUTTON_TYPE_INVALID" in desc or "BUTTON_URL_INVALID" in desc:
                continue
            return False
        except Exception as exc:
            log.error("Telegram request exception: %s", exc)
            return False

    return False


def run_notify(force: bool = False) -> bool:
    shop_data = load_json_file(SHOP_DATA_FILE, None)
    if not isinstance(shop_data, dict) or not shop_data.get("date"):
        raise RuntimeError(f"{SHOP_DATA_FILE} is missing or invalid; run --build-only first")

    shop_date = str(shop_data["date"])
    history_data = load_json_file(HISTORY_FILE, {"last_notified_date": "", "last_updated_date": "", "items": {}})

    if history_data.get("last_notified_date") == shop_date and not force:
        log.info("Notification for %s already sent (last_notified_date matches). Skipping cleanly.", shop_date)
        return False

    token = os.environ.get("TG_BOT_TOKEN", "").strip()
    channel_id = os.environ.get("TG_CHANNEL_ID", "").strip()
    tg_app_link = os.environ.get("TG_APP_LINK", "").strip()
    webapp_url = os.environ.get("WEBAPP_URL", "").strip()

    if not token or not channel_id:
        log.warning("TG_BOT_TOKEN or TG_CHANNEL_ID not configured — skipping Telegram notification.")
        return False

    wishlist = load_wishlist_entries()
    matches = match_wishlist(shop_data.get("items") or [], wishlist)
    message = build_telegram_message(shop_data, matches)

    sent = send_telegram_notification(
        token=token,
        channel_id=channel_id,
        text=message,
        shop_date=shop_date,
        tg_app_link=tg_app_link,
        webapp_url=webapp_url,
    )
    if sent:
        history_data["last_notified_date"] = shop_date
        save_json_file(HISTORY_FILE, history_data)
        return True
    raise RuntimeError("Failed to deliver Telegram notification")


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fortnite Hub Shop Collector & Notifier")
    parser.add_argument("--build-only", action="store_true", help="Only fetch data, bake tiles, and write JSON files")
    parser.add_argument("--notify-only", action="store_true", help="Only send Telegram notification from built shop_data.json")
    parser.add_argument("--force-notify", action="store_true", help="Force Telegram notification even if already sent today")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    if args.build_only and args.notify_only:
        log.error("Cannot pass both --build-only and --notify-only")
        return 2

    if args.notify_only:
        run_notify(force=args.force_notify)
        return 0

    if args.build_only:
        run_build()
        return 0

    run_build()
    run_notify(force=args.force_notify)
    return 0


if __name__ == "__main__":
    sys.exit(main())
