#!/usr/bin/env python3
"""Refresh data.json for PlaySignal.

Pulls live Steam specials + patch notes, Epic Games Store freebies, and
trending/upcoming TV + movie data (TVmaze + Apple TV charts), then asks
DeepSeek (model: deepseek-flash) to write punchy summaries and 30-second
Short scripts. No third-party packages are required.

Usage:
    python update_data.py            # refresh data.json next to this script
    python update_data.py --no-ai    # skip DeepSeek and use local fallback copy
    DEEPSEEK_API_KEY=sk-... python update_data.py
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import email.utils
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET_XML
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
try:
    import playsignal_links as pl
except ImportError:  # pragma: no cover - keeps update_data standalone if module removed
    pl = None
DATA_FILE = ROOT / "data.json"

STEAM_FEATURED = "https://store.steampowered.com/api/featuredcategories?cc=us&l=en"
STEAM_APPDETAILS = "https://store.steampowered.com/api/appdetails?appids={appid}&cc=us&l=en"
STEAM_STORE_PAGE = "https://store.steampowered.com/app/{appid}/?cc=us&l=english"
STEAM_STORE_COOKIE = "birthtime=283996801; wants_mature_content=1; lastagecheckage=1-0-1990"
STEAM_REVIEW_ROW_RE = re.compile(
    r'data-tooltip-html="(\d+)% of the ([\d,]+) user reviews[^"]*"\s+itemprop="aggregateRating"[^>]*>.*?itemprop="description">([^<]+)<',
    re.S,
)
REVIEW_SCORE_BY_DESC = {
    "Overwhelmingly Positive": 9, "Very Positive": 8, "Positive": 7, "Mostly Positive": 6,
    "Mixed": 5, "Mostly Negative": 4, "Negative": 3, "Very Negative": 2, "Overwhelmingly Negative": 1,
}
STEAM_NEWS = "https://api.steampowered.com/ISteamNews/GetNewsForApp/v0002/?appid={appid}&count=6&maxlength=1400&format=json"
STEAM_NEWS_LINK = "https://store.steampowered.com/news/app/{appid}/view/{gid}"
STEAM_HEADER = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{appid}/header.jpg"
EPIC_FREEBIES = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions?locale=en-US&country=US&allowCountries=US"
TVMAZE_SCHEDULE = "https://api.tvmaze.com/schedule/web?date={date}&country=US"
APPLE_TOP_MOVIES = "https://itunes.apple.com/us/rss/topmovies/limit=12/json"
NEWS_FEEDS = [
    ("PC Gamer", "https://www.pcgamer.com/rss/"),
    ("IGN", "https://feeds.ign.com/ign/games-all"),
    ("GameSpot", "https://www.gamespot.com/feeds/news/"),
    ("Eurogamer", "https://www.eurogamer.net/feed"),
    ("Rock Paper Shotgun", "https://www.rockpapershotgun.com/feed"),
]
NEWS_FALLBACK_IMAGE = (pl.site_url() + "og-image.png") if pl else "https://play-signal.org/og-image.png"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 PlaySignal/1.0"
)
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
CATEGORIES = ("free", "steam", "streaming", "patches")
BADGE_TONES = {"lime", "pink", "amber", "cyan", "violet", "red"}
TICKER_TONES = {"steam", "free", "stream", "patch", "accent"}

PLATFORM_MAP = {
    "Netflix": "Netflix", "Hulu": "Hulu", "Peacock": "Peacock", "Disney+": "Disney+",
    "DisneyNOW": "Disney+", "Disney Channel": "Disney+", "Amazon": "Prime Video",
    "Amazon Prime Video": "Prime Video", "Prime Video": "Prime Video", "Apple TV": "Apple TV+",
    "Apple TV+": "Apple TV+", "HBO Max": "HBO Max", "Max": "Max", "Paramount+": "Paramount+",
    "Crunchyroll": "Crunchyroll", "Shudder": "Shudder", "AMC+": "AMC+", "MGM+": "MGM+",
    "Starz": "Starz", "Tubi": "Tubi", "The Roku Channel": "The Roku Channel",
    "Roku Channel": "The Roku Channel", "Freevee": "Freevee", "BritBox": "BritBox",
    "Acorn TV": "Acorn TV", "Dropout": "Dropout", "Nebula": "Nebula",
    "YouTube Premium": "YouTube Premium", "HIDIVE": "HIDIVE", "BET+": "BET+", "PBS": "PBS",
}
STREAM_TYPES = {"Scripted", "Animation", "Documentary", "Reality", "Miniseries", "Mini-series", "Video"}
STREAM_BLOCK_RE = re.compile(
    r"days of our lives|today 3rd hour|gma3|good morning|nbc news|abc news|cbs news|nightly news|"
    r"news nation|news live|the view|the talk|the real|jerry springer|maury|dr\.?\s*phil|steve wilkos|"
    r"judge |court |dateline|48 hours|60 minutes|20/20|primetime|saturday night live|the tonight show|"
    r"late night|late show|jimmy kimmel|jimmy fallon|seth meyers|stephen colbert|the daily show|"
    r"last week tonight|watch what happens|housewives|below deck|selling sunset|the circle|the bachelor|"
    r"the bachelorette|american idol|the voice|the masked singer|dancing with the stars|survivor|"
    r"big brother|the amazing race|wwe|aew|pay-per-view|\bppv\b|zeus|fox nation|nbc\.com|cbs\.com|"
    r"abc\.com|the kelly clarkson show|tamron hall|sherri|the chew|live with kelly|access hollywood|"
    r"entertainment tonight|e! news|inside edition",
    re.I,
)
PATCH_GAMES = [
    (730, "Counter-Strike 2", 1.0), (570, "Dota 2", 0.95), (1172470, "Apex Legends", 1.0),
    (440, "Team Fortress 2", 0.9), (553850, "Helldivers 2", 0.9), (230410, "Warframe", 0.85),
    (578080, "PUBG: BATTLEGROUNDS", 0.75), (1085660, "Destiny 2", 0.75),
]
PATCH_BLOCK_RE = re.compile(
    r"soundtrack|bundles? available|prime access|bans? notice|weekly bans|esports|grand finals|"
    r"live!!|trailer|teaser|crossword|quiz|survey|sale|discount|merch|plush|art contest|fan art|"
    r"cosplay|community spotlight|stream recap|patch notes? (?:preview|coming)|known issues", re.I
)
PATCH_POSITIVE_RE = re.compile(
    r"\b(patch|hotfix|hotfixes|update|updated|season\s*\d+|balance|changelog|release notes|maintenance|"
    r"bug fixes?|fixed|fixes|new hero|new season|expansion|content update|major update|game update|"
    r"version\s*\d+(?:\.\d+)+)\b", re.I
)
NEWS_POSITIVE_RE = re.compile(
    r"\b(dlc|expansion|expansions|expansion pass|announce[sd]?|announcement|coming soon|coming to|"
    r"release[sd]?|out now|available now|launch(?:es|ed|ing)?|reveal(?:s|ed)?|roadmap|early access|"
    r"season pass|sequel|new game|major update|content update|crossover|returns?)\b", re.I
)
NEWS_BLOCK_RE = re.compile(
    r"^\s*(review|deals?|best deals|cheap|discount|sale|coupon|giveaway|competition|win |how to|guide|"
    r"tips|walkthrough|speedrun|mod|tier list|benchmark|tested)\b", re.I
)


# --------------------------------------------------------------------------
# Small utilities
# --------------------------------------------------------------------------
def log(message: str) -> None:
    print(f"[refresh] {message}", flush=True)


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Tiny .env loader for local runs; existing environment variables win."""
    if not path.is_file():
        return
    try:
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            if key:
                os.environ.setdefault(key, value)
    except OSError as exc:
        log(f"WARN could not read .env: {exc}")


def env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.environ.get(name, default))))
    except (TypeError, ValueError):
        return default


def get_et_tz():
    try:
        return ZoneInfo("America/New_York")
    except Exception:
        # GitHub's Ubuntu runners ship tzdata; this keeps local Windows runs working.
        return dt.timezone(dt.timedelta(hours=-5), "ET")


ET = get_et_tz()


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso_utc(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value) -> dt.datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def et_date(value: dt.datetime) -> dt.date:
    return value.astimezone(ET).date()


def et_time_label(value: dt.datetime) -> str:
    local = value.astimezone(ET)
    hour = local.hour % 12 or 12
    period = "AM" if local.hour < 12 else "PM"
    return f"{hour} {period} ET" if local.minute == 0 else f"{hour}:{local.minute:02d} {period} ET"


def et_pretty(value: dt.datetime) -> str:
    local = value.astimezone(ET)
    return f"{WEEKDAYS[local.weekday()]}, {MONTHS[local.month - 1]} {local.day} · {et_time_label(value)}"


def et_when(value: dt.datetime, now: dt.datetime, verb: str = "Ends") -> str:
    local = value.astimezone(ET)
    diff = (et_date(value) - et_date(now)).days
    if diff == 0:
        return f"{verb} today · {et_time_label(value)}"
    if diff == 1:
        return f"{verb} tomorrow · {et_time_label(value)}"
    if 1 < diff < 7:
        return f"{verb} {WEEKDAYS[local.weekday()]} · {et_time_label(value)}"
    return f"{verb} {MONTHS[local.month - 1]} {local.day}"


def airdate_info(date_text: str, now: dt.datetime) -> dict:
    try:
        day = dt.date.fromisoformat(date_text[:10])
    except ValueError:
        day = et_date(now)
    diff = (day - et_date(now)).days
    label = "Today" if diff == 0 else "Tomorrow" if diff == 1 else f"{WEEKDAYS[day.weekday()]}, {MONTHS[day.month - 1]} {day.day}"
    badge = "TODAY" if diff == 0 else "TOMORROW" if diff == 1 else f"{MONTHS[day.month - 1]} {day.day}".upper()
    return {"diff": diff, "label": label, "badge": badge}


def clean_text(value) -> str:
    text = html.unescape(str(value or ""))
    text = text.replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\[/?[^\]]+\]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def display_title(value) -> str:
    return clean_text(str(value or "").replace("™", "").replace("®", "").replace("©", ""))


def ensure_period(text: str) -> str:
    text = clean_text(text)
    if not text:
        return ""
    return text if re.search(r"[.!?…][\"')\]]?$", text) else text + "."


def ensure_sentence(text: str) -> str:
    text = clean_text(text)
    return ensure_period(text[:1].upper() + text[1:]) if text else ""


def trim_to(text: str, max_chars: int, ellipsis: bool = True) -> str:
    text = clean_text(text)
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    cut = cut[:cut.rfind(" ")] if cut.rfind(" ") > max_chars * 0.55 else cut
    cut = re.sub(r"[\s,;:\-–—]+$", "", cut)
    cut = re.sub(r"[.?!]+$", "", cut)
    return cut + ("…" if ellipsis else "")


def word_count(text: str) -> int:
    return len(clean_text(text).split())


def fit_words(text: str, max_words: int) -> str:
    words = clean_text(text).split()
    if len(words) <= max_words:
        return ensure_period(" ".join(words))
    cut = " ".join(words[:max_words])
    cut = re.sub(r"[\s,;:\-–—]+$", "", cut)
    cut = re.sub(r"\b(and|or|but|the|a|an|to|of|for|with|on|in|at|is|are|was|were|will|can)$", "", cut, flags=re.I)
    return ensure_period(re.sub(r"[\s,;:\-–—]+$", "", cut))


def clamp(value: float, low: int, high: int) -> int:
    return max(low, min(high, int(round(value))))


def money(cents) -> str:
    try:
        dollars = int(cents) / 100
    except (TypeError, ValueError):
        return "$—"
    return f"${dollars:,.2f}"


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def http_request(url: str, timeout: float = 20, data: bytes | None = None,
                 headers: dict | None = None, retries: int = 1) -> str:
    request_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json,text/plain,*/*",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, data=data, headers=request_headers)
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
                charset = response.headers.get_content_charset() or "utf-8"
                return raw.decode(charset, "replace")
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")[:400]
            except Exception:
                pass
            last_error = RuntimeError(f"HTTP {exc.code} from {urllib.parse.urlsplit(url).netloc}: {body or exc.reason}")
            if exc.code < 500 and exc.code != 429:
                break
        except Exception as exc:
            last_error = exc
        if attempt < retries:
            time.sleep(1.0 + attempt)
    raise RuntimeError(str(last_error))


def get_json(url: str, timeout: float = 20, retries: int = 1):
    return json.loads(http_request(url, timeout=timeout, retries=retries))


# --------------------------------------------------------------------------
# Steam specials
# --------------------------------------------------------------------------
def steam_app_details(appid: int) -> dict:
    try:
        payload = get_json(STEAM_APPDETAILS.format(appid=appid), timeout=15)
        data = (payload.get(str(appid)) or {}).get("data") or {}
        return {
            "description": trim_to(clean_text(data.get("short_description") or ""), 260),
            "genres": [clean_text(g.get("description")) for g in (data.get("genres") or []) if g.get("description")][:3],
        }
    except Exception:
        return {"description": "", "genres": []}


def steam_reviews(appid: int) -> dict:
    """Steam store-page review summary (English reviews, no key needed). Empty dict on failure."""
    try:
        page = http_request(STEAM_STORE_PAGE.format(appid=appid), timeout=20, headers={"Cookie": STEAM_STORE_COOKIE})
        match = STEAM_REVIEW_ROW_RE.search(page)
        if not match:
            return {}
        pct = int(match.group(1))
        total = int(match.group(2).replace(",", ""))
        desc = clean_text(match.group(3))
        if not desc or total <= 0:
            return {}
        return {
            "desc": desc,
            "score": REVIEW_SCORE_BY_DESC.get(desc, 6),
            "total": total,
            "positivePct": pct,
            "scope": "English reviews",
        }
    except Exception:
        return {}


def compact_count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}".rstrip("0").rstrip(".") + "K"
    return str(n)


def review_fact(reviews: dict) -> str:
    desc = reviews.get("desc") or ""
    total = int(reviews.get("total") or 0)
    pct = reviews.get("positivePct")
    if not desc:
        return ""
    if total and pct is not None:
        return f"{desc} · {pct}% of {compact_count(total)} English reviews"
    return desc


def deal_verdict(discount: int, reviews: dict) -> str:
    """Plain-language deal check built only from real data: discount + Steam review summary."""
    desc = reviews.get("desc") or ""
    score = int(reviews.get("score") or 0)
    if not desc:
        if discount >= 75:
            return f"Steep cut: {discount}% off"
        if discount >= 50:
            return f"Solid discount: {discount}% off"
        return f"Live discount: {discount}% off"
    article = "an" if desc[:1].lower() in "aeiou" else "a"
    if score >= 8 and discount >= 70:
        return f"Great deal: {discount}% off {article} {desc} game"
    if score >= 8 and discount >= 40:
        return f"Good deal: {discount}% off {article} {desc} game"
    if score >= 7 and discount >= 50:
        return f"Solid deal: {discount}% off {article} {desc} game"
    if score <= 5 and discount >= 50:
        return f"Cheap, but reviews are {desc.lower()}: {discount}% off"
    return f"{discount}% off {article} {desc} game"


def fetch_steam_deals(now: dt.datetime, limit: int) -> list[dict]:
    if limit <= 0:
        return []
    payload = get_json(STEAM_FEATURED, timeout=20)
    items = (payload.get("specials") or {}).get("items") or []
    candidates = []
    for item in items:
        try:
            appid = int(item.get("id") or 0)
            discount = int(item.get("discount_percent") or 0)
            original = int(item.get("original_price") or 0)
            final = int(item.get("final_price") or 0)
            if not appid or not item.get("name") or discount <= 0 or original <= 0 or final >= original:
                continue
            exp_ts = float(item.get("discount_expiration") or 0)
            expiration = dt.datetime.fromtimestamp(exp_ts, dt.timezone.utc) if exp_ts > 0 else None
            if expiration and expiration <= now:
                continue
            hours_left = (expiration - now).total_seconds() / 3600 if expiration else 240.0
            urgency = 6 if hours_left <= 24 else 2 if hours_left <= 48 else 0
            price_weight = 6 if original >= 5999 else 4 if original >= 3999 else 2 if original >= 1999 else 1
            weight = discount * 1.4 + price_weight + urgency + (2 if final <= 1999 else 0)
            candidates.append({
                "item": item, "appid": appid, "discount": discount, "original": original,
                "final": final, "expiration": expiration, "hours_left": hours_left, "weight": weight,
            })
        except (TypeError, ValueError):
            continue
    candidates.sort(key=lambda c: -c["weight"])
    picked = candidates[:limit]
    if not picked:
        return []

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(picked))) as pool:
        details_list = list(pool.map(lambda c: (steam_app_details(c["appid"]), steam_reviews(c["appid"])), picked))

    cards = []
    for pick, (details, reviews) in zip(picked, details_list):
        item, appid, discount = pick["item"], pick["appid"], pick["discount"]
        expiration, hours_left = pick["expiration"], pick["hours_left"]
        title = display_title(item.get("name"))
        deadline = et_when(expiration, now, "Ends") if expiration else "Ends soon"
        ending_fact = re.sub(r"^Ends\s+", "", deadline)
        final_label, original_label = money(pick["final"]), money(pick["original"])
        image = item.get("header_image") or STEAM_HEADER.format(appid=appid)
        desc = details["description"]
        why = clean_text(
            f"{title} is {discount}% off on Steam: {final_label} instead of {original_label}. "
            f"{ensure_sentence(desc) if desc else ''} {ensure_period(deadline)}"
        )
        eyebrow = "Flash deal · ends soon" if hours_left <= 24 else "Big cut · limited time" if discount >= 50 else "Steam deal · limited time"
        tone = "pink" if hours_left <= 24 or discount >= 50 else "violet" if discount < 25 else "amber"
        urgency = 6 if hours_left <= 24 else 3 if hours_left <= 48 else 0
        score = clamp(66 + discount * 0.45 + (6 if pick["original"] >= 5999 else 3 if pick["original"] >= 3999 else 0)
                      + urgency + (3 if pick["final"] <= 1999 else 0), 70, 97)
        raw_desc = " ".join(x for x in [desc, "Genres: " + ", ".join(details["genres"]) + "." if details["genres"] else ""] if x)
        facts = [["Price", f"{final_label} · was {original_label}"], ["Discount", f"{discount}% off"], ["Ends", ending_fact]]
        review_line = review_fact(reviews)
        if review_line:
            facts.append(["Reviews", review_line])
        cards.append({
            "id": f"steam-{appid}", "category": "steam", "title": title, "source": "Steam",
            "eyebrow": eyebrow, "deadline": deadline, "badge": f"−{discount}%", "badgeTone": tone,
            "image": image, "imageAlt": f"{title} Steam header art", "why": why,
            "facts": facts,
            "verdict": deal_verdict(discount, reviews),
            "reviews": reviews,
            "link": f"https://store.steampowered.com/app/{appid}/", "linkLabel": "Open on Steam",
            "score": score, "date": iso_utc(now), "expires": iso_utc(expiration),
            "tags": " ".join([title, "steam", "deal", "discount", " ".join(details["genres"]), desc]).lower(),
            "_rawDescription": raw_desc,
        })
    return cards


# --------------------------------------------------------------------------
# Epic Games Store freebies
# --------------------------------------------------------------------------
def epic_slug(element: dict) -> str:
    slug = str(element.get("productSlug") or element.get("urlSlug") or "").strip().strip("/")
    return "" if not slug or slug.startswith("[") or slug in {"null", "undefined"} else slug


def epic_image(element: dict) -> str:
    images = [img for img in (element.get("keyImages") or []) if img.get("url")]
    for wanted in ("DieselStoreFrontWide", "OfferImageWide", "Thumbnail", "OfferImageTall", "DieselStoreFrontTall"):
        hit = next((img["url"] for img in images if img.get("type") == wanted), "")
        if hit:
            return hit
    return images[0]["url"] if images else ""


def fetch_epic_freebies(now: dt.datetime, limit: int) -> list[dict]:
    if limit <= 0:
        return []
    payload = get_json(EPIC_FREEBIES, timeout=20)
    elements = (((payload.get("data") or {}).get("Catalog") or {}).get("searchStore") or {}).get("elements") or []

    def flatten(groups) -> list[dict]:
        return [offer for group in (groups or []) for offer in (group.get("promotionalOffers") or [])]

    def is_free(offer: dict) -> bool:
        return int((offer.get("discountSetting") or {}).get("discountPercentage", -1)) == 0

    active, upcoming = [], []
    for element in elements:
        if not element.get("title") or not element.get("id"):
            continue
        promotions = element.get("promotions") or {}
        current = None
        for offer in flatten(promotions.get("promotionalOffers")):
            start, end = parse_iso(offer.get("startDate")), parse_iso(offer.get("endDate"))
            if is_free(offer) and start and end and start <= now < end:
                current = (start, end)
                break
        if current:
            active.append({"element": element, "start": current[0], "end": current[1], "kind": "active"})
            continue
        future = []
        for offer in flatten(promotions.get("upcomingPromotionalOffers")):
            start, end = parse_iso(offer.get("startDate")), parse_iso(offer.get("endDate"))
            if is_free(offer) and start and end and start > now and start <= now + dt.timedelta(days=14):
                future.append((start, end))
        if future:
            start, end = min(future, key=lambda pair: pair[0])
            upcoming.append({"element": element, "start": start, "end": end, "kind": "upcoming"})
    active.sort(key=lambda entry: entry["end"])
    upcoming.sort(key=lambda entry: entry["start"])
    chosen = active[:limit]
    chosen += upcoming[: max(0, limit - len(chosen))]

    cards = []
    for entry in chosen:
        element, start, end, kind = entry["element"], entry["start"], entry["end"], entry["kind"]
        title = display_title(re.sub(r"\s+-\s+", " — ", str(element.get("title") or "")))
        is_mystery = bool(re.match(r"mystery game", title, re.I))
        image, slug = epic_image(element), epic_slug(element)
        if not image:
            continue
        desc = clean_text(element.get("description") or "")
        if is_mystery or desc.lower() == title.lower() or desc.lower().startswith("mystery game"):
            desc = ""
        duration_hours = max(1, round((end - start).total_seconds() / 3600))
        if kind == "active":
            pretty_end = et_pretty(end)
            why = clean_text(
                f"Epic Games Store is giving away {title} free until {pretty_end}. Claim it once and it is yours to keep."
                f"{' ' + ensure_sentence(trim_to(desc, 140)) if desc else ''}"
            )
            cards.append({
                "id": f"epic-{element['id']}", "category": "free", "title": title, "source": "Epic Games Store",
                "eyebrow": "Free now · keep forever", "deadline": et_when(end, now, "Ends"),
                "badge": "FREE NOW", "badgeTone": "lime", "image": image, "imageAlt": f"Key art for {title}",
                "why": why,
                "facts": [["Price", "$0 · keep forever"], ["Claim by", pretty_end], ["Where", "Epic Games Store · PC"]],
                "link": f"https://store.epicgames.com/en-US/p/{slug}" if slug else "https://store.epicgames.com/en-US/free-games",
                "linkLabel": "Claim on Epic", "score": 90 if is_mystery else 94,
                "date": iso_utc(start), "expires": iso_utc(end),
                "tags": " ".join([title, "epic", "free", "giveaway", "keep forever", desc]).lower(),
                "_rawDescription": desc or ("The title is still a mystery until the giveaway unlocks." if is_mystery else ""),
            })
        else:
            pretty_start = et_pretty(start)
            window = f"{duration_hours} hours only" if duration_hours <= 30 else "Limited time"
            why = (f"Epic's next mystery giveaway unlocks {pretty_start} and stays free for {window}. Nobody knows the title yet."
                   if is_mystery else f"The next Epic giveaway is {title}, free from {pretty_start} for {window}.")
            cards.append({
                "id": f"epic-{element['id']}", "category": "free", "title": title, "source": "Epic Games Store",
                "eyebrow": "Next up · mystery drop" if is_mystery else "Next up · free soon",
                "deadline": et_when(start, now, "Starts"), "badge": "NEXT UP", "badgeTone": "amber",
                "image": image, "imageAlt": "Epic Games Store mystery giveaway teaser art" if is_mystery else f"Key art for {title}",
                "why": clean_text(why),
                "facts": [["Price", "$0 · mystery title" if is_mystery else "$0 · keep forever"], ["Unlocks", pretty_start], ["Window", window]],
                "link": "https://store.epicgames.com/en-US/free-games", "linkLabel": "Open Epic free games",
                "score": 88 if is_mystery else 85, "date": iso_utc(start), "expires": iso_utc(start),
                "tags": " ".join([title, "epic", "free", "giveaway", "next up", desc]).lower(),
                "_rawDescription": desc or ("The title is still a mystery until the giveaway unlocks." if is_mystery else ""),
            })
    return cards


# --------------------------------------------------------------------------
# Trending / upcoming TV + movies
# --------------------------------------------------------------------------
def episode_label(season, numbers: list[int], count: int) -> str:
    valid = sorted(n for n in numbers if n is not None)
    if count > 1:
        if season is not None and len(valid) >= 2:
            low, high = valid[0], valid[-1]
            return f"Season {season} premiere · {count} episodes" if low == 1 else f"S{season}E{low}–E{high}"
        return f"Season {season} · {count} episodes" if season is not None else f"{count} new episodes"
    number = valid[0] if valid else None
    if season is not None and number == 1:
        return f"Season {season} premiere"
    if season is not None and number is not None:
        return f"S{season}E{number}"
    return f"Season {season}" if season is not None else "New episode"


def fetch_streaming_tv(now: dt.datetime, limit: int, days: int) -> list[dict]:
    if limit <= 0:
        return []
    base = et_date(now)
    dates = [(base + dt.timedelta(days=offset)).isoformat() for offset in range(max(1, days))]

    def fetch_day(date: str):
        try:
            return get_json(TVMAZE_SCHEDULE.format(date=date), timeout=18)
        except Exception as exc:
            log(f"WARN TVmaze {date} failed: {exc}")
            return []

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(7, len(dates))) as pool:
        day_results = list(pool.map(fetch_day, dates))
    episodes = [episode for day in day_results if isinstance(day, list) for episode in day]

    grouped: dict[tuple, dict] = {}
    for episode in episodes:
        show = ((episode or {}).get("_embedded") or {}).get("show") or {}
        airdate = (episode or {}).get("airdate")
        channel = clean_text((show.get("webChannel") or {}).get("name") or "")
        platform = PLATFORM_MAP.get(channel)
        if not show.get("id") or not airdate or not platform:
            continue
        if show.get("type") and show["type"] not in STREAM_TYPES:
            continue
        if STREAM_BLOCK_RE.search(show.get("name") or ""):
            continue
        key = (show["id"], airdate)
        group = grouped.setdefault(key, {"show": show, "platform": platform, "airdate": airdate, "episodes": []})
        group["episodes"].append(episode)

    candidates = []
    for group in grouped.values():
        show, platform, airdate, eps = group["show"], group["platform"], group["airdate"], group["episodes"]
        first = eps[0]
        try:
            season = int(first.get("season")) if first.get("season") is not None else None
        except (TypeError, ValueError):
            season = None
        numbers = []
        for ep in eps:
            try:
                numbers.append(int(ep.get("number")) if ep.get("number") is not None else None)
            except (TypeError, ValueError):
                numbers.append(None)
        valid_numbers = [n for n in numbers if n is not None]
        count = len(eps)
        image = (((show.get("image") or {}).get("original")) or ((show.get("image") or {}).get("medium"))
                 or ((first.get("image") or {}).get("original")) or ((first.get("image") or {}).get("medium")) or "")
        weight = float(show.get("weight") or 0)
        if not image and weight < 90:
            continue
        label = episode_label(season, valid_numbers, count)
        info = airdate_info(airdate, now)
        is_premiere = (1 in valid_numbers) if count > 1 else bool(valid_numbers and valid_numbers[0] == 1)
        summary = trim_to(clean_text(show.get("summary") or ""), 520)
        genres = [clean_text(g) for g in (show.get("genres") or []) if clean_text(g)]
        clean_name = display_title(show.get("name"))
        title_suffix = ""
        if season is not None and (count > 1 or is_premiere):
            title_suffix = f" · Season {season}"
        elif season is not None and valid_numbers:
            title_suffix = f" · S{season}E{valid_numbers[0]}"
        when_phrase = "today" if info["diff"] == 0 else "tomorrow" if info["diff"] == 1 else f"on {info['label']}"
        if count > 1:
            release_note = (f"The first {count} episodes of Season {season} drop at once." if season is not None and 1 in valid_numbers
                            else f"{label} drop together.")
        elif is_premiere:
            release_note = f"Season {season} premieres." if season is not None else "It is a series premiere."
        elif season is not None and valid_numbers:
            release_note = f"The new episode is S{season}E{valid_numbers[0]}."
        else:
            release_note = "A new episode drops."
        why = clean_text(
            f"{clean_name} arrives on {platform} {when_phrase}. {release_note}"
            f"{' ' + ensure_sentence(trim_to(summary, 135)) if summary else ''}"
        )
        score = clamp(64 + weight * 0.27 + (4 if is_premiere else 0) + (2 if count > 1 else 0), 70, 97)
        raw_desc = " ".join(x for x in [summary, "Genres: " + ", ".join(genres) + "." if genres else "",
                                        "This is a season premiere." if is_premiere else ""] if x)
        candidates.append({
            "id": f"tv-{show['id']}-{airdate}", "category": "streaming",
            "title": f"{clean_name}{title_suffix}", "source": platform,
            "eyebrow": f"Upcoming · {platform}", "deadline": f"Streams {info['label'].lower()}" if info["diff"] <= 1 else f"Streams {info['label']}",
            "badge": info["badge"], "badgeTone": "pink", "image": image, "imageLayout": "poster",
            "imageAlt": f"{clean_name} poster", "why": why,
            "facts": [["Date", info["label"]], ["Platform", platform], ["Episode", label]],
            "link": show.get("url") or f"https://www.tvmaze.com/shows/{show['id']}",
            "linkLabel": "View show details", "score": score, "date": f"{airdate}T12:00:00Z", "expires": None,
            "tags": " ".join([show.get("name") or "", platform, "streaming", "upcoming",
                              "premiere" if is_premiere else "new episode", " ".join(genres), summary[:300]]).lower(),
            "_rawDescription": raw_desc,
        })

    candidates.sort(key=lambda c: (-c["score"], c["date"]))
    chosen, per_platform = [], {}
    for card in candidates:
        if per_platform.get(card["source"], 0) >= 2:
            continue
        chosen.append(card)
        per_platform[card["source"]] = per_platform.get(card["source"], 0) + 1
        if len(chosen) >= limit:
            break
    if len(chosen) < limit:
        for card in candidates:
            if card not in chosen:
                chosen.append(card)
                if len(chosen) >= limit:
                    break
    return sorted(chosen, key=lambda c: (c["date"], -c["score"]))


def rss_label(value) -> str:
    if isinstance(value, dict):
        return clean_text(value.get("label") or "")
    return clean_text(value)


def fetch_top_movies(now: dt.datetime, limit: int) -> list[dict]:
    if limit <= 0:
        return []
    payload = get_json(APPLE_TOP_MOVIES, timeout=25)
    entries = ((payload.get("feed") or {}).get("entry") or [])
    if isinstance(entries, dict):
        entries = [entries]
    cards = []
    for rank, entry in enumerate(entries[: max(limit * 2, 6)], start=1):
        title = display_title(rss_label(entry.get("im:name")))
        summary = clean_text(rss_label(entry.get("summary")))
        if not title:
            continue
        images = entry.get("im:image") or []
        image = rss_label(images[-1]) if images else ""
        image = re.sub(r"/\d+x\d+bb\.(?:png|jpe?g|webp)$", "/600x900bb.jpg", image, flags=re.I)
        links = entry.get("link") if isinstance(entry.get("link"), list) else [entry.get("link")]
        link = ""
        for item in links:
            if isinstance(item, dict) and (item.get("attributes") or {}).get("href"):
                link = item["attributes"]["href"]
                break
        link = link or "https://tv.apple.com/us/charts/movies"
        price = rss_label(entry.get("im:price")) or "Check price"
        released = parse_iso(rss_label(entry.get("im:releaseDate")))
        is_preorder = bool(released and released > now)
        status = "pre-order" if is_preorder else "rent or buy"
        rank_word = "No. 1" if rank == 1 else f"No. {rank}"
        desc_text = trim_to(summary, 150)
        why = clean_text(
            f"{title} sits at {rank_word} on the Apple TV top-movie chart. "
            f"{ensure_sentence(desc_text) if desc_text else ''} It is available to {status} digitally."
        )
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:32]
        cards.append({
            "id": f"movie-apple-{rank}-{slug}",
            "category": "streaming", "title": title, "source": "Apple TV",
            "eyebrow": f"Trending movie · #{rank} on Apple TV",
            "deadline": f"{'Pre-order' if is_preorder else 'Top chart'} · #{rank} movie",
            "badge": f"#{rank} MOVIE", "badgeTone": "red" if rank == 1 else "amber" if rank == 2 else "pink",
            "image": image, "imageLayout": "poster", "imageAlt": f"{title} movie poster", "why": why,
            "facts": [["Chart", f"#{rank} · Apple TV top movies"], ["Price", f"{price} · {status}"],
                      ["Format", "Movie · Digital"]],
            "link": link, "linkLabel": "Open on Apple TV",
            "score": clamp(92 - (rank - 1) * 2, 78, 92),
            "date": iso_utc(released or now), "expires": None,
            "tags": " ".join([title, "apple tv", "movie", "streaming", "trending", "top chart", desc_text]).lower(),
            "_rawDescription": summary,
        })
        if len(cards) >= limit:
            break
    return cards


def fetch_streaming(now: dt.datetime, limit: int, days: int) -> list[dict]:
    if limit <= 0:
        return []
    max_tv = max(1, limit - 2) if limit >= 2 else 1
    tv_cards: list[dict] = []
    try:
        tv_cards = fetch_streaming_tv(now, max_tv, days)
    except Exception as exc:
        log(f"WARN TVmaze source failed: {exc}")
    movie_slots = min(3, max(1, limit - len(tv_cards))) if limit > 1 else 0
    movie_cards: list[dict] = []
    if movie_slots:
        try:
            movie_cards = fetch_top_movies(now, movie_slots)
        except Exception as exc:
            log(f"WARN Apple TV movie chart failed: {exc}")
    return (tv_cards + movie_cards)[:limit]


# --------------------------------------------------------------------------
# Steam patch notes (keeps the Fresh Patch Notes channel alive)
# --------------------------------------------------------------------------
def clean_patch_body(body: str) -> str:
    text = clean_text(body)
    text = re.sub(r"^An update to .*? has been released\.?\s*", "", text, flags=re.I)
    text = re.sub(r"The update will be applied automatically when you restart .*?\.\s*", "", text, flags=re.I)
    text = re.sub(r"The major changes include:\s*", "", text, flags=re.I)
    return text


def fetch_patch_for_game(appid: int, name: str, priority: float, now: dt.datetime) -> dict | None:
    payload = get_json(STEAM_NEWS.format(appid=appid), timeout=15)
    items = (((payload.get("appnews") or {}).get("newsitems")) or [])
    for item in items:
        title = clean_text(item.get("title") or "")
        body = clean_patch_body(item.get("contents") or "")
        if not title or not body:
            continue
        haystack = f"{title} {body[:600]}"
        if PATCH_BLOCK_RE.search(title) or not PATCH_POSITIVE_RE.search(haystack):
            continue
        published = dt.datetime.fromtimestamp(float(item.get("date") or 0), dt.timezone.utc)
        if published > now + dt.timedelta(hours=6) or published < now - dt.timedelta(days=14):
            continue
        major = bool(re.search(r"season\s*\d+|major|expansion|content update|new hero|firefight|chapter", title, re.I))
        hotfix = bool(re.search(r"hotfix", title, re.I))
        badge = "MAJOR UPDATE" if major else "HOTFIX" if hotfix else "UPDATE"
        tone = "amber" if hotfix else "cyan"
        published_local = published.astimezone(ET)
        date_label = f"{MONTHS[published_local.month - 1]} {published_local.day}, {published_local.year}"
        excerpt = trim_to(body, 220)
        why = clean_text(
            f"{name} shipped a new update on {date_label}: {trim_to(body, 175)}"
        )
        gid = str(item.get("gid") or "")
        age_hours = max(0.0, (now - published).total_seconds() / 3600)
        score = clamp(78 + priority * 12 + (4 if major else 2 if hotfix else 0) + (4 if age_hours <= 24 else 1 if age_hours <= 72 else 0), 72, 96)
        return {
            "id": f"patch-{appid}-{gid}", "category": "patches", "title": name, "source": "Steam News",
            "eyebrow": trim_to(title, 46), "deadline": f"Patched {MONTHS[published_local.month - 1]} {published_local.day}",
            "badge": badge, "badgeTone": tone, "image": STEAM_HEADER.format(appid=appid),
            "imageAlt": f"{name} Steam header art", "why": why,
            "facts": [["Released", date_label], ["Game", name], ["Focus", trim_to(title, 44)]],
            "link": STEAM_NEWS_LINK.format(appid=appid, gid=gid), "linkLabel": "Read full patch notes",
            "score": score, "date": iso_utc(published), "expires": None,
            "tags": " ".join([name, "patch notes", "update", badge.lower(), title, body[:180]]).lower(),
            "_rawDescription": trim_to(body, 520),
        }
    return None


def fetch_patches(now: dt.datetime, limit: int) -> list[dict]:
    if limit <= 0:
        return []
    def one(game):
        appid, name, priority = game
        try:
            return fetch_patch_for_game(appid, name, priority, now)
        except Exception as exc:
            log(f"WARN Steam News {name} failed: {exc}")
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(PATCH_GAMES)) as pool:
        found = [card for card in pool.map(one, PATCH_GAMES) if card]
    found.sort(key=lambda c: (-c["score"], c["date"]))
    return found[:limit]


# --------------------------------------------------------------------------
# DLC + recent announcements from game news sites (shown in Patch Notes)
# --------------------------------------------------------------------------
def _xml_child_text(node, names: tuple[str, ...]) -> str:
    for child in list(node):
        tag = str(child.tag).split("}")[-1].lower()
        if tag in names:
            text = " ".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _xml_link(node) -> str:
    for child in list(node):
        tag = str(child.tag).split("}")[-1].lower()
        if tag != "link":
            continue
        href = child.attrib.get("href")
        if href:
            return href.strip()
        if child.text and child.text.strip():
            return child.text.strip()
    return ""


def _xml_image(node) -> str:
    for child in list(node):
        tag = str(child.tag).split("}")[-1].lower()
        if tag in ("content", "thumbnail", "enclosure"):
            url = child.attrib.get("url") or ""
            if url and re.search(r"\.(jpe?g|png|webp)(\?|$)|image", url + " " + child.attrib.get("type", ""), re.I):
                return url.strip()
    desc = _xml_child_text(node, ("encoded", "description", "summary"))
    match = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', desc, re.I)
    return match.group(1) if match else ""


def _parse_feed_date(node, now: dt.datetime) -> dt.datetime | None:
    raw = _xml_child_text(node, ("pubdate", "published", "updated", "date"))
    if not raw:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except Exception:
        return parse_iso(raw)


def fetch_announcements(now: dt.datetime, limit: int) -> list[dict]:
    """Recent DLC / release / announcement headlines from gaming news RSS feeds."""
    if limit <= 0:
        return []
    found: list[dict] = []
    seen_links: set[str] = set()
    for source_name, feed_url in NEWS_FEEDS:
        try:
            xml_text = http_request(
                feed_url, timeout=15,
                headers={"Accept": "application/rss+xml,application/xml,text/xml,*/*"},
            )
            root = ET_XML.fromstring(xml_text)
        except Exception as exc:
            log(f"WARN news feed {source_name} failed: {type(exc).__name__}")
            continue
        for node in root.iter():
            if str(node.tag).split("}")[-1].lower() not in ("item", "entry"):
                continue
            link = _xml_link(node)
            if not link or not re.match(r"^https?://", link) or link in seen_links:
                continue
            title = clean_text(_xml_child_text(node, ("title",)))
            summary = clean_text(_xml_child_text(node, ("description", "summary", "encoded")))
            if not title or NEWS_BLOCK_RE.search(title):
                continue
            hay = f"{title} {summary[:500]}"
            if not NEWS_POSITIVE_RE.search(hay):
                continue
            published = _parse_feed_date(node, now)
            if not published or published > now + dt.timedelta(hours=6) or published < now - dt.timedelta(days=10):
                continue
            title = re.sub(r"\s+[-|]\s+" + re.escape(source_name) + r"\s*$", "", title, flags=re.I).strip()
            if re.search(r"\b(dlc|expansion|expansion pass)\b", hay, re.I):
                badge, tone = "DLC", "amber"
            elif re.search(r"\b(out now|available now|launched|released|release date|releases? (?:on|this|next)|coming out)\b", hay, re.I):
                badge, tone = "NEW RELEASE", "lime"
            elif re.search(r"\b(announce[sd]?|announcement|reveal(?:s|ed)?|coming soon|coming to|roadmap|in development)\b", hay, re.I):
                badge, tone = "ANNOUNCED", "cyan"
            else:
                badge, tone = "NEWS", "violet"
            published_local = published.astimezone(ET)
            date_label = f"{MONTHS[published_local.month - 1]} {published_local.day}, {published_local.year}"
            gid = hashlib.sha1(link.encode("utf-8")).hexdigest()[:12]
            age_hours = max(0.0, (now - published).total_seconds() / 3600)
            score = clamp(84 + (6 if badge == "DLC" else 4 if badge == "NEW RELEASE" else 2)
                          + (4 if age_hours <= 24 else 2 if age_hours <= 72 else 0), 76, 96)
            seen_links.add(link)
            found.append({
                "id": f"patch-news-{gid}", "category": "patches", "title": title[:120], "source": source_name,
                "eyebrow": "DLC & announcements",
                "deadline": f"{badge.title()} · {MONTHS[published_local.month - 1]} {published_local.day}",
                "badge": badge, "badgeTone": tone,
                "image": _xml_image(node) or NEWS_FALLBACK_IMAGE,
                "imageAlt": f"{title[:80]} announcement art",
                "why": clean_text(f"{source_name} reports: {title}. {trim_to(summary, 180)}" if summary else f"{source_name} reports: {title}."),
                "facts": [["Released", date_label], ["Source", source_name], ["Focus", trim_to(title, 44)]],
                "link": link, "linkLabel": "Read announcement",
                "score": score, "date": iso_utc(published), "expires": None,
                "tags": " ".join([title, summary[:200], source_name, badge.lower(), "dlc", "expansion", "announcement", "release", "news"]).lower(),
                "_rawDescription": trim_to(summary or title, 520),
            })
    found.sort(key=lambda c: (-c["score"], c["date"]))
    return found[:limit]


# --------------------------------------------------------------------------
# Local fallback copy (used when DeepSeek is unavailable)
# --------------------------------------------------------------------------
def local_copy(card: dict) -> dict:
    title, category = card["title"], card["category"]
    facts = {key: value for key, value in card["facts"]}
    desc = card.get("_rawDescription") or ""

    if category == "free":
        if card["badge"] == "FREE NOW":
            hook = f"{title} is free on the Epic Games Store right now, and it is yours to keep."
            context = f"The current Epic giveaway is {title}. The claim deadline is {facts.get('Claim by', card['deadline'])}."
            payoff = "That is zero dollars with no catch beyond the clock. Claim it once and it stays in your library for good."
            alt_hooks = [f"Free game alert: {title} costs nothing right now.",
                         f"You can add {title} to your library for zero dollars today."]
        else:
            hook = f"Epic's next giveaway is {title}, and the clock is already ticking."
            context = f"{title} unlocks on Epic soon. The unlock time is {facts.get('Unlocks', card['deadline'])}."
            payoff = f"The listing says {facts.get('Window', 'a limited window')}, so there is not much time to claim it. Set a reminder now."
            alt_hooks = [f"A new Epic giveaway called {title} lands soon, and the window is short.",
                         f"Mark your calendar: {title} is about to go free on Epic."]
        cta = "Open Epic, claim it. Link in bio."
        alt_ctas = ["Set a reminder, claim it. Link in bio.",
                    "Share this with a friend who never misses a free game. Link in bio."]
    elif category == "steam":
        price = facts.get("Price", "the sale price")
        now_price = price.split(" · ")[0]
        discount = facts.get("Discount", "a discount")
        ends = facts.get("Ends", "soon")
        disc_txt = discount if discount.strip().lower().endswith("off") else f"{discount} off"
        hook = f"{title} is down to {now_price} on Steam with {disc_txt}. Shit, that is cheap."
        context = f"{title} is on sale on Steam at {price}."
        if desc:
            context += " " + fit_words(desc, 10)
        payoff = f"The {disc_txt} lasts until {ends}. That is the current Steam price, and it can reset when the timer runs out."
        cta = "Open Steam, grab the deal. Link in bio."
        alt_hooks = [f"{disc_txt} {title} on Steam, but the clock is running.",
                     f"If {title} was on your wishlist, this discount is worth a look."]
        alt_ctas = ["Check the specs on Steam. Link in bio.",
                    "Send this to your co-op partner and split the savings. Link in bio."]
    elif category == "streaming":
        show_name = title.split(" · ")[0]
        hook = f"{title} is one of the streaming picks worth your attention right now."
        context = f"{title} is featured on {card['source']}."
        snippet = desc or card["why"]
        if snippet:
            context += " " + fit_words(snippet, 15)
        if "Episode" in facts:
            date_text = facts.get("Date", "soon")
            if date_text in {"Today", "Tomorrow"}:
                date_text = date_text.lower()
            payoff = (f"{show_name} streams {date_text} on {facts.get('Platform', card['source'])}. "
                      "Add it to your watchlist before the group chat moves on.")
        elif "Chart" in facts:
            rank = facts["Chart"].split(" · ")[0]
            payoff = (f"{show_name} holds the {rank} spot on {card['source']}. "
                      f"It is listed at {facts.get('Price', 'the current price')}, so add it before the group chat moves on.")
        else:
            payoff = f"Check it out now. Here is the timing: {card['deadline']}. Add it before the group chat moves on."
        cta = "Add it to your watchlist. Link in bio."
        alt_hooks = [f"Your next watch might be {title}, and it is already getting attention.",
                     f"{title} is trending on {card['source']}, so here is the quick version."]
        alt_ctas = ["Add it to your watchlist and tell me what you think. Link in bio.",
                    "Share this with the friend who always asks what to watch. Link in bio."]
    else:
        released = facts.get("Released", "recently")
        focus = facts.get("Focus", "a new update")
        badge = card.get("badge", "")
        if badge in ("DLC", "ANNOUNCED", "NEW RELEASE", "NEWS"):
            hook = f"Well, damn. {title} is making waves in the games world right now."
            context = f"{card.get('source', 'Game news')} reports on {title}."
            if desc:
                context += " " + fit_words(desc, 14)
            payoff = f"The story landed on {released}. Check the full announcement before it gets buried in your feed."
            cta = "See what is coming next. Link in bio."
            alt_hooks = [f"New game announcement: {title}.", f"Here is the latest on {title}."]
            alt_ctas = ["Read the full announcement. Link in bio.",
                        "Share this with your squad and compare notes. Link in bio."]
        else:
            hook = f"{title} just shipped a fresh update, and here is what changed."
            context = f"The new {title} patch is live on Steam, focused on {fit_words(focus, 6)}"
            if desc:
                context += " " + fit_words(desc, 12)
            payoff = f"The update arrived on {released}. Read the notes before you jump back in, then update the game and play."
            cta = "Read the full patch notes. Link in bio."
            alt_hooks = [f"New patch alert for {title}.", f"{title} players, take note: a fresh update is live."]
            alt_ctas = ["Check the full notes. Link in bio.",
                        "Update the game and see what changed for yourself. Link in bio."]

    return {
        "eyebrow": card["eyebrow"],
        "why": card["why"],
        "pitch": {
            "hook": clean_text(hook), "context": clean_text(context), "payoff": clean_text(payoff), "cta": cta,
            "altHooks": [clean_text(alt_hooks[0]), clean_text(alt_hooks[1])],
            "altCtas": [clean_text(alt_ctas[0]), clean_text(alt_ctas[1])],
        },
    }


# --------------------------------------------------------------------------
# DeepSeek (deepseek-flash)
# --------------------------------------------------------------------------
SYSTEM_PROMPT = """You are the editor of PlaySignal, a concise plain-English briefing about game deals, free games, streaming picks, patches, DLC, and recent game announcements. Write like a sharp friend texting the group chat: concrete, useful, short sentences, no hype.

Return ONLY a valid JSON object with this exact shape:
{
  "ticker": [{"tag": "STEAM", "tone": "steam", "text": "short standalone ticker line"}],
  "items": {
    "<candidate id>": {
      "eyebrow": "2 to 5 word kicker, max 40 characters",
      "why": "1 or 2 plain-English sentences, 22 to 38 words, max 300 characters",
      "pitch": {
        "hook": "8 to 16 words",
        "context": "18 to 26 words",
        "payoff": "18 to 28 words",
        "cta": "short closer ending with Link in bio.",
        "altHooks": ["8 to 16 words", "8 to 16 words"],
        "altCtas": ["short closer ending with Link in bio.", "short closer ending with Link in bio."]
      }
    }
  }
}

Rules:
- Use ONLY facts present in the input JSON. Never invent features, genres, cast, prices, dates, percentages, deadlines, platforms, or reasons to care. If a description is missing, stick to the facts provided.
- Never change a price, date, percentage, platform, or deadline in why/facts. Keep exact values there.
- Spoken pitch scripts must sound like a real person talking: use contractions, natural rhythm, no repeated words ("off off"), and never read cents. Round any dollar amount UP to the nearest whole dollar in the pitch fields only (for example $17.99 -> "18 dollars", $59.99 -> "60 dollars", $3.99 -> "4 dollars").
- US English, plain English, active voice. No emojis, hashtags, em dashes, or cliches such as "game-changer" or "you won't believe".
- Expressiveness: make the script sound like a real, animated person. Use exclamation marks, emphasis/yelling in the hook, rhetorical questions, and spoken interjections or reactions (for example ugh, phew, whew, ahem, huh, wait what, oh hell yes, seriously, a fake cough like "Ahem, anyway") when they fit naturally. Use ellipses or short pauses occasionally for timing. Keep these touches natural and sparing so nothing feels forced or out of place, and only use words the TTS voice can actually say (no bracketed stage directions like [cough] or [laugh]).
- Humor and voice: keep it playful, punchy, and casual. Casual curse words are encouraged when they fit (for example fuck, shit, damn, hell, crap, ass, fucking, bullshit) along with short reaction noises/interjections (oof, ugh, welp, phew, huh, psh, fuck yeah, hell yes); aim for one to three curses per script and use more when it genuinely lands, but do not let cursing replace the facts or turn every sentence into a swear. Hard limits: never use slurs or derogatory/discriminatory insults of any kind (including racial, ethnic, homophobic, transphobic, ableist, or religious insults), sexual content, or mean-spirited jokes about real people. Keep the cursing funny and never hateful.
- Every CTA must end with the exact spoken phrase "Link in bio." (for example: "Open Steam, grab the deal. Link in bio."). Never mention "website", "link in the pinned comment", or "link in the comments"; "Link in bio." is the only destination wording.
- why: 1 to 2 sentences, 22 to 38 words, max 300 characters. Say what it is and why it matters right now.
- pitch is a ready-to-read 30-second YouTube Short / TikTok script in four beats: hook grabs attention (8-16 words), context explains what it is (18-26 words), payoff gives the concrete price/date/deadline/release detail and why it matters (18-28 words), cta gives one clear action and ends with "Link in bio." (3-10 words).
- Word budget: for EVERY take, (hook or one altHook) + context + payoff + (cta or one altCta) must total 64 to 84 words, about 30 seconds aloud. Count the words before answering.
- altHooks: 2 genuinely different hooks (8-16 words each). altCtas: 2 genuinely different CTAs (3-10 words each, each ending with "Link in bio.").
- ticker: exactly 8 items ordered by urgency (hard deadlines and biggest picks first). tag is uppercase, max 14 characters. text is plain English, max 100 characters, self-contained, no trailing period. tone must be one of: steam, free, stream, patch, accent.
- Include an entry for every candidate id exactly as given. Never invent ids or extra top-level keys. Output must be valid JSON."""


def parse_json_loose(text: str):
    clean = str(text or "").strip()
    clean = re.sub(r"^```(?:json)?\s*", "", clean, flags=re.I)
    clean = re.sub(r"\s*```$", "", clean).strip()
    try:
        return json.loads(clean)
    except json.JSONDecodeError:
        start, end = clean.find("{"), clean.rfind("}")
        if start >= 0 and end > start:
            return json.loads(clean[start:end + 1])
        raise


def call_deepseek(api_key: str, base_url: str, model: str, thinking: str,
                  system_prompt: str, user_prompt: str, timeout: float) -> dict:
    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
        "response_format": {"type": "json_object"},
        "max_tokens": 8192,
        "stream": False,
    }
    if thinking == "enabled":
        body["thinking"] = {"type": "enabled"}
        body["reasoning_effort"] = "high"
    else:
        body["thinking"] = {"type": "disabled"}
        body["temperature"] = 0.7
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    text = http_request(endpoint, timeout=timeout, data=data, retries=0, headers={
        "Content-Type": "application/json", "Accept": "application/json", "Authorization": f"Bearer {api_key}",
    })
    payload = json.loads(text)
    choices = payload.get("choices") or []
    content = (((choices[0] if choices else {}).get("message") or {}).get("content")) or ""
    if not str(content).strip():
        raise RuntimeError("DeepSeek returned empty content")
    return {"raw": parse_json_loose(content), "usage": payload.get("usage") or {}, "model": payload.get("model") or model}


def build_ai_prompts(cards: list[dict], now: dt.datetime) -> tuple[str, str]:
    compact = [{
        "id": card["id"], "category": card["category"], "title": card["title"], "source": card["source"],
        "badge": card["badge"], "eyebrow": card["eyebrow"], "deadline": card["deadline"],
        "facts": card["facts"], "linkLabel": card["linkLabel"],
        "description": trim_to(card.get("_rawDescription") or card.get("why") or "", 480),
    } for card in cards]
    user = (
        f"Today is {iso_utc(now)}. Deadlines use US Eastern Time. "
        f"Write the JSON briefing for these {len(compact)} candidates:\n"
        + json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    )
    return SYSTEM_PROMPT, user


def clean_ai(value, max_chars: int = 0) -> str:
    if not isinstance(value, str):
        return ""
    text = re.sub(r"\s+", " ", value).strip()
    return text[:max_chars].strip() if max_chars and len(text) > max_chars else text


def normalize_ai_items(raw, cards: list[dict], fallback: dict[str, dict]) -> dict[str, dict]:
    raw_items = raw.get("items") if isinstance(raw, dict) and isinstance(raw.get("items"), dict) else {}
    result: dict[str, dict] = {}
    for card in cards:
        card_id = card["id"]
        local = fallback[card_id]
        ai = raw_items.get(card_id) if isinstance(raw_items.get(card_id), dict) else {}
        ai_pitch = ai.get("pitch") if isinstance(ai.get("pitch"), dict) else {}
        local_pitch = local["pitch"]
        eyebrow = clean_ai(ai.get("eyebrow"), 60) or local["eyebrow"]
        why = clean_ai(ai.get("why"), 400) or local["why"]
        pitch = {}
        for key, limit in (("hook", 180), ("context", 320), ("payoff", 320), ("cta", 180)):
            pitch[key] = clean_ai(ai_pitch.get(key), limit) or local_pitch[key]
        for key in ("altHooks", "altCtas"):
            raw_list = ai_pitch.get(key) if isinstance(ai_pitch.get(key), list) else []
            cleaned = [clean_ai(item, 200) for item in raw_list]
            cleaned = [item for item in cleaned if item][:2]
            while len(cleaned) < 2:
                cleaned.append(local_pitch[key][len(cleaned)])
            pitch[key] = cleaned
        result[card_id] = {"eyebrow": eyebrow, "why": why, "pitch": pitch}
    return result


# --------------------------------------------------------------------------
# Ticker
# --------------------------------------------------------------------------
def fallback_ticker(cards: list[dict]) -> list[dict]:
    by_category: dict[str, list[dict]] = {cat: [] for cat in CATEGORIES}
    for card in cards:
        by_category.setdefault(card["category"], []).append(card)
    for items in by_category.values():
        items.sort(key=lambda c: -c.get("score", 0))

    lines: list[dict] = []

    def add(tag: str, tone: str, text: str) -> None:
        text = re.sub(r"\s+", " ", text).strip().rstrip(".")
        if 8 <= len(text) <= 100 and not any(item["text"].lower() == text.lower() for item in lines):
            lines.append({"tag": tag[:14].upper(), "tone": tone, "text": text})

    # Round-robin across channels so one busy source cannot crowd out the rest.
    per_category: list[list[tuple[str, str, str]]] = []
    free_group = []
    for card in by_category.get("free", []):
        facts = {key: value for key, value in card["facts"]}
        if card["badge"] == "FREE NOW":
            text = f"{card['title']} is free on Epic · {facts.get('Claim by', card['deadline'])}"
        else:
            text = f"{card['title']} unlocks free on Epic · {facts.get('Unlocks', card['deadline'])}"
        free_group.append(("EPIC", "free", text))
    per_category.append(free_group)
    per_category.append([
        ("STEAM", "steam", f"{card['title']} is {dict(card['facts']).get('Discount', 'on sale')} on Steam · {dict(card['facts']).get('Price', '')}")
        for card in by_category.get("steam", [])
    ] + [
        ("DEALS", "steam", f"{card['title']} · {card['deadline']}") for card in by_category.get("steam", [])
    ])
    per_category.append([
        ("STREAMING", "stream", f"{card['title']} · {card['deadline']} on {card['source']}")
        for card in by_category.get("streaming", [])
    ])
    per_category.append([
        ("PATCH DAY", "patch", card["eyebrow"] if card["eyebrow"].lower().startswith(card["title"].lower())
         else f"{card['title']}: {card['eyebrow']}")
        for card in by_category.get("patches", [])
    ])
    depth = max((len(group) for group in per_category), default=0)
    for index in range(depth):
        for group in per_category:
            if index < len(group) and len(lines) < 8:
                add(*group[index])
    for group in per_category:
        for tag, tone, text in group:
            if len(lines) >= 8:
                return lines
            add(tag, tone, text)
    return lines[:8]


def merge_ticker(ai_ticker, fallback: list[dict]) -> list[dict]:
    merged: list[dict] = []
    seen: set[str] = set()

    def add(item) -> None:
        if not isinstance(item, dict):
            return
        tag, tone = clean_ai(item.get("tag"), 14).upper(), clean_ai(item.get("tone")).lower()
        text = clean_ai(item.get("text"), 130).rstrip(".")
        if not tag or tone not in TICKER_TONES or len(text) < 8 or text.lower() in seen:
            return
        seen.add(text.lower())
        merged.append({"tag": tag, "tone": tone, "text": text[:110]})

    for item in ai_ticker if isinstance(ai_ticker, list) else []:
        add(item)
        if len(merged) >= 8:
            break
    for item in fallback:
        if len(merged) >= 8:
            break
        add(item)
    return merged[:8]


# --------------------------------------------------------------------------
# Validation + output
# --------------------------------------------------------------------------
def public_card(card: dict) -> dict:
    return {key: value for key, value in card.items() if not key.startswith("_")}


def validate_payload(payload: dict) -> None:
    errors: list[str] = []
    for card in payload.get("signals") or []:
        offers = card.get("offers") if isinstance(card, dict) else None
        if offers is None:
            continue
        if not isinstance(offers, list):
            errors.append(f"{card.get('id') or 'card'}: offers must be a list")
            continue
        for offer in offers:
            if not isinstance(offer, dict) or not isinstance(offer.get("label"), str) or not offer["label"].strip():
                errors.append(f"{card.get('id') or 'card'}: offer is missing a label")
            elif not re.match(r"^https?://", str(offer.get("url") or "")):
                errors.append(f"{card.get('id') or 'card'}: offer has an invalid url")
    support = payload.get("support")
    if support is not None:
        if not isinstance(support, dict):
            errors.append("support must be an object")
        elif support:
            if not isinstance(support.get("label"), str) or not support["label"].strip():
                errors.append("support is missing a label")
            if not re.match(r"^https?://", str(support.get("url") or "")):
                errors.append("support has an invalid url")
    ticker = payload.get("ticker")
    signals = payload.get("signals")
    if not isinstance(ticker, list) or not ticker:
        errors.append("ticker must be a non-empty list")
    else:
        for i, item in enumerate(ticker):
            if not isinstance(item, dict) or not item.get("tag") or not item.get("text") or item.get("tone") not in TICKER_TONES:
                errors.append(f"ticker[{i}] is invalid")
    if not isinstance(signals, list) or not signals:
        errors.append("signals must be a non-empty list")
        signals = []
    ids: set[str] = set()
    required = ("id", "category", "title", "source", "eyebrow", "deadline", "badge", "badgeTone",
                "image", "imageAlt", "why", "link", "linkLabel", "date", "tags")
    for i, card in enumerate(signals):
        label = card.get("id") or f"signals[{i}]"
        for field in required:
            if not isinstance(card.get(field), str) or not card[field].strip():
                errors.append(f"{label}: missing {field}")
        if card.get("id") in ids:
            errors.append(f"{label}: duplicate id")
        ids.add(card.get("id"))
        if card.get("category") not in CATEGORIES:
            errors.append(f"{label}: invalid category")
        if card.get("badgeTone") not in BADGE_TONES:
            errors.append(f"{label}: invalid badgeTone")
        facts = card.get("facts")
        if not isinstance(facts, list) or len(facts) < 2 or any(not isinstance(f, list) or len(f) != 2 for f in facts):
            errors.append(f"{label}: facts must contain at least 2 [label, value] pairs")
        if not isinstance(card.get("score"), int) or not 0 <= card["score"] <= 100:
            errors.append(f"{label}: score must be 0-100")
        if not re.match(r"^https?://", card.get("link") or ""):
            errors.append(f"{label}: invalid link")
        if card.get("image") and not re.match(r"^https?://", card["image"]):
            errors.append(f"{label}: invalid image URL")
        if card.get("expires") is not None and parse_iso(card["expires"]) is None:
            errors.append(f"{label}: invalid expires")
        pitch = card.get("pitch")
        if not isinstance(pitch, dict):
            errors.append(f"{label}: missing pitch")
            continue
        for key in ("hook", "context", "payoff", "cta"):
            if not clean_ai(pitch.get(key)):
                errors.append(f"{label}: pitch.{key} missing")
        for key in ("altHooks", "altCtas"):
            values = pitch.get(key)
            if not isinstance(values, list) or len(values) < 2 or any(not clean_ai(v) for v in values[:2]):
                errors.append(f"{label}: pitch.{key} must contain 2 strings")
    if errors:
        raise ValueError("Refusing to write invalid data.json:\n - " + "\n - ".join(errors[:20]))


def atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(temp, path)


# --------------------------------------------------------------------------
# Optional affiliate links (public IDs come from repo Variables, never secrets)
# --------------------------------------------------------------------------
AFFILIATE_DISCLOSURE = (
    "Some outbound links on this page are affiliate links. If you buy through them, "
    "we may earn a commission at no extra cost to you."
)
AMAZON_SEARCH_URL = "https://www.amazon.com/s?k={query}&tag={tag}"
AFFILIATE_DEFAULT_CATEGORIES = ("steam", "free", "streaming")


def parse_affiliate_templates() -> list[dict]:
    raw = os.environ.get("AFFILIATE_LINKS_JSON", "").strip()
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError:
        log("WARN AFFILIATE_LINKS_JSON is not valid JSON; ignoring affiliate offers.")
        return []
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        log("WARN AFFILIATE_LINKS_JSON must be a JSON list; ignoring affiliate offers.")
        return []
    templates: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()[:48]
        url = str(item.get("url") or item.get("urlTemplate") or "").strip()
        if not label or not url:
            continue
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            log("WARN Ignoring affiliate offer with a non-http(s) URL template.")
            continue
        raw_cats = item.get("categories")
        if isinstance(raw_cats, list):
            cats = [str(c).strip().lower() for c in raw_cats if str(c).strip().lower() in CATEGORIES]
        else:
            cats = list(AFFILIATE_DEFAULT_CATEGORIES)
        if cats:
            templates.append({"label": label, "url": url, "categories": cats})
    return templates


def with_amazon_tag(url: str, tag: str) -> str:
    try:
        parts = urllib.parse.urlsplit(str(url or ""))
        host = (parts.hostname or "").lower()
        if not re.match(r"^(?:[a-z0-9-]+\.)*amazon\.[a-z.]+$", host):
            return url
        query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k != "tag"]
        query.append(("tag", tag))
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), parts.fragment))
    except Exception:
        return url


def build_affiliate_offers(card: dict, templates: list[dict], amazon_tag: str) -> list[dict]:
    offers: list[dict] = []
    existing = {str(card.get("link") or "")}
    query = urllib.parse.quote_plus(str(card.get("title") or "").strip())
    if not query:
        return offers
    for template in templates:
        if card["category"] not in template["categories"]:
            continue
        url = (template["url"]
               .replace("{query}", query)
               .replace("{title}", query)
               .replace("{category}", card["category"])
               .replace("{id}", urllib.parse.quote(str(card.get("id") or ""), safe=""))
               .replace("{url}", urllib.parse.quote(str(card.get("link") or ""), safe="")))
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or url in existing:
            continue
        offers.append({"label": template["label"], "url": url, "affiliate": True})
        existing.add(url)
    if amazon_tag and card["category"] in AFFILIATE_DEFAULT_CATEGORIES:
        url = AMAZON_SEARCH_URL.format(query=query, tag=urllib.parse.quote(amazon_tag, safe=""))
        if url not in existing:
            offers.append({"label": "Check on Amazon", "url": url, "affiliate": True})
    return offers[:3]


def apply_affiliate_links(cards: list[dict]) -> bool:
    """Attach optional affiliate offers from public env/repo variables."""
    amazon_tag = os.environ.get("AFFILIATE_AMAZON_TAG", "").strip()
    templates = parse_affiliate_templates()
    if not amazon_tag and not templates:
        return False
    active = False
    for card in cards:
        if amazon_tag:
            tagged = with_amazon_tag(card.get("link", ""), amazon_tag)
            if tagged != card.get("link"):
                card["link"] = tagged
                card["affiliate"] = True
                active = True
        offers = build_affiliate_offers(card, templates, amazon_tag)
        if offers:
            card["offers"] = offers
            active = True
    if active:
        log(f"Affiliate offers attached to {sum(1 for c in cards if c.get('offers') or c.get('affiliate'))} card(s).")
    return active


# --------------------------------------------------------------------------
# Optional support / tip link (public URL from a repo Variable, never a secret)
# --------------------------------------------------------------------------
SUPPORT_DEFAULT_LABEL = "Support PlaySignal on Ko-fi"


def build_support() -> dict:
    """Return {"url", "label"} when SUPPORT_URL is set and valid, else {}."""
    url = os.environ.get("SUPPORT_URL", "").strip()
    if not url:
        return {}
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        log("WARN SUPPORT_URL is not a valid http(s) URL; ignoring support link.")
        return {}
    label = os.environ.get("SUPPORT_LABEL", "").strip()[:40] or SUPPORT_DEFAULT_LABEL
    log("Support link attached: " + label)
    return {"url": url, "label": label}


# --------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------
def collect_sources(now: dt.datetime) -> dict[str, list[dict]]:
    steam_limit = env_int("MAX_STEAM", 6, 0, 10)
    epic_limit = env_int("MAX_EPIC", 3, 0, 5)
    streaming_limit = env_int("MAX_STREAMING", 6, 0, 10)
    patch_limit = env_int("MAX_PATCHES", 5, 0, 8)
    announcement_limit = env_int("MAX_ANNOUNCEMENTS", 3, 0, 6)
    streaming_days = env_int("STREAMING_DAYS", 7, 1, 7)

    def fetch_all_patch_notes():
        notes = fetch_patches(now, patch_limit)
        announcements = fetch_announcements(now, announcement_limit)
        combined = notes + announcements
        combined.sort(key=lambda c: (-c["score"], c["date"]))
        return combined

    jobs = {
        "free": lambda: fetch_epic_freebies(now, epic_limit),
        "steam": lambda: fetch_steam_deals(now, steam_limit),
        "streaming": lambda: fetch_streaming(now, streaming_limit, streaming_days),
        "patches": fetch_all_patch_notes,
    }
    groups: dict[str, list[dict]] = {key: [] for key in jobs}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {pool.submit(fn): name for name, fn in jobs.items()}
        for future in concurrent.futures.as_completed(futures):
            name = futures[future]
            try:
                groups[name] = future.result()
            except Exception as exc:
                log(f"WARN {name} source failed: {exc}")
                groups[name] = []
    for name in ("free", "steam", "streaming", "patches"):
        log(f"Fetched {len(groups[name])} {name} card(s)")
    return groups


def refresh(output: Path, use_ai: bool = True, now: dt.datetime | None = None) -> dict:
    load_dotenv()
    now = now or utc_now()
    log(f"Refreshing PlaySignal for {iso_utc(now)}")
    groups = collect_sources(now)
    cards = [card for category in CATEGORIES for card in groups.get(category, [])]
    if not cards:
        raise RuntimeError("All live sources failed or returned nothing; keeping the existing data.json untouched.")

    seen_ids: set[str] = set()
    unique_cards = []
    for card in cards:
        if card["id"] not in seen_ids:
            seen_ids.add(card["id"])
            unique_cards.append(card)
    cards = unique_cards
    fallback = {card["id"]: local_copy(card) for card in cards}
    fallback_lines = fallback_ticker(cards)

    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    model = os.environ.get("DEEPSEEK_MODEL", "deepseek-flash").strip() or "deepseek-flash"
    base_url = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip() or "https://api.deepseek.com"
    thinking = os.environ.get("DEEPSEEK_THINKING", "disabled").strip().lower()
    timeout = float(env_int("DEEPSEEK_TIMEOUT", 150, 10, 600))
    ai_items: dict[str, dict] = {}
    ai_lines: list = []

    if use_ai and api_key:
        system_prompt, user_prompt = build_ai_prompts(cards, now)
        for attempt in (1, 2):
            try:
                log(f"Calling DeepSeek ({model}, thinking={thinking}) — attempt {attempt}/2")
                result = call_deepseek(api_key, base_url, model, thinking, system_prompt, user_prompt, timeout)
                ai_items = normalize_ai_items(result["raw"], cards, fallback)
                ai_lines = result["raw"].get("ticker") if isinstance(result["raw"], dict) else []
                usage = result.get("usage") or {}
                tokens = usage.get("total_tokens")
                log(f"DeepSeek OK — {len(ai_items)}/{len(cards)} cards enriched" + (f" — {tokens} tokens" if tokens else ""))
                break
            except Exception as exc:
                log(f"WARN DeepSeek attempt {attempt} failed: {exc}")
                if attempt == 2:
                    log("WARN DeepSeek unavailable; using local fallback copy.")
    elif use_ai:
        log("WARN DEEPSEEK_API_KEY is not set; using local fallback copy.")
    else:
        log("DeepSeek disabled with --no-ai; using local fallback copy.")

    for card in cards:
        copy = ai_items.get(card["id"]) or fallback[card["id"]]
        card["eyebrow"] = copy["eyebrow"]
        card["why"] = copy["why"]
        card["pitch"] = copy["pitch"]

    affiliate_active = apply_affiliate_links(cards)
    support = build_support()
    payload = {
        "updatedAt": iso_utc(now),
        "ticker": merge_ticker(ai_lines, fallback_lines),
        "affiliateDisclosure": AFFILIATE_DISCLOSURE if affiliate_active else "",
        "support": support,
        "signals": [public_card(card) for card in cards],
    }
    validate_payload(payload)
    atomic_write_json(output, payload)
    counts = {category: sum(1 for c in payload["signals"] if c["category"] == category) for category in CATEGORIES}
    log("Wrote " + str(output) + " — " + ", ".join(f"{count} {name}" for name, count in counts.items())
        + f", {len(payload['ticker'])} ticker lines")
    return payload


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Refresh PlaySignal data.json from live sources.")
    parser.add_argument("--no-ai", action="store_true", help="skip DeepSeek and use local fallback copy")
    parser.add_argument("--output", type=Path, default=DATA_FILE, help="output JSON path (default: data.json)")
    args = parser.parse_args(argv)
    try:
        refresh(args.output.resolve(), use_ai=not args.no_ai)
        return 0
    except Exception as exc:
        log(f"ERROR {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
