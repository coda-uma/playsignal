#!/usr/bin/env python3
"""Shared short-link config, slug registry, and URL helpers for PlaySignal.

One switch changes the public short domain everywhere:
    PLAYSIGNAL_BASE_URL=https://play-signal.org   (default)
Optional:
    PLAYSIGNAL_SITE_URL=https://play-signal.org/  (main hub URL if hosted elsewhere)

Stdlib only, no secrets, no machine-specific paths. Imported by make_video.py,
make_carousel.py, make_calendar.py, build_short_links.py and update_data.py.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
REGISTRY_FILE = ROOT / "links.json"
DEFAULT_BASE_URL = "https://play-signal.org"

# Category hub pages: /steam, /free, /streaming, /patches (+ /epic alias of /free)
CATEGORY_PATHS = {"free": "free", "steam": "steam", "streaming": "streaming", "patches": "patches"}
CATEGORY_ALIASES = {"epic": "free"}
CATEGORY_LABELS = {
    "free": "Free Games",
    "steam": "Steam Deals",
    "streaming": "Streaming Picks",
    "patches": "Patch Notes & DLC",
}

# Clean platform entry paths: play-signal.org/tiktok -> hub with ?utm_source=tiktok
PLATFORM_REDIRECTS = {
    "tiktok": ("tiktok", "bio"),
    "youtube": ("youtube", "bio"),
    "instagram": ("instagram", "bio"),
    "bio": ("social", "bio"),
}

# Short, readable, stable per-deal slugs (exact card id or id prefix before a date suffix).
SLUG_OVERRIDES = {
    "steam-996580": "spyro",
    "steam-2668510": "red-dead",
    "steam-1888160": "armored-core",
    "steam-3065800": "marathon",
    "steam-3764200": "resident-evil",
    "steam-3357650": "pragmata",
    "epic-641526672f1141f68b0c0d2ae293e523": "skull-and-bones",
    "epic-b5d4165634b946f2a40e5162a7b6288f": "my-time-at-sandrock",
    "epic-7b086ec5e2da42aa95a0197c4bea79e2": "mystery-game-3",
    "tv-84576": "ted",
    "tv-43708": "spidey",
    "tv-48830": "only-murders",
    "tv-33234": "dragula",
    "movie-apple-1-i-play-rocky": "rocky",
    "movie-apple-2-spider-man-brand-new-day": "spider-man",
}

RESERVED_SLUGS = {
    "go", "index", "privacy", "contact", "about", "disclosure", "terms", "data", "assets", "api",
    "og-image", "og-image-v2", "og-image-v3", "sitemap", "robots", "cname", "404", "r", "share",
    "link", "links", "free", "epic", "steam", "streaming", "patches", "tiktok", "youtube",
    "instagram", "bio", "x", "twitter", "facebook", "threads",
}
RESERVED_SLUGS |= set(CATEGORY_PATHS.values()) | set(CATEGORY_ALIASES) | set(PLATFORM_REDIRECTS)

# Retired slugs that keep working as permanent one-hop redirects to their new slug.
# Keys are reserved so a future card can never take an alias path for itself.
SLUG_ALIASES = {
    # Epic first listed the card as "Mystery Game"; it was revealed as My Time at Sandrock.
    "mystery": "my-time-at-sandrock",
    "mystery-game": "mystery-game-3",
}
RESERVED_SLUGS |= set(SLUG_ALIASES)

STOP_WORDS = {
    "the", "a", "an", "of", "and", "or", "in", "on", "to", "for", "with", "at", "by", "from",
    "his", "her", "its", "is", "are", "what", "how", "why", "new", "season", "episode",
}


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or "").strip() or default


def base_url() -> str:
    """Public short-link base, e.g. https://play-signal.org (no trailing slash)."""
    raw = _env("PLAYSIGNAL_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    return raw


def base_host() -> str:
    return urlsplit(base_url()).netloc


def display_base() -> str:
    """Host (+ optional path) shown in overlays and captions: play-signal.org."""
    parts = urlsplit(base_url())
    return parts.netloc + parts.path.rstrip("/")


def site_url() -> str:
    """Main hub URL with trailing slash; same as base_url() unless overridden."""
    raw = _env("PLAYSIGNAL_SITE_URL", base_url())
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    return raw.rstrip("/") + "/"


def short_url(slug: str) -> str:
    return f"{base_url()}/{slug}"


def short_display(slug: str) -> str:
    return f"{display_base()}/{slug}"


def redirect_url(slug: str, source: str, medium: str = "bio", campaign: str = "profile") -> str:
    """Tracked destination for a platform redirect path (not shown in content)."""
    return f"{site_url()}?utm_source={source}&utm_medium={medium}&utm_campaign={campaign}"


def card_anchor(card: dict) -> str:
    return f"#signal-{card.get('id') or ''}"


def load_registry(path: Path | None = None) -> dict:
    try:
        data = json.loads((path or REGISTRY_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    links = data.get("links") if isinstance(data, dict) else {}
    return links if isinstance(links, dict) else {}


def save_registry(links: dict, path: Path | None = None, updated_at: str = "") -> None:
    target = path or REGISTRY_FILE
    payload = {"updatedAt": updated_at, "links": links}
    temp = target.with_name(f".{target.name}.tmp")
    temp.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    temp.replace(target)


def _clean_slug(raw: str) -> str:
    s = unicodedata.normalize("NFKD", str(raw or "")).encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"['’]", "", s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    s = re.sub(r"-{2,}", "-", s)
    return s[:32].strip("-")


MYSTERY_PLACEHOLDER = re.compile(r"^\s*mystery\s+game(?:\s+(\d+))?\b", re.I)


def slugify_title(title: str) -> str:
    # Epic's unrevealed giveaways are titled "Mystery Game" / "Mystery Game N — ...".
    # Keep their slug numbered so each drop gets its own link instead of reusing a
    # revealed card's slug or colliding with next week's placeholder.
    placeholder = MYSTERY_PLACEHOLDER.match(str(title or ""))
    if placeholder:
        number = placeholder.group(1)
        return f"mystery-game-{number}" if number else "mystery-game"
    s = unicodedata.normalize("NFKD", str(title or "")).encode("ascii", "ignore").decode("ascii")
    s = re.split(r"[·—–|:]|\s+-\s+", s, maxsplit=1)[0]
    s = re.sub(r"^\s*what to expect (?:from|in)\s+", "", s, flags=re.I)
    tokens = re.findall(r"[a-z0-9]+", s.lower())
    words = [t for t in tokens if t not in STOP_WORDS and not t.isdigit()]
    return _clean_slug("-".join(words[:2]) or "-".join(tokens[:2]) or "deal")


def _override_for(card_id: str) -> str:
    if not card_id:
        return ""
    base_id = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", card_id)
    for key, slug in SLUG_OVERRIDES.items():
        if card_id == key or base_id == key or card_id.startswith(key + "-"):
            return slug
    return ""


def _unique(base: str, card_id: str, registry: dict, ignore_id: str = "") -> str:
    slug = _clean_slug(base) or "deal"
    if slug in RESERVED_SLUGS:
        slug = f"{slug}-deal"
    owner = registry.get(slug) if isinstance(registry.get(slug), dict) else None
    if owner and str(owner.get("id") or "") not in ("", ignore_id):
        suffix = hashlib.sha1(card_id.encode("utf-8")).hexdigest()[:4]
        slug = f"{slug}-{suffix}"
    return slug


def find_slug_for_id(card_id: str, registry: dict | None = None) -> str:
    reg = registry if registry is not None else load_registry()
    for slug, entry in reg.items():
        if isinstance(entry, dict) and str(entry.get("id") or "") == card_id:
            return slug
    return ""


def resolve_slug(card: dict, preferred: str = "", registry: dict | None = None) -> str:
    """Resolve the stable short path for a card.

    Order: explicit override (queue/CLI) -> existing registry entry for this card id
    -> curated SLUG_OVERRIDES -> deterministic slug from the title.
    """
    reg = registry if registry is not None else load_registry()
    card_id = str(card.get("id") or "card")
    if preferred:
        return _unique(preferred, card_id, reg, ignore_id=card_id)
    existing = find_slug_for_id(card_id, reg)
    if existing and existing not in RESERVED_SLUGS:
        return existing
    slug = _override_for(card_id) or slugify_title(str(card.get("title") or "deal"))
    return _unique(slug, card_id, reg, ignore_id=card_id)
