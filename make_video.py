#!/usr/bin/env python3
"""PlaySignal autonomous short-video builder (1080x1920, 30fps, UMA voice).

Builds a branded storefront card -> captioned visual scenes -> end card video
from a data.json card, with optional trailer clips, CC0 music and editable
overrides.

Quick use:
    py make_video.py --auto --slot midday
    py make_video.py --id steam-996580 --hook "SPYRO 90% OFF" --script "..."
    py make_video.py --auto --slot morning --override my_edit.json --force

On-the-fly edits: create/edit the slot queue file
    ~/Videos/playsignal/queue/YYYY-MM-DD-<slot>.json
then rerun the same command with --force. Any field can be overridden:
cardId, title, script, hook, pill, subline, cta, caption, hashtags, voice,
rate, pitch, music, music_volume, trailer, clip_starts, out_name, date_label,
badge_label, headline, headline_left, headline_right, format, layout, cardIds.

Layouts (content_layouts.py): stack (default), fullbleed, split, roundup, countdown.
Roundup covers 3 live data.json deals (or 2+ forced via cardIds); force specific ones with
--layout roundup and queue JSON "cardIds" (or "roundup_cardIds").
Countdown = full-bleed media with a giant ENDS / CLAIM BY deadline band (steam + free).

Needs: Pillow, edge-tts, ffmpeg/ffprobe on PATH.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import urllib.request
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
except ImportError:
    sys.exit("Pillow is required: py -m pip install --user pillow")
try:
    import edge_tts
except ImportError:
    sys.exit("edge-tts is required: py -m pip install --user edge-tts")

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import playsignal_links as pl
import content_formats as cf
import content_layouts as cl
import script_engine as se
ASSETS = Path.home() / "Videos" / "playsignal"
QUEUE_DIR = ASSETS / "queue"
TRAILERS = ASSETS / "trailers"
MUSIC_DIR = ASSETS / "music" / "tracks"
SFX_DIR = ASSETS / "sfx"
TRACKER = ASSETS / "video-built.json"
W, H = 1080, 1920
ORANGE = (255, 109, 0)
ORANGE2 = (255, 154, 46)
LIME = (163, 230, 53)
WHITE = (255, 255, 255)
GRAY = (212, 212, 216)
BLACK = (0, 0, 0)
FONT_DIR = Path(os.environ.get("WINDIR", "")) / "Fonts"
LEAD = 0.40
TAIL = 0.65
VOICE = "en-US-AnaNeural"
# One consistent voice per day, rotating through a curated set so a favorite can emerge.
# Dec 19, 2026 = AnaNeural (the voice on today's videos); each following day gets the next voice.
VOICE_ROTATION_ANCHOR = dt.date(2026, 12, 19)
VOICE_ROTATION = (
    ("en-US-AnaNeural", "+12%", "+6Hz"),
    ("en-US-GuyNeural", "+12%", "+4Hz"),
    ("en-US-AriaNeural", "+12%", "+5Hz"),
    ("en-US-RogerNeural", "+10%", "+2Hz"),
    ("en-US-JennyNeural", "+12%", "+4Hz"),
    ("en-US-BrianNeural", "+10%", "+2Hz"),
    ("en-US-EmmaNeural", "+12%", "+4Hz"),
    ("en-US-AndrewNeural", "+10%", "+2Hz"),
    ("en-US-AvaNeural", "+12%", "+4Hz"),
    ("en-US-ChristopherNeural", "+8%", "+0Hz"),
    ("en-US-MichelleNeural", "+12%", "+4Hz"),
    ("en-US-EricNeural", "+10%", "+2Hz"),
    ("en-US-SteffanNeural", "+10%", "+2Hz"),
)


def voice_for_day(day: dt.date | None = None) -> tuple[str, str, str]:
    day = day or dt.datetime.now().date()
    idx = (day - VOICE_ROTATION_ANCHOR).days % len(VOICE_ROTATION)
    return VOICE_ROTATION[idx]


# Theme-matched accents: when a card's world is clearly Southern/western (Red Dead, outlaws,
# frontier...), UK, Australian, Irish or Canadian, use the closest Edge TTS locale voice and
# pace/pitch it to fit. Southern US has no dedicated Edge drawl voice, so we slow and deepen
# en-US-AndrewNeural (closest warm/weathered US male) for a country drawl feel. Queue/CLI
# `voice`, `rate`, `pitch` always win over the theme.
VOICE_THEMES = (
    {
        "id": "southern",
        "label": "southern drawl (western/country theme)",
        "voice": "en-US-AndrewNeural",
        "rate": "-8%",
        "pitch": "-6Hz",
        "keywords": (
            "red dead", "redemption", "cowboy", "cowboys", "western", "outlaw", "outlaws",
            "frontier", "heartland", "wild west", "desperado", "sheriff", "saloon", "ranch",
            "ranches", "ranger", "rangers", "six-shooter",
        ),
    },
    {
        "id": "british",
        "label": "British accent",
        "voice": "en-GB-OliverNeural",
        "rate": "+6%",
        "pitch": "+0Hz",
        "keywords": (
            "hogwarts", "harry potter", "sherlock", "peaky blinders", "british", "london",
            "england", "doctor who", "kingsman", "james bond", "downton",
        ),
    },
    {
        "id": "australian",
        "label": "Australian accent",
        "voice": "en-AU-WilliamMultilingualNeural",
        "rate": "+4%",
        "pitch": "+0Hz",
        "keywords": ("mad max", "australia", "australian", "outback", "aussie", "crocodile dundee"),
    },
    {
        "id": "irish",
        "label": "Irish accent",
        "voice": "en-IE-ConnorNeural",
        "rate": "+4%",
        "pitch": "+0Hz",
        "keywords": ("irish", "ireland", "dublin", "leprechaun"),
    },
    {
        "id": "canadian",
        "label": "Canadian accent",
        "voice": "en-CA-LiamNeural",
        "rate": "+8%",
        "pitch": "+2Hz",
        "keywords": ("canadian", "canada", "toronto", "trailer park boys"),
    },
)


def voice_theme_for_card(card: dict) -> dict | None:
    """Pick a theme voice from the card's own text (title/why/eyebrow/badge/source/facts)."""
    parts = [card.get("title"), card.get("why"), card.get("eyebrow"), card.get("badge"), card.get("source")]
    for pair in card.get("facts") or []:
        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
            parts.append(pair[1])
    text = " ".join(str(x) for x in parts if x).lower()
    if not text:
        return None
    for theme in VOICE_THEMES:
        for kw in theme["keywords"]:
            if " " in kw or "-" in kw:
                if kw in text:
                    return theme
            elif re.search(rf"\b{re.escape(kw)}s?\b", text):
                return theme
    return None


GAME_Y = 430
GAME_H = 900  # 4:5 center-crop of 16:9 gameplay: fills the frame instead of a thin 16:9 strip
GAME_CAP_Y = 1440  # captions sit right under the gameplay band, not floating in the top blur
DEFAULT_MUSIC = {
    "morning": "8bit Bossa.mp3",
    "midday": "montage-music-20130526@200928.ogg",
    "evening": "Superhero_fullmix_0.ogg",
}
SLOT_CATEGORIES = {
    "morning": ("free", "steam", "streaming"),
    "midday": ("steam", "free", "streaming"),
    "evening": ("streaming", "steam", "free"),
}


# ---------------------------------------------------------------- helpers ----
def load_font(name: str, size: int):
    for cand in (name, "impact.ttf", "ariblk.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(str(FONT_DIR / cand), size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def fit_size(name: str, text: str, max_w: int, hi: int, lo: int = 16) -> int:
    s = hi
    while s > lo and load_font(name, s).getlength(text) > max_w:
        s -= 1
    return s


def fit_wrapped(name: str, text: str, max_w: int, max_lines: int, hi: int, lo: int) -> tuple:
    size = hi
    while size > lo:
        fnt = load_font(name, size)
        lines = wrap(text, fnt, max_w)
        if len(lines) <= max_lines and all(fnt.getlength(l) <= max_w for l in lines):
            return fnt, lines
        size -= 2
    fnt = load_font(name, lo)
    return fnt, wrap(text, fnt, max_w)[:max_lines]


def wrap(text: str, fnt, max_w: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if fnt.getlength(trial) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def center(d: ImageDraw.ImageDraw, xy, text: str, font, fill, stroke: int = 0, stroke_fill=None) -> None:
    d.text(xy, text, font=font, fill=fill, anchor="mm", stroke_width=stroke, stroke_fill=stroke_fill)


def cover(im: Image.Image, w: int, h: int, fx: float = 0.5, fy: float = 0.45) -> Image.Image:
    r = max(w / im.width, h / im.height)
    nw, nh = round(im.width * r), round(im.height * r)
    im2 = im.resize((nw, nh), Image.LANCZOS)
    x = int((nw - w) * fx)
    y = int((nh - h) * fy)
    return im2.crop((x, y, x + w, y + h))


def rounded_paste(img: Image.Image, im: Image.Image, x: int, y: int, w: int, h: int, radius: int, dim: float = 1.0) -> None:
    card = cover(im, w, h)
    if dim < 1:
        card = Image.blend(card, Image.new("RGB", (w, h), BLACK), 1 - dim)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w, h], radius=radius, fill=255)
    img.paste(card, (x, y), mask)
    ImageDraw.Draw(img).rounded_rectangle([x, y, x + w, y + h], radius=radius, outline=(255, 255, 255), width=3)


def fallback_art(w: int = 1080, h: int = 1920) -> Image.Image:
    grad = Image.new("RGB", (1, h))
    grad.putdata([tuple(int((28, 44, 62)[c] + ((10, 14, 20)[c] - (28, 44, 62)[c]) * i / max(1, h - 1)) for c in range(3)) for i in range(h)])
    canvas = grad.resize((w, h)).convert("RGBA")
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse([w * 0.25, h * 0.15, w * 0.85, h * 0.55], fill=ORANGE + (80,))
    canvas.alpha_composite(layer.filter(ImageFilter.GaussianBlur(160)))
    return canvas.convert("RGB")


def fetch_image(url: str | None, dest: Path | None = None) -> Image.Image:
    if not url or not re.match(r"^https?://", str(url)):
        return fallback_art()
    try:
        if dest and dest.exists() and dest.stat().st_size > 1024:
            with Image.open(dest) as im:
                im.load()
                return im.convert("RGB")
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; PlaysignalVideo/1.0)"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            ctype = (resp.headers.get_content_type() or "").lower()
            if getattr(resp, "status", 200) != 200 or not ctype.startswith("image/"):
                raise ValueError("unexpected response")
            raw = resp.read(12_000_000)
        if len(raw) < 1024:
            raise ValueError("empty image")
        if dest:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            return im.convert("RGB")
    except Exception as exc:
        print(f"[art] download failed ({type(exc).__name__}); using gradient fallback")
        return fallback_art()


def logo_badge(img: Image.Image, cx: int, cy: int, target_w: int = 300) -> None:
    text = "PLAYSIGNAL"
    size = 44
    f = load_font("arialbd.ttf", size)
    while f.getlength(text) + 46 > target_w and size > 18:
        size -= 1
        f = load_font("arialbd.ttf", size)
    tw = f.getlength(text)
    bw, bh = int(tw + 46 + 40), int(size + 40)
    x0, y0 = int(cx - bw / 2), int(cy - bh / 2)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([x0, y0, x0 + bw, y0 + bh], radius=26, fill=WHITE)
    dot = max(8, size // 4)
    d.ellipse([x0 + 26, cy - dot // 2, x0 + 26 + dot, cy - dot // 2 + dot], fill=ORANGE)
    d.text((x0 + 26 + dot + 14, cy - 2), text, font=f, fill=BLACK, anchor="lm")


def blurred_bg(art: Image.Image, dim: float = 0.40, blur: int = 34) -> Image.Image:
    bg = cover(art, W, H).filter(ImageFilter.GaussianBlur(blur))
    return Image.blend(bg, Image.new("RGB", (W, H), (10, 9, 8)), 1 - dim)


def pill(d, box, radius, fill, outline=None, width=0):
    d.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


# ------------------------------------------------------------ card copy ------
def fact_map(card: dict) -> dict:
    out = {}
    for item in card.get("facts") or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            out[str(item[0]).strip().lower()] = str(item[1]).strip()
    return out


def deadline_display(card: dict) -> str:
    for label, value in fact_map(card).items():
        if label in ("claim by", "ends", "expires", "deadline", "unlocks", "starts"):
            parts = [p.strip() for p in value.split("·") if p.strip()]
            if len(parts) == 2:
                day = parts[0].strip()
                if day.lower() in ("today", "tomorrow", "tonight"):
                    return f"{day} · {parts[1].strip()}"
                # Keep full dates like "Sun, Dec 20" intact instead of truncating to "Sun".
                return f"{day}, {parts[1].strip()}"
    raw = str(card.get("deadline") or "").replace("Ends ", "").replace("Starts ", "").strip()
    return raw.replace(" · ", " · ") or "soon"


SPOKEN_MAP = {
    "thu": "Thursday", "thurs": "Thursday", "fri": "Friday", "sat": "Saturday", "sun": "Sunday",
    "mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "dec": "December", "jan": "January",
    "feb": "February", "mar": "March", "apr": "April", "jun": "June", "jul": "July",
    "aug": "August", "sep": "September", "oct": "October", "nov": "November",
}


def spoken_dt(value: str) -> str:
    v = re.sub(r"\s+", " ", str(value or "").replace("·", " at ")).strip()
    v = re.sub(r"\bET\b", "Eastern", v)
    v = re.sub(r"\bAM\b", "a.m.", v)
    v = re.sub(r"\bPM\b", "p.m.", v)

    def rep(m):
        w = m.group(0)
        return SPOKEN_MAP.get(w.lower(), w)

    return re.sub(r"\s+", " ", re.sub(r"\b[A-Za-z]{3}\b", rep, v)).strip()


def round_price_text(text: str) -> str:
    """Spoken prices are rounded UP to whole dollars so TTS never says .99 fragments."""
    import math

    def to_dollars(raw: str) -> str:
        try:
            v = float(raw)
        except Exception:
            return raw
        if v <= 0:
            return "free"
        return f"{math.ceil(v - 1e-9)} dollars"

    t = re.sub(r"\$\s?(\d+(?:\.\d{1,2})?)", lambda m: to_dollars(m.group(1)), str(text or ""))
    t = re.sub(r"\b(\d+\.\d{1,2})\s*(?:\u00b7\s*)?dollars\b", lambda m: to_dollars(m.group(1)), t)
    t = t.replace(" \u00b7 ", ", ")
    return t


def humanize_vo_text(text: str) -> str:
    """Make the voiceover script sound like a person talking, not a price tag."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    t = t.replace("\ufffd", " ")
    t = round_price_text(t)
    # Keep the spoken CTA short: "Link in bio." (normalize older website/comment wording).
    t = re.sub(
        r"\s*,?\s*then\s+(?:visit|check(?:\s+out)?|see|open|tap|click)\s+(?:(?:the|our)\s+)?playsignal\s+website\b[^.!?]*?bio\b\.?",
        ". Link in bio.",
        t,
        flags=re.I,
    )
    t = re.sub(
        r"\b(?:visit|check(?:\s+out)?|see|open|tap|click)\s+(?:(?:the|our)\s+)?playsignal\s+website\b[^.!?]*?bio\b\.?",
        "Link in bio.",
        t,
        flags=re.I,
    )
    t = re.sub(
        r"(?:(?:the|our)\s+)?playsignal\s+website(?:\s+is)?\s+(?:linked\s+|shown\s+|listed\s+)?in\s+(?:the\s+)?bio\b\.?",
        "Link in bio.",
        t,
        flags=re.I,
    )
    t = re.sub(
        r"\blink(?:'s|\u2019s|s)?\s+(?:is\s+|are\s+)?in\s+(?:the\s+)?(?:pinned\s+)?(?:comments?|bio)\b\.?",
        "Link in bio.",
        t,
        flags=re.I,
    )
    t = re.sub(
        r"\b(?:check|tap|open|click|visit)\s+the\s+link\b",
        "Link in bio.",
        t,
        flags=re.I,
    )
    t = re.sub(r"\boff off\b", "off", t, flags=re.I)
    t = re.sub(r"\b(\w+)\s+\1\b", r"\1", t, flags=re.I)
    t = re.sub(r",?\s*then\s+link in bio\b\.?", ". Link in bio.", t, flags=re.I)
    t = re.sub(r"\.{2,}", ".", t)
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    return t


def brand_name(card: dict) -> str:
    source = str(card.get("source") or "").strip()
    if source.lower().startswith("epic"):
        return "Epic Games Store"
    return source or "the store"


def clean_why(card: dict) -> str:
    why = str(card.get("why") or "").strip()
    why = re.sub(r"\s+(Ends|Unlocks|Starts|Claim by|Premieres)\s+[^.]+(?:\.(?!\d)[^.]*)?\.?\s*$", "", why, flags=re.I).strip()
    # Drop the leading "Game is 70% off on Steam: $17.99 instead of $59.99." sentence.
    # Splitting on ". " (period + whitespace) avoids stopping at decimal points in prices.
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'$(])", why, maxsplit=1)
    if len(parts) > 1 and re.search(r"(off on steam|on steam|is free|free right now|free until)", parts[0], re.I):
        why = parts[1]
    why = re.sub(r"\boff off\b", "off", why, flags=re.I)
    return re.sub(r"\s+", " ", why).strip()


def pick_variant(options: list[str], key: str = "") -> str:
    """Stable daily rotation so a category doesn't read the exact same script every day."""
    seed = dt.date.today().toordinal() + sum(ord(ch) for ch in key)
    return options[seed % len(options)]


# Owner voice: sharp-tongued, warm streak, one real punch per script. Don't sanitize the swearing.
CURSE_PUNCHES = {
    "steam": ("Cheap as hell.", "That's fucking insane.", "Are you fucking kidding me?", "Shit, that's a steal."),
    "free": ("Hell fucking yes.", "Fuck yeah, grab it.", "That's a fucking no-brainer."),
    "streaming": ("Hell yeah, add it to the watchlist.", "Shit, add it to the watchlist.", "Fuck it, add it to the watchlist."),
    "next_up": ("Ugh, the waiting is bullshit.", "Hell yeah, Epic's cooking.", "Fuck it, I'm in."),
    "roundup": ("What the fuck are you waiting for?", "Are you fucking kidding me?", "Shit, these are good.", "That's actually insane."),
    "other": ("That's actually insane.", "Fuck it, worth a look.", "Hell yeah."),
}


def _punch(key: str) -> str:
    return pick_variant(list(CURSE_PUNCHES.get(key, CURSE_PUNCHES["other"])), f"punch-{key}")


def short_why(text: str, title: str = "", *, max_chars: int = 160, drop: tuple[str, ...] = ()) -> str:
    """One bite-sized, speakable line from a card's 'why' — never a full store-description dump."""
    t = re.sub(r"\s+", " ", str(text or "").replace("\u00b7", ",")).strip()
    if not t:
        return ""
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", t) if s.strip()]
    # Never read out a sentence the source itself cut off with an ellipsis ("... heir to a family of…").
    sents = [s for s in sents if "\u2026" not in s and not s.endswith("...")]
    if drop:
        sents = [s for s in sents if not any(d.lower() in s.lower() for d in drop)]
    if title and sents:
        bases = []
        for b in (title.strip(), re.split(r"\s*[\u00b7\u2013\u2014]\s*", title.strip())[0].strip()):
            if b and b.lower() not in [x.lower() for x in bases]:
                bases.append(b)
        t = " ".join(sents).strip()
        for base in bases:
            # Tolerate curly vs straight apostrophes ("Baldur’s Gate 3" vs "Baldur's Gate 3").
            esc = re.sub(r"['\u2019]", "['\u2019]", re.escape(base))
            t = re.sub(rf"^{esc}\s+(?:is|was|has|features|centers|follows|takes|stars|brings|sees|sits)\b\s*", "", t, flags=re.I)
            t = re.sub(rf"^{esc}\s*[:\-\u2013\u2014]\s*", "", t, flags=re.I)
            t = re.sub(rf"^{esc}\s+", "", t, flags=re.I)
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", t) if s.strip()]
    out = ""
    for s in sents:
        cand = (out + " " + s).strip()
        if len(cand) <= max_chars:
            out = cand
        else:
            break
    if not out and sents:
        first_line = sents[0][:max_chars]
        cut = None
        for sep in (" \u2014 ", ", "):
            idx = first_line.rfind(sep)
            if idx >= max_chars * 0.55:
                cut = first_line[:idx]
                break
        if cut is None:
            cut = first_line.rsplit(" ", 1)[0] if " " in first_line else first_line
        out = cut.rstrip(",;: -\u2014") + "."
    out = out.strip()
    if not out:
        return ""
    out = out[0].upper() + out[1:]
    if out[-1] not in ".!?":
        out += "."
    return out


# ------------------------------------------------------------ script engine --
def _script_helpers() -> dict:
    """Pure helpers handed to script_engine so templates stay standalone/testable."""
    return {
        "fact_map": fact_map,
        "spoken_dt": spoken_dt,
        "brand_name": brand_name,
        "clean_why": clean_why,
        "short_why": short_why,
        "roundup_why": _roundup_why,
        "punch": _punch,
    }


def default_script(card: dict, hype: str = "", fmt: str = "deal_alert") -> str:
    """Facts-first single-deal script (see script_engine.py + SCRIPT_CATALOGUE.md)."""
    return se.build_single_script(card, fmt=fmt, hype=hype, helpers=_script_helpers(), log=print)


# ------------------------------------------------------------ roundup --------
ROUNDUP_COUNT = 3
ROUNDUP_MIN_FORCED = 2  # explicit cardIds may pick 2 deals; auto-pick still wants 3
ROUNDUP_MARKS = ("One", "Two", "Three")
ROUNDUP_NUM_WORDS = {1: "one", 2: "two", 3: "three"}


def _roundup_cards_override(ov: dict) -> list[str]:
    raw = ov.get("cardIds") or ov.get("roundup_cardIds") or []
    if isinstance(raw, str):
        raw = [x.strip() for x in raw.split(",") if x.strip()]
    return [str(x) for x in raw] if isinstance(raw, (list, tuple)) else []


def eligible_live_cards(data: dict, tracker: list, now: dt.datetime | None = None) -> list[dict]:
    """Concrete, non-expired data.json cards (free/steam/streaming) usable in a roundup."""
    now = now or dt.datetime.now(dt.timezone.utc)
    concrete = ("free", "steam", "streaming")
    out = []
    for s in data.get("signals") or []:
        if not isinstance(s, dict) or not s.get("title"):
            continue
        if str(s.get("category") or "").lower() not in concrete:
            continue
        exp = parse_iso(s.get("expires"))
        if exp and exp <= now:
            continue
        out.append(s)
    return out


def pick_roundup_cards(data: dict, tracker: list, ov: dict | None = None, count: int = ROUNDUP_COUNT) -> list[dict]:
    """Pick `count` live deals for a roundup: queue cardIds override, else varied top score, avoiding recent builds."""
    ov = ov or {}
    signals = [s for s in (data.get("signals") or []) if isinstance(s, dict) and s.get("title")]
    by_id = {str(s.get("id")): s for s in signals}
    forced_ids = _roundup_cards_override(ov)
    if forced_ids:
        return [by_id[cid] for cid in forced_ids if cid in by_id][:count]
    now = dt.datetime.now(dt.timezone.utc)
    recent = set()
    for entry in tracker or []:
        if not isinstance(entry, dict):
            continue
        t = parse_iso(entry.get("builtAt"))
        if t and (now - t).total_seconds() < 36 * 3600:
            for cid in [entry.get("id")] + list(entry.get("cardIds") or []):
                if cid:
                    recent.add(str(cid))
    live = eligible_live_cards(data, tracker, now)
    pool = [s for s in live if str(s.get("id")) not in recent] or live
    pool.sort(key=lambda s: (-float(s.get("score") or 0), str(s.get("expires") or "9999")))
    picks: list[dict] = []
    # Prefer category variety (one free, one steam, one streaming) before filling by score.
    for cat in ("free", "steam", "streaming"):
        cand = [s for s in pool if str(s.get("category") or "").lower() == cat and s not in picks]
        if cand and len(picks) < count:
            picks.append(cand[0])
    for s in pool:
        if len(picks) >= count:
            break
        if s not in picks:
            picks.append(s)
    picks.sort(key=lambda s: -float(s.get("score") or 0))
    return picks[:count]


_DANGLING_WORDS = {
    "a", "an", "and", "at", "by", "for", "from", "in", "into", "of", "on", "or",
    "the", "to", "with", "across", "as", "that", "where", "while", "but",
}


def _roundup_why(card: dict, title: str, max_words: int = 12, drop: tuple[str, ...] = ()) -> str:
    """One short spoken line from the card's why, never truncated mid-clause if a clause break exists."""
    text = short_why(spoken_dt(clean_why(card)), title, max_chars=140, drop=drop)
    if not text:
        return ""
    first = re.split(r"(?<=[.!?])\s+", text)[0].strip()
    if title:
        esc = re.sub(r"['\u2019]", "['\u2019]", re.escape(title.strip()))
        # short_why normally strips the title; catch leftovers ("Title is ...", "Title - ...").
        first = re.sub(rf"^{esc}\s+(?:is|was|are|has|features|centers|follows|takes|stars|brings|sees|sits)\b\s*", "", first, flags=re.I).strip()
        first = re.sub(rf"^{esc}\s*[:\-\u2013\u2014]\s*", "", first, flags=re.I).strip()
        first = re.sub(rf"^{esc}\s+", "", first, flags=re.I).strip()
    if first and first[0].islower():
        first = first[0].upper() + first[1:]
    if not first:
        return ""
    if len(first.split()) <= max_words:
        return first
    for sep in (" — ", " – ", ": ", ", "):
        idx = first.rfind(sep, 0, 120)
        if idx >= 24:
            first = first[:idx].rstrip(",;: —–") + "."
            break
    words = first.rstrip(".!?").split()
    if len(words) > max_words:
        words = words[:max_words]
        while words and words[-1].rstrip(",;:") in ("&", "-", "—", "–"):
            words.pop()
        # Drop a dangling trailing phrase ("... are outlaws on", "... future of Night") instead of cutting mid-clause.
        prep_idx = None
        for i in range(len(words) - 1, max(-1, len(words) - 5), -1):
            if words[i].lower() in _DANGLING_WORDS:
                prep_idx = i
                break
        trailing = _DANGLING_WORDS | {"set", "based", "featuring", "starring", "following", "centered", "centers", "follows", "features", "brings", "takes", "sees", "sits", "has"}
        while words and words[-1].lower().strip(",;:") in trailing:
            words.pop()
        if prep_idx is not None and len(words) - prep_idx <= 4 and prep_idx >= 4:
            words = words[:prep_idx]
        while words and words[-1].lower().strip(",;:") in trailing:
            words.pop()
        if len(words) < 4:
            return ""
        first = " ".join(words).rstrip(",;: —–&") + "."
    return first


def roundup_script(cards: list[dict], count: int | None = None) -> str:
    """Facts-first multi-deal script, capped at ~24s total."""
    return se.build_roundup_script(cards, count=count, helpers=_script_helpers(), log=print)


def build_roundup_spec(cards: list[dict], ov: dict, today: str, slot: str = "") -> dict:
    """Main spec for a roundup build (per-card specs come from apply_overrides(card, {}, 'deal_alert'))."""
    date_label = str(ov.get("date_label") or dt.datetime.now().strftime("%b %d, %Y")).upper()
    first = cards[0]
    slug = ov.get("out_name") or f"roundup-{today}" + (f"-{slot}" if slot else "")
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(slug)).strip("-")
    n = len(cards)
    num = ROUNDUP_NUM_WORDS.get(n, str(n)).upper()
    plural = "DEALS" if n != 1 else "DEAL"
    script = str(ov.get("script") or roundup_script(cards))
    return {
        "title": str(ov.get("title") or f"{n} Live Deals Right Now"),
        "pill": str(ov.get("pill") or "PLAYSIGNAL ROUNDUP"),
        "format": "deal_alert",
        "layout": "roundup",
        "badge_label": str(ov.get("badge_label") or f"{n} DEALS"),
        "subline": str(ov.get("subline") or f"{num} {plural}, ONE VIDEO"),
        "headline_left": "",
        "headline_main": str(ov.get("headline") or f"{n} DEALS"),
        "headline_right": "",
        "cta": str(ov.get("cta") or "LINK IN BIO"),
        "short_slug": "",
        "short_link": pl.display_base(),
        "date_label": date_label,
        "end_sub": " · ".join(str(c.get("title") or "") for c in cards)[:120],
        "hook": str(ov.get("hook") or f"{n} LIVE DEALS RIGHT NOW"),
        "script": script,
        "_slug": slug,
        "_first": first,
    }


def roundup_stamp(card: dict, spec: dict) -> tuple[str, str]:
    """Big stamp + detail line for roundup/split cards, all straight from card facts."""
    cat = str(card.get("category") or "").lower()
    if cat == "steam":
        pct_m = re.search(r"(\d+)\s*%", str(spec.get("badge_label") or card.get("badge") or "").replace("−", "-"))
        main = str(spec.get("headline_main") or "").strip().upper()
        stamp = main if ("%" in main and "OFF" in main) else (f"{pct_m.group(1)}% OFF" if pct_m else "ON SALE")
        detail_parts = []
        dl = deadline_display(card).strip().upper()
        if dl and dl.lower() not in ("soon", "n/a"):
            detail_parts.append("ENDS " + dl)
        detail_parts.append("ON STEAM")
        return stamp, "  ·  ".join(detail_parts)
    if cat == "free":
        if str(card.get("badge") or "").upper() == "NEXT UP":
            return "NEXT UP", str(spec.get("subline") or "MYSTERY DROP").upper()
        detail = f"{brand_name(card)}  ·  {spec.get('subline') or ''}".strip(" ·").upper()
        return "FREE", detail
    if cat == "streaming":
        return str(spec.get("badge_label") or "NEW").upper(), str(spec.get("subline") or spec.get("headline_right") or "").upper()
    return str(spec.get("headline_main") or spec.get("badge_label") or "NEW").upper(), str(spec.get("subline") or "").upper()


def fullbleed_texts(card: dict, spec: dict) -> tuple[str, str, str]:
    """(title, giant stamp, detail line) for the full-bleed layout."""
    cat = str(card.get("category") or "").lower()
    title = str(spec.get("title") or card.get("title") or "").strip().upper()
    brand = brand_name(card).upper()
    if cat == "steam":
        big = str(spec.get("headline_main") or "").strip().upper()
        if not big or "$" in big:
            pct_m = re.search(r"(\d+)\s*%", str(spec.get("badge_label") or card.get("badge") or "").replace("−", "-"))
            big = f"{pct_m.group(1)}% OFF" if pct_m else "ON SALE"
        detail = "ON " + str(card.get("source") or "STEAM").strip().upper()
        dl = deadline_display(card).strip().upper()
        if dl and dl.lower() not in ("soon", "n/a"):
            detail += "  ·  ENDS " + dl
        return title, big, detail
    if cat == "free":
        if str(card.get("badge") or "").upper() == "NEXT UP":
            big, lead = "MYSTERY", "NEXT EPIC DROP"
        else:
            big, lead = "FREE", f"FREE ON {brand}"
        sub = f"{lead}  ·  {str(spec.get('subline') or '').strip().upper()}".strip(" ·")
        return title, big, sub
    if cat == "streaming":
        big = str(spec.get("badge_label") or "NEW").strip().upper()
        sub = str(spec.get("subline") or spec.get("headline_right") or "").strip().upper()
        return title, big, sub
    big = str(spec.get("headline_main") or spec.get("badge_label") or "NEW").strip().upper()
    return title, big, str(spec.get("subline") or "").strip().upper()


def roundup_segment_times(words: list[dict], total: float, count: int = ROUNDUP_COUNT) -> tuple[list[float], float]:
    """Sync roundup scene cuts to the spoken 'One:' / 'Two:' / 'Three:' markers (WordBoundary times)."""
    end_dur = round(max(2.8, min(3.8, total * 0.14)), 2)
    end_start = round(max(1.0, total - end_dur), 2)
    marks = [m.lower() for m in ROUNDUP_MARKS[:count]]
    idxs: list[int] = []
    pos = 0
    for mark in marks:
        for i in range(pos, len(words)):
            w = re.sub(r"[^a-z]", "", str(words[i].get("w", "")).lower())
            if w == mark:
                idxs.append(i)
                pos = i + 1
                break
    if len(idxs) == count:
        starts = [0.0] + [round(max(0.6, LEAD + float(words[i]["s"]) - 0.06), 2) for i in idxs[1:]]
    else:
        # Fallback: evenly split the spoken part across the deals.
        speech_end = max(3.0, end_start - 2.8)
        starts = [0.0] + [round(speech_end * i / count, 2) for i in range(1, count)]
    # Keep every segment readable and strictly increasing.
    starts = sorted(starts)
    min_gap = 1.6
    for i in range(1, len(starts)):
        prev = starts[i - 1]
        starts[i] = max(starts[i], round(prev + min_gap, 2))
    for i in range(1, len(starts)):
        if starts[i] > end_start - 2.0:
            starts[i] = round(end_start - 2.0 * (len(starts) - i), 2)
    return starts, end_start


def build_roundup_caption(cards: list[dict], spec: dict, ov: dict) -> tuple[str, str]:
    """Owner-voice caption for a multi-deal roundup, generated only from real card facts."""
    if ov.get("caption"):
        return str(ov["caption"]).strip(), str(ov.get("hashtags") or "").strip()
    lines = [f"{spec.get('title') or '3 live deals right now'} — no filler:"]
    for card in cards:
        title = str(card.get("title") or "").strip()
        cat = str(card.get("category") or "").lower()
        fm = fact_map(card)
        if cat == "steam":
            pct = re.search(r"(\d+)\s*%", str(card.get("badge") or "").replace("−", "-"))
            deal = f"{pct.group(1)}% off" if pct else "on sale"
            lines.append(f"• {title} — {deal} on Steam. Ends {fm.get('ends') or deadline_display(card)}.")
        elif cat == "free":
            if str(card.get("badge") or "").upper() == "NEXT UP":
                unlocks = fm.get("unlocks") or fm.get("starts") or deadline_display(card)
                lines.append(f"• Epic's next mystery game — unlocks {unlocks}, free for {fm.get('window') or '24 hours only'}. Nobody knows what it is yet.")
            else:
                claim = fm.get("claim by") or deadline_display(card)
                lines.append(f"• {title} — free on {brand_name(card)} until {claim}. Claim it once and it's yours to keep.")
        elif cat == "streaming":
            when = fm.get("date") or str(card.get("badge") or "").strip()
            lines.append(f"• {title} — {when} on {card.get('source') or 'streaming'}. Add it to the watchlist.")
        else:
            w = short_why(clean_why(card), title, max_chars=90)
            lines.append(f"• {title} — {w}")
    lines.append("Link in bio.")
    body = "\n".join(lines)
    tags = str(ov.get("hashtags") or "#gaming #gamingdeals #playsignal #steamdeals #freegames #streaming").strip()
    return body, tags


def default_pill(card: dict) -> str:
    cat = str(card.get("category") or "").lower()
    if cat == "free":
        return "FREE MYSTERY DROP" if str(card.get("badge") or "").upper() == "NEXT UP" else "FREE GAME ALERT"
    if cat == "steam":
        return "STEAM DEAL"
    if cat == "streaming":
        return "STREAMING PICK"
    return "GAMING UPDATE"


def default_subline(card: dict) -> str:
    cat = str(card.get("category") or "").lower()
    fm = fact_map(card)
    if cat == "free":
        return "ENDS " + deadline_display(card).upper() if str(card.get("badge") or "").upper() != "NEXT UP" else "UNLOCKS " + deadline_display(card).upper()
    if cat == "steam":
        return "ENDS " + deadline_display(card).upper()
    if cat == "streaming":
        return f"{str(card.get('badge') or '').strip().upper()} · {str(card.get('source') or '').strip().upper()}".strip(" ·")
    return (str(card.get("eyebrow") or "")).upper()


def default_headline(card: dict) -> tuple[str, str, str]:
    """returns (left, main, right)"""
    cat = str(card.get("category") or "").lower()
    fm = fact_map(card)
    if cat == "steam":
        pct = re.search(r"(\d+)\s*%", str(card.get("badge") or "").replace("−", "-"))
        main = f"{pct.group(1)}% OFF" if pct else "ON SALE"
        return ("", main, "ON STEAM")
    if cat == "free":
        if str(card.get("badge") or "").upper() == "NEXT UP":
            return ("", "MYSTERY", str(card.get("source") or "EPIC").upper())
        return ("", "FREE", str(card.get("source") or "EPIC").upper())
    if cat == "streaming":
        return ("", str(card.get("badge") or "NEW").upper(), "ON " + str(card.get("source") or "").upper())
    return ("", str(card.get("badge") or "NEW").upper(), str(card.get("source") or "").upper())


def default_badge(card: dict) -> str:
    cat = str(card.get("category") or "").lower()
    if cat == "steam":
        return str(card.get("badge") or "DEAL").replace("−", "-")
    if cat == "free":
        return "FREE" if str(card.get("badge") or "").upper() != "NEXT UP" else "11 AM"
    if cat == "streaming":
        return str(card.get("badge") or "NEW").upper()
    return str(card.get("badge") or "NEW").upper()


# ------------------------------------------------------------------ TTS ------
async def _tts(text: str, mp3: Path, words_json: Path, voice: str, rate: str, pitch: str) -> None:
    c = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, boundary="WordBoundary")
    words = []
    with open(mp3, "wb") as f:
        async for ch in c.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                words.append({"w": ch["text"], "s": round(ch["offset"] / 1e7, 2), "e": round((ch["offset"] + ch["duration"]) / 1e7, 2)})
    if not words:
        raise RuntimeError("no word timings returned")
    words_json.write_text(json.dumps(words), encoding="utf-8")


def split_hook(text: str) -> tuple[str, str]:
    """Split the opening sentence (the yelled hook) from the rest of the script."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    m = re.match(r"^(.+?[.!?])(?:\s+|$)(.*)$", t, flags=re.S)
    if m and len(m.group(1).split()) >= 3 and len(m.group(2).split()) >= 5:
        return m.group(1).strip(), m.group(2).strip()
    return "", t


def emphasize_hook(text: str) -> str:
    """Punctuation-only emphasis for the first sentence; the whole script stays one voice take."""
    hook, body = split_hook(text)
    if hook and body:
        hook = hook[:-1] + "!" if hook.endswith(".") else hook
        return f"{hook} {body}"
    return text


def cta_span(words: list[dict]) -> tuple[float, float] | None:
    """Return the (start, end) of the closing whispered words, with a little padding.
    Covers 'Link in bio' and, when it sits right before it, the 'Ends <deadline>.' sentence."""
    if len(words) < 3:
        return None
    tail = " ".join(re.sub(r"[^a-z ]", "", str(w.get("w", "")).lower()) for w in words[-3:])
    if re.sub(r"\s+", " ", tail).strip() != "link in bio":
        return None
    start_idx = len(words) - 3
    for i in range(start_idx - 1, max(-1, start_idx - 10), -1):
        w = re.sub(r"[^a-z]", "", str(words[i].get("w", "")).lower())
        if w in ("ends", "end"):
            start_idx = i
            break
    return max(0.0, float(words[start_idx]["s"]) - 0.06), float(words[-1]["e"]) + 0.18


def whisper_cta_audio(raw_mp3: Path, out_mp3: Path, start: float, end: float) -> bool:
    """Make the tail CTA sound like a quick whisper (breathy high-pass, soft level) while keeping timing."""
    parts = []
    if start > 0.02:
        parts.append(("[0:a]atrim=0:{:.3f},asetpts=PTS-STARTPTS[h]".format(start), "h"))
    parts.append((
        "[0:a]atrim={:.3f}:{:.3f},asetpts=PTS-STARTPTS,"
        "highpass=f=520,lowpass=f=7000,equalizer=f=2200:t=q:w=1.2:g=4,volume=0.72[w]".format(start, end),
        "w",
    ))
    parts.append(("[0:a]atrim=start={:.3f},asetpts=PTS-STARTPTS[t]".format(end), "t"))
    labels = "".join(f"[{lbl}]" for _, lbl in parts)
    graph = ";".join(f for f, _ in parts) + f";{labels}concat=n={len(parts)}:v=0:a=1[out]"
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(raw_mp3), "-filter_complex", graph,
         "-map", "[out]", "-c:a", "libmp3lame", "-q:a", "2", str(out_mp3)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
    )
    return r.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size >= 2000


def audio_word_onset(raw_mp3: Path, approx: float, lookback: float = 0.05, window: float = 0.4, threshold: float = 500.0) -> float:
    """Find the real audio onset near a WordBoundary time (TTS word boundary can lead the sound by ~0.15s)."""
    try:
        import array
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(raw_mp3), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
            capture_output=True, timeout=30,
        )
        if r.returncode != 0 or not r.stdout:
            return approx
        pcm = array.array("h")
        pcm.frombytes(r.stdout[: len(r.stdout) // 2 * 2])
        sr = 16000
        start = max(0.0, approx - lookback)
        i0 = int(start * sr)
        i1 = min(len(pcm), int((approx + window) * sr))
        win = 160  # 10ms
        for i in range(i0, max(i0, i1 - win), win):
            seg = pcm[i:i + win]
            rms = (sum(x * x for x in seg) / len(seg)) ** 0.5
            if rms > threshold:
                return round(start + (i - i0) / sr, 3)
    except Exception:
        pass
    return approx


def interrupt_whisper_audio(raw_mp3: Path, out_mp3: Path, cut_time: float, tail_start: float) -> bool:
    """Hard-cut the VO mid-word at cut_time, then immediately splice in the whispered tail from tail_start."""
    graph = (
        f"[0:a]atrim=0:{cut_time:.3f},asetpts=PTS-STARTPTS[head];"
        f"[0:a]atrim=start={tail_start:.3f},asetpts=PTS-STARTPTS,"
        f"highpass=f=520,lowpass=f=7000,equalizer=f=2200:t=q:w=1.2:g=4,volume=0.72[tail];"
        f"[head][tail]concat=n=2:v=0:a=1[out]"
    )
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(raw_mp3), "-filter_complex", graph,
         "-map", "[out]", "-c:a", "libmp3lame", "-q:a", "2", str(out_mp3)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
    )
    return r.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size >= 2000


def make_voice(text: str, mp3: Path, words_json: Path, voice: str, rate: str, pitch: str) -> list[dict]:
    # One synthesis request for the whole script keeps one consistent wacky voice and exact word timings.
    for stale in ("vo_hook.mp3", "vo_hook.json", "vo_body.mp3", "vo_body.json", "vo_raw.mp3"):
        try:
            mp3.with_name(stale).unlink()
        except OSError:
            pass
    tts_text = emphasize_hook(text)
    raw = mp3.with_name("vo_raw.mp3")

    async def run():
        await asyncio.wait_for(_tts(tts_text, raw, words_json, voice, rate, pitch), timeout=90)

    asyncio.run(run())
    if not raw.exists() or raw.stat().st_size < 2000:
        raise RuntimeError("empty voiceover audio")
    words = json.loads(words_json.read_text(encoding="utf-8"))
    interrupted = False
    # Comedic interrupt: when the script has the "not a fucking idiot" aside, cut the VO mid-word
    # on "idiot" and jump straight into the whispered deadline/CTA tail.
    if "not a fucking idiot" in str(text).lower():
        idx_id = None
        for i, w in enumerate(words):
            if re.sub(r"[^a-z]", "", str(w.get("w", "")).lower()) == "idiot":
                idx_id = i
                break
        tail_idx = None
        if idx_id is not None:
            for want in ("ends", "link"):
                for j in range(idx_id + 1, len(words)):
                    if re.sub(r"[^a-z]", "", str(words[j].get("w", "")).lower()) == want:
                        tail_idx = j
                        break
                if tail_idx is not None:
                    break
        if idx_id is not None and tail_idx is not None:
            try:
                raw_dur = probe_duration(raw)
            except Exception:
                raw_dur = 0.0
            w_s = float(words[idx_id]["s"])
            w_e = max(w_s + 0.08, float(words[idx_id]["e"]))
            cut_time = round(w_s + 0.55 * (w_e - w_s), 3)
            # Trim any dead air before the whispered tail so "Ends ..." starts on the exact cut,
            # not ~0.2s later due to the TTS word boundary leading the real sound.
            tail_word_s = float(words[tail_idx]["s"])
            onset = audio_word_onset(raw, tail_word_s)
            tail_start = round(max(cut_time + 0.02, max(tail_word_s, onset) - 0.01), 3)
            if tail_start < raw_dur - 0.2 and interrupt_whisper_audio(raw, mp3, cut_time, tail_start):
                print(f"[voice] cut mid-'idiot' at {cut_time:.2f}s -> whispered tail from {tail_start:.2f}s")
                new_words = [dict(w) for w in words[:idx_id + 1]]
                new_words[-1]["e"] = round(cut_time, 2)
                new_words[-1]["w"] = str(words[idx_id].get("w") or "idiot").rstrip(".!?")
                new_words[-1]["hard_cut"] = True
                delta = cut_time - tail_start
                for w in words[tail_idx:]:
                    nw = dict(w)
                    nw["s"] = round(max(cut_time, float(w["s"]) + delta), 2)
                    nw["e"] = round(max(nw["s"] + 0.05, float(w["e"]) + delta), 2)
                    new_words.append(nw)
                words = new_words
                interrupted = True
    span = cta_span(words)
    if interrupted:
        pass
    elif span and whisper_cta_audio(raw, mp3, span[0], span[1]):
        print(f"[voice] whispered CTA {span[0]:.2f}-{span[1]:.2f}s")
    else:
        try:
            raw.replace(mp3)
        except OSError:
            shutil.copy2(raw, mp3)
    try:
        raw.unlink()
    except OSError:
        pass
    if not mp3.exists() or mp3.stat().st_size < 2000:
        raise RuntimeError("empty voiceover audio")
    return words


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    return float(out.decode().strip())


def default_trailer_start(trailer_dur: float, clip_len: float) -> float:
    """Sensible start when a manual --trailer has no clip_starts: skip the rating/logo slate at the head."""
    if trailer_dur <= 0:
        return 0.0
    latest = max(0.0, trailer_dur - clip_len - 0.25)
    if latest <= 0:
        return 0.0
    target = max(3.0, min(12.0, trailer_dur * 0.08))
    return round(min(target, latest), 2)


# -------------------------------------------------------------- graphics -----
def make_storecard(card: dict, art: Image.Image, spec: dict, out_path: Path) -> None:
    img = blurred_bg(art, dim=0.42)
    d = ImageDraw.Draw(img)
    cx, safe_w = 490, 720
    pill(d, (150, 292, 830, 388), 26, ORANGE)
    pill_text = spec["pill"].upper()
    fs = fit_size("ariblk.ttf", pill_text, 620, 62)
    center(d, (cx, 340), pill_text, load_font("ariblk.ttf", fs), BLACK)
    rounded_paste(img, art, 130, 416, 720, 405, 26)
    d = ImageDraw.Draw(img)
    badge = spec["badge_label"].upper()
    bs = fit_size("ariblk.ttf", badge, 190, 48)
    bw = max(170, int(load_font("ariblk.ttf", bs).getlength(badge) + 46))
    pill(d, (850 - bw, 434, 850, 520), 20, ORANGE)
    center(d, (850 - bw // 2, 477), badge, load_font("ariblk.ttf", bs), BLACK)
    # headline row
    left, main, right = spec["headline_left"], spec["headline_main"], spec["headline_right"]
    f_left = load_font("arialbd.ttf", 38)
    f_main = load_font("ariblk.ttf", 104)
    f_right = load_font("ariblk.ttf", 40)
    gap = 24
    while True:
        wl = d.textlength(left, font=f_left) if left else 0
        wm = d.textlength(main, font=f_main)
        wr = d.textlength(right, font=f_right) if right else 0
        total = wl + (gap if wl else 0) + wm + (gap if wr else 0) + wr
        if total <= safe_w or f_main.size <= 44:
            break
        f_left = load_font("arialbd.ttf", max(22, f_left.size - 2))
        f_main = load_font("ariblk.ttf", max(44, f_main.size - 4))
        f_right = load_font("ariblk.ttf", max(24, f_right.size - 2))
    cy = 892
    x = cx - total / 2
    if left:
        d.text((x, cy + 2), left, font=f_left, fill=(178, 178, 184), anchor="lm")
        d.line([(x - 3, cy + 3), (x + wl + 3, cy + 3)], fill=(255, 95, 95), width=5)
        x += wl + gap
    d.text((x, cy - 4), main, font=f_main, fill=ORANGE, anchor="lm")
    x += wm + (gap if right else 0)
    if right:
        d.text((x, cy + 6), right, font=f_right, fill=WHITE, anchor="lm")
    # title
    title = spec["title"].upper()
    ft = fit_size("ariblk.ttf", title, safe_w, 46)
    center(d, (cx, 1000), title, load_font("ariblk.ttf", ft), WHITE)
    # deadline pill
    subline = spec["subline"].upper()
    fd = fit_size("arialbd.ttf", subline, 620, 36)
    pill(d, (150, 1044, 830, 1122), 39, None, outline=ORANGE, width=4)
    center(d, (cx, 1083), subline, load_font("arialbd.ttf", fd), ORANGE)
    logo_badge(img, cx, 1245, 300)
    d = ImageDraw.Draw(img)
    center(d, (cx, 1364), spec["date_label"], load_font("arialbd.ttf", 28), (225, 225, 228))
    img.save(out_path)


def make_hookcard(card: dict, art: Image.Image, spec: dict, out_path: Path) -> None:
    """Full-bleed attention-grabbing opening frame (no static store card)."""
    base = ImageOps.fit(art.convert("RGB"), (W, H), Image.LANCZOS, centering=(0.5, 0.42))
    base = Image.blend(base, Image.new("RGB", (W, H), (5, 7, 12)), 0.30)
    grad = Image.new("L", (1, H))
    vals = []
    for y in range(H):
        if y < 520:
            a = int(205 * (1 - y / 520))
        elif y > 1180:
            a = int(215 * ((y - 1180) / (H - 1180)))
        else:
            a = 0
        vals.append(max(0, min(255, a)))
    grad.putdata(vals)
    grad = grad.resize((W, H))
    layer = Image.new("RGBA", (W, H), (4, 6, 10, 255))
    layer.putalpha(grad)
    img = Image.alpha_composite(base.convert("RGBA"), layer)

    # Top rotated alert pill.
    ptext = spec["pill"].upper()
    pf = load_font("ariblk.ttf", fit_size("ariblk.ttf", ptext, 800, 66))
    pill_layer = Image.new("RGBA", (960, 150), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pill_layer)
    pd.rounded_rectangle([30, 25, 930, 125], radius=28, fill=ORANGE + (255,))
    pd.text((480, 75), ptext, font=pf, fill=BLACK, anchor="mm")
    pill_rot = pill_layer.rotate(-3.5, expand=True, resample=Image.BICUBIC)
    img.alpha_composite(pill_rot, (int(540 - pill_rot.width / 2), int(185 - pill_rot.height / 2)))

    # Rotated badge top-right (e.g. FREE / -70%).
    badge = str(spec.get("badge_label") or "").upper()
    if badge:
        bf = load_font("ariblk.ttf", fit_size("ariblk.ttf", badge, 290, 58))
        bl = Image.new("RGBA", (360, 130), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bl)
        bd.rounded_rectangle([10, 15, 350, 115], radius=30, fill=(255, 228, 0, 255), outline=BLACK + (255,), width=5)
        bd.text((180, 65), badge, font=bf, fill=BLACK, anchor="mm")
        br = bl.rotate(5, expand=True, resample=Image.BICUBIC)
        img.alpha_composite(br, (int(845 - br.width / 2), int(280 - br.height / 2)))

    d = ImageDraw.Draw(img)
    # Lead with the game itself, not a price. Keep the opening editorial and audience-first.
    title = str(spec["title"]).upper()
    tf, lines = fit_wrapped("ariblk.ttf", title, 940, 2, 168, 56)
    line_h = tf.size + 16
    y0 = 600 - (len(lines) - 1) * line_h // 2
    for li, line in enumerate(lines):
        yy = y0 + li * line_h
        d.text((552, yy + 11), line, font=tf, fill=BLACK, anchor="mm", stroke_width=16, stroke_fill=BLACK)
        d.text((540, yy), line, font=tf, fill=WHITE, anchor="mm", stroke_width=11, stroke_fill=BLACK)

    right = str(spec["headline_right"] or spec["badge_label"]).upper()
    if right:
        fr = load_font("ariblk.ttf", fit_size("ariblk.ttf", right, 880, 128))
        d.text((550, 1032), right, font=fr, fill=BLACK, anchor="mm", stroke_width=14, stroke_fill=BLACK)
        d.text((540, 1020), right, font=fr, fill=ORANGE, anchor="mm", stroke_width=9, stroke_fill=BLACK)

    subline = spec["subline"].upper()
    sf = load_font("arialbd.ttf", fit_size("arialbd.ttf", subline, 700, 42))
    pill(d, (170, 1290, 910, 1380), 45, (8, 8, 12, 200), outline=ORANGE, width=5)
    center(d, (540, 1335), subline, sf, ORANGE)
    logo_badge(img, 540, 1758, 280)
    img.convert("RGB").save(out_path)


def ensure_hook_sfx(out_dir: Path | None = None) -> dict:
    """Create tiny synthesized hook SFX (whoosh, impact, ding) if missing. Returns name->path."""
    import math
    import random
    import struct
    import wave

    out_dir = out_dir or SFX_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "whoosh": out_dir / "hook_whoosh.wav",
        "impact": out_dir / "hook_impact.wav",
        "ding": out_dir / "hook_ding.wav",
    }
    sr = 48000

    def write(name: str, samples: list[float]) -> None:
        path = paths[name]
        if path.exists() and path.stat().st_size > 1000:
            return
        peak = max(1e-6, max(abs(s) for s in samples))
        scale = 0.85 / peak
        frames = b"".join(struct.pack("<h", int(max(-1.0, min(1.0, s * scale)) * 32767)) for s in samples)
        tmp = path.with_suffix(".tmp")
        with wave.open(str(tmp), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(frames)
        tmp.replace(path)

    if not paths["whoosh"].exists() or paths["whoosh"].stat().st_size <= 1000:
        rng = random.Random(11)
        n = int(0.42 * sr)
        out, lp = [], 0.0
        for i in range(n):
            t = i / sr
            x = t / 0.42
            env = (x ** 1.6) * math.exp(-5.5 * x)
            noise = rng.uniform(-1.0, 1.0)
            cutoff = 0.08 + 0.55 * x  # sweeping filter opens up through the whoosh
            lp += cutoff * (noise - lp)
            out.append(lp * env)
        write("whoosh", out)

    if not paths["impact"].exists() or paths["impact"].stat().st_size <= 1000:
        rng = random.Random(23)
        n = int(0.62 * sr)
        out = []
        phase = 0.0
        for i in range(n):
            t = i / sr
            x = t / 0.62
            freq = 135.0 * math.exp(-2.1 * t) + 42.0
            phase += 2 * math.pi * freq / sr
            sub = math.sin(phase) * math.exp(-6.2 * x)
            punch = math.sin(2 * math.pi * 210 * t) * math.exp(-15 * x) * 0.35
            crack = rng.uniform(-1, 1) * math.exp(-55 * t) * 0.55
            out.append(sub + punch + crack)
        write("impact", out)

    if not paths["ding"].exists() or paths["ding"].stat().st_size <= 1000:
        n = int(0.62 * sr)
        out = [0.0] * n
        for start, freqs, amp in ((0.0, (1568.0, 2349.0, 3136.0), 0.55), (0.11, (1976.0, 2960.0, 3951.0), 0.65)):
            i0 = int(start * sr)
            for k in range(n - i0):
                t = k / sr
                env = min(1.0, t / 0.008) * math.exp(-7.5 * t)
                s = sum(math.sin(2 * math.pi * f * t) for f in freqs) / len(freqs)
                out[i0 + k] += s * env * amp
        write("ding", out)
    return paths


def make_endcard(card: dict, art: Image.Image, spec: dict, out_path: Path) -> None:
    img = blurred_bg(art, dim=0.38)
    rounded_paste(img, art, 170, 300, 640, 360, 26, dim=0.82)
    d = ImageDraw.Draw(img)
    cx, safe_w = 490, 720
    f1 = fit_size("arialbd.ttf", spec["subline"].upper(), 700, 36)
    center(d, (cx, 704), spec["subline"].upper(), load_font("arialbd.ttf", f1), ORANGE)
    title = spec["title"].upper()
    f2 = fit_size("ariblk.ttf", title, safe_w, 78)
    center(d, (cx, 776), title, load_font("ariblk.ttf", f2), WHITE, 2, BLACK)
    f3 = fit_size("arialbd.ttf", spec["end_sub"], 690, 36)
    center(d, (cx, 850), spec["end_sub"], load_font("arialbd.ttf", f3), GRAY)
    cta = spec["cta"].upper()
    f4 = fit_size("ariblk.ttf", cta, 610, 64)
    pill(d, (150, 900, 830, 1008), 54, ORANGE)
    center(d, (cx, 954), cta, load_font("ariblk.ttf", f4), BLACK)
    # short readable link on the end card (tracking lives on the page/redirect, not in the overlay)
    short_link = spec.get("short_link") or ""
    if short_link:
        f_link = fit_size("consolab.ttf", short_link, 620, 42)
        pill(d, (150, 1030, 830, 1106), 38, None, outline=ORANGE, width=4)
        center(d, (cx, 1068), short_link, load_font("consolab.ttf", f_link), ORANGE2)
    f5 = fit_size("arialbd.ttf", "More free games & deals daily", 700, 32)
    center(d, (cx, 1142), "More free games & deals daily", load_font("arialbd.ttf", f5), (235, 235, 235))
    logo_badge(img, cx, 1226, 300)
    d = ImageDraw.Draw(img)
    center(d, (cx, 1332), spec["date_label"], load_font("arialbd.ttf", 28), (200, 200, 206))
    img.save(out_path)


def make_midart(card: dict, art: Image.Image, spec: dict, out_path: Path) -> None:
    img = blurred_bg(art, dim=0.30, blur=40)
    rounded_paste(img, art, 60, 300, 960, 540, 30, dim=0.95)
    d = ImageDraw.Draw(img)
    # header row
    d.ellipse([64, 96, 88, 120], fill=ORANGE)
    d.text((104, 108), "PLAYSIGNAL", font=load_font("ariblk.ttf", 46), fill=WHITE, anchor="lm")
    bt = spec["pill"].upper()
    bf = load_font("arialbd.ttf", 30)
    bw = int(bf.getlength(bt) + 44)
    pill(d, (1016 - bw, 82, 1016, 138), 28, ORANGE)
    center(d, (1016 - bw // 2, 110), bt, bf, BLACK)
    # gradient bottom for captions
    grad = Image.new("L", (1, 700))
    grad.putdata([int(235 * i / 699) for i in range(700)])
    grad = grad.resize((W, 700))
    layer = Image.new("RGBA", (W, 700), (7, 10, 14, 255))
    layer.putalpha(grad)
    img_rgba = img.convert("RGBA")
    img_rgba.alpha_composite(layer, (0, 1220))
    img = img_rgba.convert("RGB")
    d = ImageDraw.Draw(img)
    # price/urgency chip under the art card
    main = spec["headline_main"].upper()
    right = spec["headline_right"].upper()
    label = f"{main}  ·  {right}" if right else main
    f = load_font("ariblk.ttf", fit_size("ariblk.ttf", label, 860, 74))
    center(d, (540, 980), label, f, ORANGE, 6, BLACK)
    sub = f"{spec['title']}  ·  {spec['subline']}".upper()
    fs = fit_size("arialbd.ttf", sub, 860, 38)
    center(d, (540, 1070), sub, load_font("arialbd.ttf", fs), WHITE, 4, BLACK)
    logo_badge(img, 540, 1740, 300)
    d = ImageDraw.Draw(img)
    center(d, (540, 1840), spec["date_label"], load_font("arialbd.ttf", 30), (230, 230, 232))
    img.save(out_path)


# ---------------------------------------------------------- alt layouts ------
def make_fullbleed_bg(art: Image.Image, out_path: Path) -> None:
    """Full-bleed 9:16 cover image used for zooming motion when no gameplay clip is available."""
    base = ImageOps.fit(art.convert("RGB"), (W, H), Image.LANCZOS, centering=(0.5, 0.42))
    Image.blend(base, Image.new("RGB", (W, H), (5, 7, 12)), 0.22).save(out_path)


def make_scrim(out_path: Path) -> None:
    """Transparent 1080x1920 scrim (dark top + bottom gradients) for full-bleed text legibility."""
    grad = Image.new("L", (1, H))
    vals = []
    for y in range(H):
        if y < 560:
            a = int(200 * (1 - y / 560))
        elif y > 1120:
            a = int(230 * ((y - 1120) / (H - 1120)))
        else:
            a = 0
        vals.append(max(0, min(255, a)))
    grad.putdata(vals)
    grad = grad.resize((W, H))
    layer = Image.new("RGBA", (W, H), (4, 6, 10, 255))
    layer.putalpha(grad)
    layer.save(out_path)


def _textfile(work: Path, name: str, text: str) -> str:
    (work / name).write_text(str(text), encoding="utf-8")
    return name


def fullbleed_drawtexts(card: dict, spec: dict, work: Path, hold: float = 4.0) -> list[str]:
    """FFmpeg drawtext chain for the full-bleed layout: kinetic hook overlay that clears after `hold` seconds."""
    title, big, sub = fullbleed_texts(card, spec)
    alpha_expr = f"if(lt(t,{hold}),1,max(0,1-(t-{hold})/0.4))"
    filters = []
    brand_tf = _textfile(work, "fb_brand.txt", "PLAYSIGNAL")
    filters.append(
        f"drawtext=fontfile=arialbd.ttf:textfile={brand_tf}:expansion=none:fontsize=38:fontcolor=0xFF6D00:"
        f"borderw=4:bordercolor=black:x=56:y=86:alpha='{alpha_expr}'"
    )
    tfnt, lines = fit_wrapped("impact.ttf", title, 960, 2, 160, 60)
    line_h = tfnt.size + 8
    y0 = 250 if len(lines) > 1 else 320
    for i, line in enumerate(lines):
        tf = _textfile(work, f"fb_title_{i}.txt", line)
        filters.append(
            f"drawtext=fontfile=impact.ttf:textfile={tf}:expansion=none:fontsize={tfnt.size}:fontcolor=white:"
            f"borderw=10:bordercolor=black:shadowx=5:shadowy=5:shadowcolor=black@0.5:"
            f"x=540-text_w/2:y='{y0 + i * line_h}+26*max(0,1-t/0.4)+4*sin(2*PI*t/3.2)':alpha='{alpha_expr}'"
        )
    stamp_size = fit_size("impact.ttf", big, 960, 250, 90)
    stamp_tf = _textfile(work, "fb_stamp.txt", big)
    filters.append(
        f"drawtext=fontfile=impact.ttf:textfile={stamp_tf}:expansion=none:fontsize={stamp_size}:fontcolor=0xFF6D00:"
        f"borderw=12:bordercolor=black:shadowx=6:shadowy=8:shadowcolor=black@0.55:"
        f"x=540-text_w/2:y='1090-text_h/2+44*max(0,1-t/0.55)+7*sin(2*PI*t/2.8)':alpha='{alpha_expr}'"
    )
    sub_size = fit_size("arialbd.ttf", sub, 960, 54, 24)
    sub_tf = _textfile(work, "fb_sub.txt", sub)
    filters.append(
        f"drawtext=fontfile=arialbd.ttf:textfile={sub_tf}:expansion=none:fontsize={sub_size}:fontcolor=white:"
        f"borderw=6:bordercolor=black:x=540-text_w/2:y='1280-text_h/2+30*max(0,1-t/0.7)+3*sin(2*PI*t/3.5)':alpha='{alpha_expr}'"
    )
    return filters


def make_split_panel(card: dict, art: Image.Image, spec: dict, out_path: Path) -> None:
    """Transparent 1080x1920 overlay: solid dark data panel on the bottom half (split layout)."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    top = 930
    panel = Image.new("RGB", (W, H - top))
    pd = ImageDraw.Draw(panel)
    for y in range(H - top):
        t = y / max(1, H - top - 1)
        col = tuple(int(a + (b - a) * t) for a, b in zip((19, 21, 29), (7, 8, 12)))
        pd.line([(0, y), (W, y)], fill=col)
    img.paste(panel, (0, top))
    d = ImageDraw.Draw(img)
    d.rectangle([0, top, W, top + 8], fill=ORANGE + (255,))
    cx = 540
    pill_text = str(spec.get("pill") or "").upper()
    pf = load_font("ariblk.ttf", fit_size("ariblk.ttf", pill_text, 560, 40))
    pw = int(pf.getlength(pill_text) + 56)
    pill(d, (60, top + 40, 60 + pw, top + 100), 24, ORANGE)
    center(d, (60 + pw // 2, top + 70), pill_text, pf, BLACK)
    d.text((1020, top + 70), str(spec.get("date_label") or ""), font=load_font("arialbd.ttf", 28), fill=(215, 215, 220), anchor="rm")
    title = str(spec.get("title") or "").upper()
    tf, lines = fit_wrapped("ariblk.ttf", title, 960, 2, 88, 44)
    line_h = tf.size + 8
    y0 = top + 200 - (len(lines) - 1) * line_h // 2
    for i, line in enumerate(lines):
        center(d, (cx, y0 + i * line_h), line, tf, WHITE, 3, BLACK)
    _title, big, sub = fullbleed_texts(card, spec)
    bf = load_font("ariblk.ttf", fit_size("ariblk.ttf", big, 920, 146, 60))
    center(d, (cx, top + 380), big, bf, ORANGE, 4, BLACK)
    sf = load_font("arialbd.ttf", fit_size("arialbd.ttf", sub, 940, 36, 22))
    center(d, (cx, top + 470), sub, sf, WHITE)
    logo_badge(img, cx, top + 548, 240)
    img.save(out_path)


def make_countdown_layers(card: dict, spec: dict, work_dir: Path) -> None:
    """Transparent overlay layers for countdown so ffmpeg can animate band/title/stamp independently."""
    # 1) scrim gradients + logo
    scrim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    grad = Image.new("L", (1, H))
    vals = []
    for y in range(H):
        if y < 620:
            a = int(225 * (1 - y / 620))
        elif y > 1080:
            a = int(238 * ((y - 1080) / (H - 1080)))
        else:
            a = 0
        vals.append(max(0, min(255, a)))
    grad.putdata(vals)
    grad = grad.resize((W, H))
    layer = Image.new("RGBA", (W, H), (4, 6, 10, 255))
    layer.putalpha(grad)
    scrim = Image.alpha_composite(scrim, layer)
    logo_badge(scrim, 540, 1790, 260)
    scrim.save(work_dir / "countdown_scrim.png")

    # 2) band layer: brand + format pill + giant ENDS/CLAIM BY deadline band
    band = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(band)
    d.ellipse([56, 86, 78, 108], fill=ORANGE + (255,))
    d.text((92, 97), "PLAYSIGNAL", font=load_font("ariblk.ttf", 40), fill=WHITE, anchor="lm")
    pill_text = str(spec.get("pill") or "").upper()
    if pill_text:
        pf = load_font("ariblk.ttf", fit_size("ariblk.ttf", pill_text, 420, 36))
        pw = int(pf.getlength(pill_text) + 50)
        pill(d, (1024 - pw, 66, 1024, 126), 25, ORANGE + (255,))
        center(d, (1024 - pw // 2, 96), pill_text, pf, BLACK)
    pill(d, (44, 176, 1036, 476), 38, ORANGE + (255,))
    cat = str(card.get("category") or "").lower()
    label = "CLAIM BY" if cat == "free" else "ENDS"
    dl_raw = deadline_display(card).strip()
    dl_txt = dl_raw.upper() if dl_raw and dl_raw.lower() not in ("soon", "n/a") else "SOON"
    center(d, (540, 240), label, load_font("ariblk.ttf", fit_size("ariblk.ttf", label, 900, 64)), BLACK)
    df = load_font("ariblk.ttf", fit_size("ariblk.ttf", dl_txt, 944, 120, 46))
    center(d, (540, 372), dl_txt, df, BLACK)
    band.save(work_dir / "countdown_band.png")

    # 3) title layer
    title_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dt = ImageDraw.Draw(title_img)
    title = str(spec.get("title") or card.get("title") or "").strip().upper()
    tf, lines = fit_wrapped("ariblk.ttf", title, 940, 2, 96, 44)
    line_h = tf.size + 10
    y0 = 596
    for i, line in enumerate(lines):
        dt.text((548, y0 + i * line_h + 8), line, font=tf, fill=BLACK, anchor="mm", stroke_width=12, stroke_fill=BLACK)
        center(dt, (540, y0 + i * line_h), line, tf, WHITE, 8, BLACK)
    title_img.save(work_dir / "countdown_title.png")

    # 4) discount/free stamp + detail layer (no dollar prices)
    stamp_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ds = ImageDraw.Draw(stamp_img)
    _title, big, sub = fullbleed_texts(card, spec)
    bf = load_font("impact.ttf", fit_size("impact.ttf", big, 900, 230, 90))
    center(ds, (548, 1074), big, bf, BLACK, 12, BLACK)
    center(ds, (540, 1064), big, bf, ORANGE, 9, BLACK)
    sfont = load_font("arialbd.ttf", fit_size("arialbd.ttf", sub, 940, 46, 22))
    center(ds, (542, 1258), sub, sfont, BLACK, 8, BLACK)
    center(ds, (540, 1254), sub, sfont, WHITE, 6, BLACK)
    stamp_img.save(work_dir / "countdown_stamp.png")


def make_roundup_segment(card: dict, art: Image.Image, spec: dict, index: int, total_count: int, out_path: Path) -> None:
    """One full-bleed deal scene for a roundup: DEAL n/3, title, giant stamp, detail line."""
    base = ImageOps.fit(art.convert("RGB"), (W, H), Image.LANCZOS, centering=(0.5, 0.42))
    base = Image.blend(base, Image.new("RGB", (W, H), (5, 7, 12)), 0.26)
    grad = Image.new("L", (1, H))
    vals = []
    for y in range(H):
        if y < 640:
            a = int(215 * (1 - y / 640))
        elif y > 1100:
            a = int(238 * ((y - 1100) / (H - 1100)))
        else:
            a = 0
        vals.append(max(0, min(255, a)))
    grad.putdata(vals)
    grad = grad.resize((W, H))
    layer = Image.new("RGBA", (W, H), (4, 6, 10, 255))
    layer.putalpha(grad)
    img = Image.alpha_composite(base.convert("RGBA"), layer)
    d = ImageDraw.Draw(img)
    d.ellipse([56, 86, 78, 108], fill=ORANGE)
    d.text((92, 97), "PLAYSIGNAL", font=load_font("ariblk.ttf", 40), fill=WHITE, anchor="lm")
    cp = f"DEAL {index + 1}/{total_count}"
    cpf = load_font("ariblk.ttf", fit_size("ariblk.ttf", cp, 260, 44))
    cw = int(cpf.getlength(cp) + 56)
    pill(d, (1024 - cw, 66, 1024, 130), 26, ORANGE)
    center(d, (1024 - cw // 2, 98), cp, cpf, BLACK)
    title = str(spec.get("title") or card.get("title") or "").upper()
    tf, lines = fit_wrapped("ariblk.ttf", title, 940, 2, 142, 56)
    line_h = tf.size + 12
    y0 = 680 - (len(lines) - 1) * line_h // 2
    for i, line in enumerate(lines):
        d.text((552, y0 + i * line_h + 10), line, font=tf, fill=BLACK, anchor="mm", stroke_width=14, stroke_fill=BLACK)
        d.text((540, y0 + i * line_h), line, font=tf, fill=WHITE, anchor="mm", stroke_width=10, stroke_fill=BLACK)
    stamp, detail = roundup_stamp(card, spec)
    sfnt = load_font("ariblk.ttf", fit_size("ariblk.ttf", stamp, 920, 220, 80))
    d.text((550, 1160 + 12), stamp, font=sfnt, fill=BLACK, anchor="mm", stroke_width=14, stroke_fill=BLACK)
    d.text((540, 1160), stamp, font=sfnt, fill=ORANGE, anchor="mm", stroke_width=9, stroke_fill=BLACK)
    det = detail.upper()
    df = load_font("arialbd.ttf", fit_size("arialbd.ttf", det, 940, 44, 22))
    d.text((542, 1340 + 4), det, font=df, fill=BLACK, anchor="mm", stroke_width=8, stroke_fill=BLACK)
    d.text((540, 1340), det, font=df, fill=WHITE, anchor="mm", stroke_width=6, stroke_fill=BLACK)
    logo_badge(img, 540, 1765, 260)
    img.convert("RGB").save(out_path)


def make_roundup_endcard(cards: list[dict], specs: list[dict], spec: dict, arts: list[Image.Image], out_path: Path) -> None:
    """End card for a roundup: the 3 deals with thumbnails, deal lines, short links, CTA."""
    img = blurred_bg(arts[0] if arts else fallback_art(), dim=0.36, blur=36)
    d = ImageDraw.Draw(img)
    cx = 540
    ptext = "PLAYSIGNAL ROUNDUP"
    pf = load_font("ariblk.ttf", 46)
    pw = int(pf.getlength(ptext) + 70)
    pill(d, (cx - pw // 2, 104, cx + pw // 2, 180), 30, ORANGE)
    center(d, (cx, 142), ptext, pf, BLACK)
    center(d, (cx, 262), f"{len(cards)} DEAL{'S' if len(cards) != 1 else ''} LIVE NOW", load_font("ariblk.ttf", 84), WHITE, 4, BLACK)
    y = 360
    row_h = 256
    for i, (c, cs, a) in enumerate(zip(cards, specs, arts)):
        d.rounded_rectangle([52, y, 1028, y + 218], radius=26, fill=(12, 14, 20), outline=ORANGE, width=3)
        rounded_paste(img, a, 78, y + 38, 236, 142, 18)
        d = ImageDraw.Draw(img)
        stamp, detail = roundup_stamp(c, cs)
        d.text((344, y + 42), str(i + 1), font=load_font("ariblk.ttf", 40), fill=ORANGE, anchor="lm")
        title = str(cs.get("title") or c.get("title") or "").upper()
        tfnt, tlines = fit_wrapped("ariblk.ttf", title, 606, 1, 46, 20)
        d.text((390, y + 42), tlines[0] if tlines else title, font=tfnt, fill=WHITE, anchor="lm")
        detail_clean = detail.replace("  ·  ON STEAM", "")
        if detail_clean.upper().startswith(stamp.upper()):
            sline = detail_clean
        else:
            sline = f"{stamp}  ·  {detail_clean}"
        sfont, slines = fit_wrapped("arialbd.ttf", sline, 600, 1, 33, 15)
        d.text((344, y + 100), slines[0] if slines else sline, font=sfont, fill=ORANGE, anchor="lm")
        chart_card = str(c.get("category") or "").lower() == "streaming" and str(c.get("badge") or "").strip().startswith("#")
        why = "" if chart_card else short_why(clean_why(c), str(cs.get("title") or ""), max_chars=64)
        if why:
            wf = load_font("arialbd.ttf", 25)
            why_fit = why
            while len(why_fit) > 4 and wf.getlength(why_fit + "…") > 648:
                why_fit = why_fit[:-1].rstrip()
            if why_fit != why:
                why_fit = why_fit.rstrip(" ,.;:—–-") + "…"
            d.text((344, y + 146), why_fit, font=wf, fill=(228, 228, 232), anchor="lm")
        slug = cs.get("short_slug") or ""
        if slug:
            lf = load_font("consolab.ttf", 25)
            d.text((344, y + 186), cs.get("short_link") or pl.short_display(slug), font=lf, fill=GRAY, anchor="lm")
        y += row_h
    cta = str(spec.get("cta") or "LINK IN BIO").upper()
    cfnt = load_font("ariblk.ttf", fit_size("ariblk.ttf", cta, 600, 64))
    pill(d, (160, 1170, 920, 1276), 54, ORANGE)
    center(d, (cx, 1223), cta, cfnt, BLACK)
    center(d, (cx, 1322), "More free games & deals daily", load_font("arialbd.ttf", 32), (235, 235, 235))
    logo_badge(img, cx, 1392, 300)
    d = ImageDraw.Draw(img)
    center(d, (cx, 1452), spec.get("date_label") or "", load_font("arialbd.ttf", 26), (200, 200, 206))
    img.save(out_path)


# --------------------------------------------------------------- captions ----
def build_cues(words: list[dict], total: float) -> list[dict]:
    """Group words into 2-3 word caption flashes using exact WordBoundary times.

    Fixes from the Dec 20 audit:
    - only break on punctuation at the END of a word (hyphenated words like "open-world"
      no longer split mid-word), and glue a standalone "+" onto the previous word ("AMC+").
    - up to 3 words per cue, break on real pauses (>0.22s) or sentence punctuation.
    - a cue holds until the next cue starts so captions never blank out mid-sentence.
    """
    cleaned: list[dict] = []
    for raw in words:
        w = str(raw.get("w", ""))
        s = max(0.0, float(raw["s"]))
        e = max(s + 0.08, float(raw["e"]))
        if w.strip() == "+" and cleaned and not bool(raw.get("hard_cut")):
            cleaned[-1]["w"] = cleaned[-1]["w"].rstrip() + "+"
            cleaned[-1]["e"] = e
            continue
        cleaned.append({"w": w, "s": s, "e": e, "hard_cut": bool(raw.get("hard_cut"))})

    groups: list[list[dict]] = []
    cur: list[dict] = []
    for w in cleaned:
        if cur:
            gap = w["s"] - cur[-1]["e"]
            bare = cur[-1]["w"].rstrip("\"')]}")
            punct = bare.endswith((".", "!", "?", ",", ";", ":"))
            if gap > 0.22 or len(cur) >= 3 or punct or cur[-1].get("hard_cut"):
                groups.append(cur)
                cur = []
        cur.append(w)
    if cur:
        groups.append(cur)

    cues: list[dict] = []
    for i, group in enumerate(groups):
        s = max(0.0, group[0]["s"] + LEAD - 0.02)
        e = group[-1]["e"] + LEAD + 0.06
        if i + 1 < len(groups):
            next_s = max(0.0, groups[i + 1][0]["s"] + LEAD - 0.02)
            if next_s - 0.01 > s + 0.14:
                e = next_s - 0.01  # hold the caption until the next flash (no dead gap mid-sentence)
            else:
                e = max(s + 0.12, next_s - 0.01)
        s = round(min(s, total), 2)
        e = round(min(max(e, s + 0.14), total), 2)
        cues.append({"text": " ".join(x["w"] for x in group), "s": s, "e": e})
    return cues


def fmt_ts(t: float) -> str:
    ms = int(round(t * 1000))
    h = ms // 3600000
    ms %= 3600000
    m = ms // 60000
    ms %= 60000
    s = ms // 1000
    ms %= 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


# ----------------------------------------------------------- script & spec ---
def apply_overrides(card: dict, ov: dict, fmt: str = "deal_alert") -> tuple[dict, dict]:
    c = dict(card)
    for k in ("title", "source", "badge", "eyebrow", "deadline"):
        if ov.get(k):
            c[k] = ov[k]
    fmt = cf.normalize_format(fmt) or "deal_alert"
    fm = fact_map(card)
    pct = re.search(r"(\d+)\s*%", str(c.get("badge") or "").replace("−", "-"))
    dl = deadline_display(card)
    today = dt.datetime.now().strftime("%b %d, %Y").upper()
    left, main, right = default_headline(card)
    link_slug = pl.resolve_slug(card, str(ov.get("short_slug") or ov.get("slug") or ""))
    fmt_pill = (cf.FORMATS.get(fmt) or {}).get("pill")
    spec = {
        "title": ov.get("title") or str(card.get("title") or ""),
        "pill": ov.get("pill") or fmt_pill or default_pill(card),
        "format": fmt,
        "badge_label": ov.get("badge_label") or default_badge(card),
        "subline": ov.get("subline") or default_subline(card),
        "headline_left": ov.get("headline_left", left),
        "headline_main": ov.get("headline", main),
        "headline_right": ov.get("headline_right", right),
        "cta": ov.get("cta") or "WEBSITE IN BIO",
        "short_slug": link_slug,
        "short_link": pl.short_display(link_slug),
        "date_label": ov.get("date_label") or today,
        "end_sub": ov.get("end_sub") or (
            f"{str(card.get('source') or '').strip()} · {dl}" if card.get("source") else dl
        ),
        "hook": ov.get("hook") or str(card.get("title") or "").upper(),
        "script": ov.get("script") or default_script(card, str(ov.get("hype") or ""), fmt),
    }
    return c, spec


def build_caption(card: dict, spec: dict, ov: dict) -> tuple[str, str]:
    if ov.get("caption"):
        body = str(ov["caption"]).strip()
        tags = str(ov.get("hashtags") or "").strip()
        return body, tags
    try:
        import make_carousel as mc
        full = mc.build_caption(card)
        lines = full.split("\n", 1)
        body = lines[0]
        tags = lines[1] if len(lines) > 1 else ""
    except Exception:
        title = spec["title"]
        body = f"{title} — full details on PlaySignal."
        tags = "#gaming #gamingdeals #playsignal"
    if ov.get("hashtags"):
        tags = str(ov["hashtags"]).strip()
    # No hard dollar prices in post caption text either (feels scammy; keep discount/free/deadline).
    body = re.sub(
        r"\s*[—–-]\s*\$?\d+(?:\.\d{1,2})?(?:\s*dollars)?(?:\s*,\s*was\s*\$?\d+(?:\.\d{1,2})?)?",
        "", body, flags=re.I,
    )
    body = re.sub(r"\b(?:zero dollars|\$\d+(?:\.\d{1,2})?)\b", "", body, flags=re.I)
    body = re.sub(r"\s{2,}", " ", body).strip()
    return body, tags


# --------------------------------------------------------------- selection ---
def load_json(path: Path, default):
    try:
        # utf-8-sig tolerates Windows/PowerShell-saved queue JSON files with a BOM.
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def parse_iso(s: str):
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def pick_card(data: dict, slot: str, queue: dict, tracker: list) -> dict:
    signals = data.get("signals") or []
    by_id = {str(s.get("id")): s for s in signals if isinstance(s, dict)}
    if queue.get("cardId"):
        if str(queue["cardId"]) in by_id:
            return by_id[str(queue["cardId"])]
        raise SystemExit(f"Queue cardId not found in data.json: {queue['cardId']}")
    now = dt.datetime.now(dt.timezone.utc)
    recent = set()
    for entry in tracker:
        t = parse_iso(entry.get("builtAt"))
        if t and (now - t).total_seconds() < 36 * 3600:
            recent.add(str(entry.get("id")))
            for cid in entry.get("cardIds") or []:
                if cid:
                    recent.add(str(cid))
    concrete = ("free", "steam", "streaming")
    live = []
    for s in signals:
        if not isinstance(s, dict) or not s.get("title"):
            continue
        if str(s.get("category") or "").lower() not in concrete:
            continue
        exp = parse_iso(s.get("expires"))
        if exp and exp <= now:
            continue
        live.append(s)
    prefs = SLOT_CATEGORIES.get(slot, concrete)
    for pref in prefs:
        pool = [s for s in live if str(s.get("category") or "").lower() == pref and str(s.get("id")) not in recent]
        if pool:
            pool.sort(key=lambda s: (-float(s.get("score") or 0), str(s.get("expires") or "9999")))
            return pool[0]
    pool = [s for s in live if str(s.get("id")) not in recent] or live
    if not pool:
        raise SystemExit("No eligible card in data.json")
    pool.sort(key=lambda s: -float(s.get("score") or 0))
    return pool[0]


# ------------------------------------------------------------------- main ----
def main() -> int:
    ap = argparse.ArgumentParser(description="Build a PlaySignal 9:16 short video.")
    ap.add_argument("--id", default="", help="card id from data.json")
    ap.add_argument("--index", type=int, default=None, help="card index in data.json signals")
    ap.add_argument("--auto", action="store_true", help="pick the best eligible card for the slot")
    ap.add_argument("--slot", choices=("morning", "midday", "evening"), default="")
    ap.add_argument("--override", default="", help="JSON override file (defaults to slot queue file)")
    ap.add_argument("--out-dir", default=str(ASSETS))
    ap.add_argument("--data", default=str(ROOT / "data.json"))
    ap.add_argument("--force", action="store_true", help="rebuild even if video exists / already built today")
    ap.add_argument("--hook", default="")
    ap.add_argument("--script", default="")
    ap.add_argument("--hype", default="", help="optional extra beat inserted into the default script (e.g. 'after the Edgerunners 2 update too?!')")
    ap.add_argument("--format", default="", help="content format (deal_alert, hot_take, this_is_your_sign, price_check); default is auto-picked")
    ap.add_argument("--layout", default="", help="visual layout (stack, fullbleed, split, roundup, countdown); default is auto-picked")
    ap.add_argument("--cta", default="")
    ap.add_argument("--music", default="")
    ap.add_argument("--no-music", action="store_true")
    ap.add_argument("--no-gameplay", action="store_true", help="do not auto-add YouTube gameplay footage")
    ap.add_argument("--voice", default="")
    ap.add_argument("--rate", default="")
    ap.add_argument("--trailer", default="")
    ap.add_argument("--out-name", default="")
    ap.add_argument("--short-slug", default="", help="override short-link slug (e.g. spyro)")
    ap.add_argument("--no-track", action="store_true", help="do not update video-built.json")
    args = ap.parse_args()

    slot = args.slot
    if args.auto and not slot:
        h = dt.datetime.now().hour
        slot = "morning" if h < 11 else ("midday" if h < 16 else "evening")
    today = dt.datetime.now().strftime("%Y-%m-%d")

    ov_path = Path(args.override) if args.override else None
    if not ov_path and slot:
        cand = QUEUE_DIR / f"{today}-{slot}.json"
        if cand.exists():
            ov_path = cand
    ov = load_json(ov_path, {}) if ov_path else {}
    if not isinstance(ov, dict):
        ov = {}
    for key, val in (("hook", args.hook), ("script", args.script), ("hype", args.hype), ("format", args.format),
                     ("layout", args.layout), ("cta", args.cta), ("music", args.music),
                     ("voice", args.voice), ("rate", args.rate), ("trailer", args.trailer), ("out_name", args.out_name),
                     ("short_slug", args.short_slug)):
        if val:
            ov[key] = val
    if args.no_music:
        ov["music"] = None

    try:
        data = json.loads(Path(args.data).read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"Could not read data file ({type(exc).__name__}); aborting.")
        return 1
    tracker = load_json(TRACKER, [])
    if not isinstance(tracker, list):
        tracker = []

    if args.auto:
        try:
            card = pick_card(data, slot or "midday", ov, tracker)
        except SystemExit as exc:
            print(f"[auto] {exc}")
            return 1
    else:
        signals = data.get("signals") or []
        try:
            if args.id:
                card = next(s for s in signals if str(s.get("id")) == args.id)
            else:
                card = signals[args.index or 0]
        except Exception:
            print("Card not found in data.json; aborting.")
            return 1

    card_id = str(card.get("id") or "card")
    # Layout axis: forced (queue/--layout) > performance-weighted > day+slot rotation.
    if ov.get("layout") and not cl.normalize_layout(ov.get("layout")):
        print(f"[layout] unknown layout '{ov.get('layout')}' ignored; auto-picking")
        ov.pop("layout", None)
    roundup_pool = pick_roundup_cards(data, tracker, ov, count=ROUNDUP_COUNT)
    forced_cards = _roundup_cards_override(ov)
    need_deals = ROUNDUP_MIN_FORCED if forced_cards else ROUNDUP_COUNT
    roundup_ok = len(roundup_pool) >= need_deals
    layout = cl.select_layout(card, slot or "manual", today, ov, ASSETS / "layout-scores.json", roundup_ok=roundup_ok)
    forced_layout = cl.normalize_layout(ov.get("layout"))
    if layout == "roundup" and not roundup_ok:
        print(f"[layout] roundup needs {need_deals} live deals in data.json (found {len(roundup_pool)}); falling back to stack")
        layout = "stack"
    if forced_layout:
        raw_layout = str(ov.get("layout") or "").strip()
        alias_note = f": {raw_layout} -> {layout}" if raw_layout.lower().replace(" ", "_") != layout else ""
        print(f"[layout] {layout} [override{alias_note}]")
    else:
        print(f"[layout] {layout} [auto]")
    # Content format: forced (queue/--format) > performance-weighted pick > day+slot rotation.
    if ov.get("format") and not cf.normalize_format(ov.get("format")):
        print(f"[format] unknown format '{ov.get('format')}' ignored; auto-picking")
        ov.pop("format", None)
    fmt = cf.select_format(card, slot or "manual", today, ov, ASSETS / "format-scores.json")
    format_note = ""
    forced_fmt = cf.normalize_format(ov.get("format"))
    if layout == "roundup":
        if forced_fmt and forced_fmt != "deal_alert":
            format_note = f"forced format '{ov.get('format')}' ignored — roundup uses its own multi-card script"
            print(f"[format] deal_alert [roundup multi-card script; ignored forced format '{ov.get('format')}']")
        else:
            format_note = "roundup multi-card script"
            print("[format] deal_alert [roundup multi-card script]")
        fmt = "deal_alert"  # roundup has its own multi-card script in the signature hype voice
    else:
        print(f"[format] {fmt}" + (" [override]" if forced_fmt else " [auto]"))
    if layout == "roundup":
        cards = roundup_pool
        card_id = f"roundup-{today}" + (f"-{slot}" if slot else "")
        spec = build_roundup_spec(cards, ov, today, slot)
        ccard = cards[0]
        slug = ov.get("out_name") or spec.get("_slug") or f"roundup-{today}"
    else:
        cards = [card]
        ccard, spec = apply_overrides(card, ov, fmt)
        spec["layout"] = layout
        slug = ov.get("out_name") or (re.sub(r"[^a-z0-9]+", "-", str(ccard.get("title") or "video").lower()).strip("-")[:42] + "-" + today)
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(slug)).strip("-")

    if ov.get("date_label"):
        spec["date_label"] = str(ov["date_label"]).upper()
    if not ov.get("date_label"):
        spec["date_label"] = dt.datetime.now().strftime("%b %d, %Y").upper()
    if slot and not ov.get("date_label"):
        # queue files for another date can set date_label themselves
        pass

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    final_path = out_dir / f"{slug}.mp4"
    if final_path.exists() and not args.force:
        print(f"[skip] {final_path.name} already exists (use --force to rebuild)")
        return 0
    if args.auto and not args.force:
        for e in tracker:
            if str(e.get("id")) == card_id and str(e.get("date")) == today and str(e.get("slot") or "") == (slot or ""):
                print(f"[skip] already built {card_id} for {today} {slot}")
                return 0

    work = ASSETS / "work" / slug
    work.mkdir(parents=True, exist_ok=True)
    for fn in ("impact.ttf", "arialbd.ttf", "ariblk.ttf"):
        try:
            if (FONT_DIR / fn).exists():
                shutil.copy2(FONT_DIR / fn, work / fn)
        except OSError:
            pass
    if layout == "roundup":
        print(f"[cards] {card_id} | " + " | ".join(str(c.get("title")) for c in cards) + f" | slot={slot or 'manual'}")
    else:
        print(f"[card] {card_id} | {ccard.get('category')} | {spec['title']} | slot={slot or 'manual'}")

    # 1) art
    arts: list[Image.Image] = []
    if layout == "roundup":
        for i, c in enumerate(cards):
            a = fetch_image(c.get("image"), work / f"art_{i}.jpg")
            a.save(work / f"art_{i}.png")
            arts.append(a)
        art = arts[0]
    else:
        art = fetch_image(ccard.get("image"), work / "art.jpg")
        art.save(work / "art.png")

    # 2) voiceover (queue override > card theme accent > daily rotation)
    day_voice, day_rate, day_pitch = voice_for_day()
    theme = voice_theme_for_card(card) if layout != "roundup" else None
    if ov.get("voice"):
        voice = ov["voice"]
        rate = ov.get("rate") or day_rate
        pitch = ov.get("pitch") or day_pitch
        voice_tag = "[override]"
        voice_theme_id = ""
    elif theme:
        voice = theme["voice"]
        rate = ov.get("rate") or theme["rate"]
        pitch = ov.get("pitch") or theme["pitch"]
        voice_tag = f"[theme: {theme['label']}]"
        voice_theme_id = theme["id"]
    else:
        voice = day_voice
        rate = ov.get("rate") or day_rate
        pitch = ov.get("pitch") or day_pitch
        voice_tag = "[daily rotation]"
        voice_theme_id = ""
    print(f"[voice] {voice} ({rate}, {pitch}) {voice_tag}")
    script = humanize_vo_text(spec["script"])
    try:
        words = make_voice(script, work / "vo.mp3", work / "vo.json", voice, rate, pitch)
    except Exception as exc:
        print(f"[voice] failed ({type(exc).__name__}: {exc}); aborting without touching existing output.")
        return 1
    vo_dur = probe_duration(work / "vo.mp3")
    hook_boost_end = 0.0
    _hook, _hook_body = split_hook(script)
    if _hook and _hook_body and words:
        n_hook = min(len(words), len(_hook.split()))
        hook_boost_end = round(LEAD + float(words[n_hook - 1]["e"]) + 0.08, 2)
    total = round(LEAD + vo_dur + TAIL, 2)
    intro = round(max(2.8, min(4.4, total * 0.20)), 2)
    end_dur = round(max(2.6, min(3.6, total * 0.16)), 2)
    mid = round(total - intro - end_dur, 2)
    if mid < 3.0:
        intro, end_dur = 2.8, 2.6
        mid = round(total - intro - end_dur, 2)
    r_starts: list[float] = []
    r_end_start = 0.0
    r_durs: list[float] = []
    if layout == "roundup":
        r_starts, r_end_start = roundup_segment_times(words, total, len(cards))
        end_dur = round(total - r_end_start, 2)
        r_durs = [round((r_starts[i + 1] if i + 1 < len(r_starts) else r_end_start) - r_starts[i], 2) for i in range(len(r_starts))]
        print(f"[timing] vo={vo_dur:.2f}s total={total:.2f}s segments={r_starts} end={r_end_start}")
    else:
        print(f"[timing] vo={vo_dur:.2f}s total={total:.2f}s intro={intro} mid={mid} end={end_dur}")

    # 2b) auto gameplay footage from YouTube (cached in trailers/, falls back to art motion)
    if layout != "roundup" and not ov.get("trailer") and not getattr(args, "no_gameplay", False) and not ov.get("no_gameplay"):
        try:
            import gameplay_clip
            gp_clip = gameplay_clip.find_gameplay(
                str(card.get("title") or spec["title"]),
                str(card.get("id") or ""),
                mid,
                TRAILERS,
                hint_text=f"{card.get('why') or ''} {card.get('eyebrow') or ''}",
                category=str(card.get("category") or ""),
            )
            if gp_clip:
                try:
                    ov["trailer"] = str(Path(gp_clip["path"]).relative_to(ASSETS))
                except Exception:
                    ov["trailer"] = str(gp_clip["path"])
                ov["clip_starts"] = gp_clip["clip_starts"]
                print(f"[gameplay] {'cached' if gp_clip.get('cached') else 'downloaded'} clip {Path(gp_clip['path']).name} starts={gp_clip['clip_starts']}")
                print(f"[gameplay] source: {str(gp_clip.get('source') or '')[:100]} | query: {str(gp_clip.get('query') or '')[:80]}")
            else:
                print("[gameplay] no clip found; using art motion")
        except Exception as exc:
            print(f"[gameplay] auto clip failed ({type(exc).__name__}); using art motion")

    # 3) graphics
    sub_specs: list[dict] = []
    if layout == "stack":
        make_hookcard(ccard, art, spec, work / "hookcard.png")
        make_endcard(ccard, art, spec, work / "endcard.png")
        make_midart(ccard, art, spec, work / "midart.png")
    elif layout == "roundup":
        for i, (c, a) in enumerate(zip(cards, arts)):
            _cs, cspec = apply_overrides(c, {}, "deal_alert")
            cspec["date_label"] = spec["date_label"]
            make_roundup_segment(c, a, cspec, i, len(cards), work / f"roundup_seg_{i}.png")
            sub_specs.append(cspec)
        make_roundup_endcard(cards, sub_specs, spec, arts, work / "roundup_end.png")
    elif layout == "fullbleed":
        make_fullbleed_bg(art, work / "fb_bg.png")
        make_scrim(work / "fb_scrim.png")
    elif layout == "split":
        make_split_panel(ccard, art, spec, work / "split_panel.png")
        make_fullbleed_bg(art, work / "fb_bg.png")
    elif layout == "countdown":
        make_countdown_layers(ccard, spec, work)
        make_fullbleed_bg(art, work / "fb_bg.png")

    trailer_path = None
    clip_starts = ov.get("clip_starts") or []
    if isinstance(clip_starts, (int, float)):
        clip_starts = [float(clip_starts)]
    elif isinstance(clip_starts, (list, tuple)):
        clip_starts = list(clip_starts)
    else:
        clip_starts = []
    if ov.get("trailer") and layout != "roundup":
        tp = Path(str(ov["trailer"]))
        if not tp.is_absolute():
            tp = ASSETS / tp
        if tp.exists():
            trailer_path = tp
        else:
            print(f"[trailer] missing {tp}; using art motion")

    if layout in ("fullbleed", "split", "countdown"):
        has_trailer = trailer_path is not None
        if has_trailer:
            trailer_dur = 0.0
            try:
                trailer_dur = probe_duration(trailer_path)
            except Exception:
                trailer_dur = 0.0
            if not clip_starts:
                start_default = default_trailer_start(trailer_dur, total)
                clip_starts = [start_default]
                if start_default > 0:
                    print(f"[trailer] no clip_starts; starting at {start_default:.1f}s to skip intros/rating slates")
            try:
                start0 = float(clip_starts[0] or 0.0)
            except Exception:
                start0 = 0.0
            if start0 < 0:
                start0 = 0.0
            if trailer_dur > 0:
                max_start = max(0.0, trailer_dur - total - 0.2)
                if start0 > max_start:
                    print(f"[trailer] clip_starts[0]={start0:.1f}s too late for a {total:.1f}s cut on a {trailer_dur:.1f}s clip; clamping to {max_start:.1f}s")
                    start0 = max_start
            clip_starts = [start0] + clip_starts[1:]
    else:
        has_trailer = trailer_path is not None and len(clip_starts) > 0

    # 4) captions: exact WordBoundary timing for the whole VO, shown in every scene.
    cues = build_cues(words, total)
    end_start = round(max(intro, total - end_dur), 2)
    dt_filters = []
    for cap_idx, c in enumerate(cues):
        txt = c["text"].upper()
        if layout == "stack":
            cue_mid = (c["s"] + c["e"]) / 2.0
            if cue_mid < intro or cue_mid >= end_start:
                y_use, max_w, hi = 1485, 860, 84
            elif has_trailer:
                y_use, max_w, hi = GAME_CAP_Y, 900, 92
            else:
                y_use, max_w, hi = 1170, 800, 92
        elif layout == "roundup":
            y_use, max_w, hi = 1590, 880, 84
        elif layout == "fullbleed":
            y_use, max_w, hi = 1615, 880, 86
        elif layout == "countdown":
            y_use, max_w, hi = 1630, 880, 84
        else:  # split
            y_use, max_w, hi = 1675, 900, 70
        size = fit_size("impact.ttf", txt, max_w, hi)
        tf = work / f"cap_{cap_idx}.txt"
        tf.write_text(txt, encoding="utf-8")
        dt_filters.append(
            f"drawtext=fontfile=impact.ttf:textfile={tf.name}:expansion=none:"
            f"fontsize={size}:fontcolor=white:borderw=6:bordercolor=black:shadowx=4:shadowy=4:shadowcolor=black@0.45:"
            f"x=540-text_w/2:y={y_use}-text_h/2:enable='between(t,{c['s']},{c['e']})'"
        )

    # 5) video graph + input list (vo/music/sfx indices are appended after the layout's video inputs)
    fc = []
    cmd = ["ffmpeg", "-y", "-v", "error"]
    if layout == "stack":
        # Hook scene: full-bleed art punches in from a quick zoom, with two flash frames for the scroll-stopping beat.
        fc.append(
            f"[0:v]fps=30,trim=duration={intro},setpts=PTS-STARTPTS,"
            f"zoompan=z='if(lt(on,8),1.12-0.011*on,1.032+0.08*(on-8)/(30*{intro}))':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=1080x1920:fps=30,"
            f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.35:t=fill:enable='between(t,0.12,0.16)',"
            f"drawbox=x=0:y=0:w=iw:h=ih:color=0xFF6D00@0.25:t=fill:enable='between(t,0.76,0.80)',"
            f"format=yuv420p,setsar=1[s0]"
        )
        mids = []
        if has_trailer:
            n = len(clip_starts)
            shot = round(mid / n, 3)
            durs = [shot] * (n - 1) + [round(mid - shot * (n - 1), 3)]
            fc.append(f"[1:v]split={n}" + "".join(f"[t{i}]" for i in range(n)))
            for i in range(n):
                # Keep the full 16:9 game frame centered in a 9:16 canvas, with a blurred fill behind it.
                fc.append(
                    f"[t{i}]trim=start={float(clip_starts[i]):.3f}:duration={durs[i]:.3f},setpts=PTS-STARTPTS,fps=30,"
                    f"split=2[b{i}][f{i}]"
                )
                fc.append(
                    f"[b{i}]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                    f"boxblur=30:2,eq=brightness=-0.16:saturation=0.9,format=yuv420p[bg{i}]"
                )
                fc.append(
                    f"[f{i}]scale=1080:{GAME_H}:force_original_aspect_ratio=increase:flags=lanczos,"
                    f"crop=1080:{GAME_H},unsharp=5:5:0.6:5:5:0.0,setsar=1,format=yuv420p[fg{i}]"
                )
                fc.append(
                    f"[bg{i}][fg{i}]overlay=x=0:y={GAME_Y}:shortest=1,"
                    f"drawbox=x=0:y={GAME_Y - 6}:w=iw:h=6:color=0xFF6D00@0.95:t=fill,"
                    f"drawbox=x=0:y={GAME_Y + GAME_H}:w=iw:h=6:color=0xFF6D00@0.95:t=fill,"
                    f"setsar=1,format=yuv420p[g{i}]"
                )
                mids.append(f"g{i}")
        else:
            fc.append(
                f"[1:v]fps=30,trim=duration={mid},setpts=PTS-STARTPTS,"
                f"zoompan=z='min(zoom+0.00035,1.10)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=1080x1920:fps=30,"
                f"format=yuv420p,setsar=1[g0]"
            )
            mids.append("g0")
        fc.append(f"[2:v]fps=30,trim=duration={end_dur},setpts=PTS-STARTPTS,format=yuv420p,setsar=1[s_end]")
        fc.append("".join(["[s0]"] + [f"[{m}]" for m in mids] + ["[s_end]"]) + f"concat=n={2 + len(mids)}:v=1:a=0[cat]")
        fc.append("[cat]" + ",".join(dt_filters) + "[v]" if dt_filters else "[cat]null[v]")
        cmd += ["-loop", "1", "-t", str(intro + 0.5), "-r", "30", "-i", str(work / "hookcard.png")]
        if has_trailer:
            cmd += ["-i", str(trailer_path)]
        else:
            cmd += ["-loop", "1", "-t", str(mid + 0.5), "-r", "30", "-i", str(work / "midart.png")]
        cmd += ["-loop", "1", "-t", str(end_dur + 0.5), "-r", "30", "-i", str(work / "endcard.png")]
        vo_idx = 3
    elif layout == "roundup":
        # 3 full-bleed deal segments cut on the spoken "One:/Two:/Three:" markers + 3-deal end card.
        seg_labels = []
        for i in range(len(cards)):
            cmd += ["-loop", "1", "-t", str(r_durs[i] + 0.5), "-r", "30", "-i", str(work / f"roundup_seg_{i}.png")]
            fc.append(
                f"[{i}:v]fps=30,trim=duration={r_durs[i]},setpts=PTS-STARTPTS,"
                f"zoompan=z='min(zoom+0.00035,1.08)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=1080x1920:fps=30,"
                f"format=yuv420p,setsar=1[r{i}]"
            )
            seg_labels.append(f"[r{i}]")
        e_idx = len(cards)
        cmd += ["-loop", "1", "-t", str(end_dur + 0.5), "-r", "30", "-i", str(work / "roundup_end.png")]
        fc.append(f"[{e_idx}:v]fps=30,trim=duration={end_dur},setpts=PTS-STARTPTS,format=yuv420p,setsar=1[r{e_idx}]")
        seg_labels.append(f"[r{e_idx}]")
        fc.append("".join(seg_labels) + f"concat=n={len(seg_labels)}:v=1:a=0[cat]")
        flash_filters = []
        for t_b in [r_starts[i] for i in range(1, len(r_starts))] + [r_end_start]:
            t_b = round(float(t_b), 2)
            if t_b > 0.15:
                flash_filters.append(
                    f"drawbox=x=0:y=0:w=iw:h=ih:color=0xFF6D00@0.28:t=fill:enable='between(t,{max(0.0, t_b - 0.04):.2f},{t_b + 0.04:.2f})'"
                )
        vchain = flash_filters + dt_filters
        fc.append("[cat]" + (",".join(vchain) if vchain else "null") + "[v]")
        vo_idx = e_idx + 1
    else:
        # fullbleed / split: one continuous media stream for the whole video.
        if has_trailer:
            start0 = float(clip_starts[0] or 0.0)
            cmd += ["-i", str(trailer_path)]
            fc.append(
                f"[0:v]trim=start={start0:.3f}:duration={total},setpts=PTS-STARTPTS,fps=30,"
                f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                f"unsharp=5:5:0.5:5:5:0.0,tpad=stop_mode=clone:stop_duration={total},trim=duration={total},"
                f"setsar=1,format=yuv420p[base]"
            )
        else:
            cmd += ["-loop", "1", "-t", str(total + 0.5), "-r", "30", "-i", str(work / "fb_bg.png")]
            fc.append(
                f"[0:v]fps=30,trim=duration={total},setpts=PTS-STARTPTS,"
                f"zoompan=z='min(zoom+0.00045,1.10)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=1080x1920:fps=30,"
                f"format=yuv420p,setsar=1[base]"
            )
        overlay_hold = round(max(2.6, min(4.8, total * 0.24)), 2)
        if overlay_hold > total - 1.0:
            overlay_hold = round(max(1.5, total - 1.0), 2)
        overlay_fade = 0.4
        if layout in ("fullbleed", "countdown"):
            print(f"[overlay] big text/band clears at {overlay_hold:.1f}s (fade {overlay_fade:.1f}s); captions stay")
        if layout == "fullbleed":
            cmd += ["-loop", "1", "-t", str(total + 0.5), "-r", "30", "-i", str(work / "fb_scrim.png")]
            fc.append(f"[1:v]format=rgba,fade=t=out:st={overlay_hold}:d={overlay_fade}:alpha=1[sc]")
            vchain = fullbleed_drawtexts(ccard, spec, work, hold=overlay_hold) + dt_filters
            fc.append("[base][sc]overlay=0:0:shortest=1," + ",".join(vchain) + ",fps=30,format=yuv420p[v]")
            vo_idx = 2
        elif layout == "split":
            cmd += ["-loop", "1", "-t", str(total + 0.5), "-r", "30", "-i", str(work / "split_panel.png")]
            fc.append("[1:v]format=rgba[panel]")
            vchain = dt_filters or ["null"]
            fc.append("[base][panel]overlay=0:0:shortest=1," + ",".join(vchain) + ",fps=30,format=yuv420p[v]")
            vo_idx = 2
        else:
            # countdown: animated scrim/band/title/stamp that fades away after the first few seconds (captions stay)
            for fn in ("countdown_scrim.png", "countdown_band.png", "countdown_title.png", "countdown_stamp.png"):
                cmd += ["-loop", "1", "-t", str(total + 0.5), "-r", "30", "-i", str(work / fn)]
            fade_out = f",fade=t=out:st={overlay_hold}:d={overlay_fade}:alpha=1"
            fc.append(f"[1:v]format=rgba{fade_out}[sc]")
            fc.append(f"[2:v]format=rgba,fade=t=in:st=0.05:d=0.22:alpha=1{fade_out}[band]")
            fc.append(f"[3:v]format=rgba,fade=t=in:st=0.18:d=0.28:alpha=1{fade_out}[title]")
            fc.append(f"[4:v]format=rgba,fade=t=in:st=0.30:d=0.30:alpha=1{fade_out}[stamp]")
            fc.append("[base][sc]overlay=0:0:shortest=1[b0]")
            fc.append("[b0][band]overlay=x=0:y='-130*pow(max(0,1-t/0.5),2)':shortest=1[b1]")
            fc.append("[b1][title]overlay=x=0:y='24*max(0,1-t/0.35)+4*sin(2*PI*t/3.1)':shortest=1[b2]")
            vchain = dt_filters or ["null"]
            fc.append("[b2][stamp]overlay=x=0:y='46*max(0,1-t/0.55)+6*sin(2*PI*t/2.7)':shortest=1," + ",".join(vchain) + ",fps=30,format=yuv420p[v]")
            vo_idx = 5

    # audio
    music_file = ov.get("music")
    if music_file is None and "music" not in ov and not args.no_music:
        music_file = DEFAULT_MUSIC.get(slot or "midday")
    music_path = None
    if music_file:
        mp = Path(str(music_file))
        if not mp.is_absolute():
            mp = MUSIC_DIR / mp
        if mp.exists():
            music_path = mp
        else:
            print(f"[music] missing {mp}; continuing without music")
    vol = float(ov.get("music_volume", 0.22))
    sfx_paths = ensure_hook_sfx()
    music_idx = vo_idx + 1 if music_path else -1
    sfx_base = (music_idx + 1) if music_path else (vo_idx + 1)
    cut_times: list[float] = []
    if layout == "roundup":
        raw_cuts = [r_starts[i] for i in range(1, len(r_starts))] + [r_end_start]
        cut_times = [round(float(t), 2) for t in raw_cuts if 0.15 < float(t) < total - 0.1]
    sfx_prefix = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    fc.append(
        f"[{sfx_base}:a]{sfx_prefix},volume=0.38,"
        f"apad,atrim=0:{total},asetpts=PTS-STARTPTS[sfx0]"
    )
    if cut_times:
        n_cut = len(cut_times)
        fc.append(
            f"[{sfx_base + 1}:a]{sfx_prefix},volume=0.55,asplit={1 + n_cut}"
            + "[imp_hook]" + "".join(f"[impcut{i}]" for i in range(n_cut))
        )
        fc.append(f"[imp_hook]adelay=130|130,apad,atrim=0:{total},asetpts=PTS-STARTPTS[sfx1]")
    else:
        fc.append(
            f"[{sfx_base + 1}:a]{sfx_prefix},volume=0.55,"
            f"adelay=130|130,apad,atrim=0:{total},asetpts=PTS-STARTPTS[sfx1]"
        )
    fc.append(
        f"[{sfx_base + 2}:a]{sfx_prefix},volume=0.36,"
        f"adelay=760|760,apad,atrim=0:{total},asetpts=PTS-STARTPTS[sfx2]"
    )
    fc.append("[sfx0][sfx1][sfx2]amix=inputs=3:normalize=0:duration=first[sfx_hook]")
    if cut_times:
        cut_labels = []
        for i, t_cut in enumerate(cut_times):
            ms = int(round(t_cut * 1000))
            fc.append(f"[impcut{i}]volume=0.78,adelay={ms}|{ms},apad,atrim=0:{total},asetpts=PTS-STARTPTS[cut{i}]")
            cut_labels.append(f"[cut{i}]")
        fc.append("[sfx_hook]" + "".join(cut_labels) + f"amix=inputs={1 + len(cut_labels)}:normalize=0:duration=first[sfx]")
        print(f"[sfx] roundup cut punches at {cut_times}")
    else:
        fc.append("[sfx_hook]anull[sfx]")
    fc.append(f"[{vo_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,adelay={int(LEAD * 1000)}:all=1,apad,atrim=0:{total},asetpts=PTS-STARTPTS,loudnorm=I=-15:TP=-1.5:LRA=13,aresample=48000[vo]")
    # Keep the opening take noticeably louder than the body even after final loudness normalization.
    hook_boost = (
        f"volume=volume=1.55:enable='between(t,{LEAD},{hook_boost_end})',"
        if hook_boost_end > LEAD else ""
    )
    _cta = cta_span(words)
    cta_s = round(LEAD + _cta[0], 2) if _cta else 0.0
    cta_e = round(LEAD + _cta[1], 2) if _cta else 0.0
    # Drop the closing whispered CTA a few dB more after loudness normalization so it stays a real whisper.
    whisper_quiet = (
        f"volume=volume=0.55:enable='between(t,{cta_s},{cta_e})',"
        if _cta else ""
    )
    if music_path:
        fade_out = max(0.0, total - 1.4)
        duck = f",volume=volume=0.45:enable='between(t,{cta_s},{cta_e})'" if _cta else ""
        fc.append(
            f"[{music_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,aloop=loop=-1:size=2147483647,atrim=0:{total},"
            f"asetpts=PTS-STARTPTS,loudnorm=I=-20:TP=-2:LRA=11,volume={vol}{duck},afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out:.2f}:d=1.4[m]"
        )
        # Sidechain-duck the music under the VO so speech always sits clearly above the bed.
        fc.append("[vo]asplit=2[vo_mix][vo_sc]")
        fc.append("[m][vo_sc]sidechaincompress=threshold=0.025:ratio=8:attack=15:release=350:makeup=1[duck]")
        fc.append(f"[vo_mix][duck][sfx]amix=inputs=3:normalize=0:duration=first,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,{hook_boost}{whisper_quiet}alimiter=limit=0.89[a]")
    else:
        fc.append(f"[vo][sfx]amix=inputs=2:normalize=0:duration=first,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,{hook_boost}{whisper_quiet}alimiter=limit=0.89[a]")
    graph = work / "filter.txt"
    graph.write_text(";\n".join(fc), encoding="utf-8")

    # 6) ffmpeg inputs (audio inputs follow the layout's video inputs)
    cmd += ["-i", str(work / "vo.mp3")]
    if music_path:
        cmd += ["-i", str(music_path)]
    cmd += ["-i", str(sfx_paths["whoosh"]), "-i", str(sfx_paths["impact"]), "-i", str(sfx_paths["ding"])]
    tmp_out = work / f"out-{os.getpid()}.mp4"
    cmd += ["-/filter_complex", str(graph), "-map", "[v]", "-map", "[a]", "-t", str(total),
            "-c:v", "libx264", "-crf", "19", "-preset", "medium", "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000", "-movflags", "+faststart", str(tmp_out)]
    r = subprocess.run(cmd, cwd=str(work), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if r.returncode != 0 or not tmp_out.exists() or tmp_out.stat().st_size < 50000:
        print("[encode] FAILED:", (r.stderr or "")[-1200:])
        try:
            tmp_out.unlink()
        except OSError:
            pass
        return 1
    if final_path.exists():
        backup = final_path.with_suffix(".mp4.bak")
        try:
            shutil.copy2(final_path, backup)
        except OSError:
            pass
    tmp_out.replace(final_path)

    # 7) sidecar files
    srt_lines = []
    for i, c in enumerate(cues, 1):
        srt_lines += [str(i), f"{fmt_ts(c['s'])} --> {fmt_ts(c['e'])}", c["text"], ""]
    srt_path = out_dir / f"captions-{slug}.srt"
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8", newline="\r\n")

    if layout == "roundup":
        body, tags = build_roundup_caption(cards, spec, ov)
        link_slug = "roundup"
        short_display = pl.display_base()
        short_url = pl.site_url()
        card_links = [(str(cs.get("title") or c.get("title") or ""), cs.get("short_slug") or "", cs.get("short_link") or "") for c, cs in zip(cards, sub_specs)]
        card_line = f"{len(cards)}-deal roundup: " + "; ".join(f"{c.get('title')} ({c.get('source', '')})" for c in cards)
        anchor = ""
        short_slug_line = f"Short slug: roundup — per-deal slugs: " + ", ".join(s for _, s, _ in card_links if s)
        short_link_line = f"Short link: {short_display}  (hub: {short_url}; per-deal pages listed in CARDS — no UTM in displayed text)"
        overlay_line = f"Overlay: end card shows LINK IN BIO + {short_display} with per-deal links ({', '.join(s for _, s, _ in card_links if s)})"
    else:
        body, tags = build_caption(card, spec, ov)
        link_slug = spec["short_slug"]
        short_display = spec["short_link"]
        short_url = pl.short_url(link_slug)
        card_links = []
        card_line = f"{spec['title']} ({card.get('source', '')})"
        anchor = pl.card_anchor(card)
        short_slug_line = f'Short slug: {link_slug}  (override with --short-slug or "short_slug" in the queue JSON)'
        short_link_line = f"Short link: {short_display}  (page: {short_url} — tracking is handled on the page/redirect, no UTM in displayed text)"
        overlay_line = f"Overlay: end card already shows website in bio ({short_display})."
    campaign = f"{today.replace('-', '')}_{(slot or 'video')}"
    # Tracking lives on the short-link page and the platform entry redirects, never in displayed text.
    tracked_yt = f"{pl.site_url()}?utm_source=youtube&utm_medium=shorts&utm_campaign={campaign}{anchor}"
    tracked_ig = f"{pl.site_url()}?utm_source=instagram&utm_medium=reels&utm_campaign={campaign}{anchor}"
    bio_tiktok = pl.short_url("tiktok")
    bio_ig = pl.short_url("instagram")
    tiktok_note = (
        f"Video and end card point to the PlaySignal website linked in bio ({bio_tiktok}); "
        f"do not post a pinned comment."
    )
    first_line = body.splitlines()[0] if body else spec["title"]
    if layout == "roundup":
        yt_title = f"{spec['title']} #Shorts"
    else:
        yt_title = f"{spec['title']} — {spec.get('subline') or ''} #Shorts".replace("  ", " ").strip()
    if layout == "roundup":
        blocks = []
        for c, cs in zip(cards, sub_specs):
            slug_i = cs.get("short_slug") or ""
            lines = [f"## {cs.get('title') or c.get('title')} ({c.get('source', '')})"]
            if slug_i:
                lines.append(f"Link: {pl.short_display(slug_i)}  (page: {pl.short_url(slug_i)})")
            lines += [f"- {k.title()}: {v}" for k, v in fact_map(c).items()]
            blocks.append("\n".join(lines))
        facts_txt = "\n\n".join(blocks)
    else:
        facts_txt = "\n".join(f"- {k.title()}: {v}" for k, v in fact_map(card).items())
    layout_label = (cl.LAYOUTS.get(layout) or {}).get("label", "")
    format_line = f"{fmt} — {(cf.FORMATS.get(fmt) or {}).get('label', '')}"
    if format_note:
        format_line += f" ({format_note})"
    kit = f"""PLAYSIGNAL — VIDEO ({slot or 'manual'}) — {spec['date_label']}
Card: {card_line}
Format: {format_line}
Layout: {layout} — {layout_label}
Video: {final_path.name}  (1080x1920, {total:.2f}s, 30fps)
Voice: {voice} ({rate}, {pitch}) {voice_tag}
Extras: {srt_path.name}, frame-check-{slug}.png
{short_link_line}
{short_slug_line}

VOICEOVER SCRIPT
----------------
{script}

POST CAPTION (shared body)
--------------------------
{body}
{tags}

TIKTOK (@playsignal0)
---------------------
Caption: use POST CAPTION above.
CTA: Link in bio (spoken; no pinned comment).
{overlay_line}
Bio/story entry link: {bio_tiktok}  (redirect handles channel tracking)
Note: {tiktok_note}

YOUTUBE SHORTS
--------------
Title: {yt_title}  (trim to <=100 chars, keep #Shorts)
Description (short link MUST be line 1):
{short_url}
{first_line}
{tags} #Shorts
Pinned comment:
{short_url}
{first_line}
Tracked hub link (optional, for description footer): {tracked_yt}

INSTAGRAM REELS
---------------
Caption: use POST CAPTION above (feed captions are not clickable — don't say "link in bio" unless the bio link is live).
Bio link (profile): {bio_ig}
Story link sticker: {card_links[0][2] if card_links else short_url}  (sticker text: {card_links[0][2] if card_links else short_display})
Tracked link if needed: {tracked_ig}

FACTS
-----
{facts_txt or '- n/a'}

MUSIC
-----
{music_path.name if music_path else 'none'} (CC0 / public domain unless noted)

ON-THE-FLY EDIT
---------------
Edit ~/Videos/playsignal/queue/{today}-{slot or 'morning'}.json
then rerun: py make_video.py --auto --slot {slot or 'morning'} --force
or pass --hook / --script / --cta / --layout / --short-slug / --no-music / --override <file>.

POST-PUBLISH CHECKLIST
----------------------
[ ] Overlay / end card shows {short_display}
[ ] TikTok: posted (spoken CTA "Link in bio"; no pinned comment)
[ ] YouTube Shorts: description line 1 is {short_url} + pinned comment
[ ] Instagram: Reel posted + Story link sticker ({card_links[0][2] if card_links else short_display}); bio link set only if clickable
"""
    kit_path = out_dir / f"post-kit-{slug}.txt"
    kit_path.write_text(kit, encoding="utf-8")

    # 8) frame check sheet
    if layout == "roundup":
        chk_times = [round(x, 2) for x in (
            [1.0]
            + [min(r_end_start - 0.8, s + 0.9) for s in r_starts[1:]]
            + [(r_starts[-1] + r_end_start) / 2]
        )][:4] + [round(max(0.1, total - 1.0), 2)]
    elif layout == "stack":
        chk_times = [round(x, 2) for x in (1.1, intro + mid * 0.25, intro + mid * 0.55, intro + mid * 0.82, max(0.1, total - 1.0))]
    else:
        chk_times = [round(x, 2) for x in (1.1, total * 0.30, total * 0.55, total * 0.80, max(0.1, total - 1.0))]
    tiles = []
    for j, t in enumerate(chk_times):
        fp = work / f"_chk_{j}.png"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(t), "-i", str(final_path), "-frames:v", "1", str(fp)],
                       capture_output=True, timeout=60)
        if fp.exists():
            tiles.append(Image.open(fp).convert("RGB").resize((360, 640), Image.LANCZOS))
    if tiles:
        sheet = Image.new("RGB", (360 * len(tiles), 640), (10, 10, 10))
        for i, im in enumerate(tiles):
            sheet.paste(im, (i * 360, 0))
        sheet.save(out_dir / f"frame-check-{slug}.png")

    # 9) tracker
    if not args.no_track:
        tracker = [e for e in tracker if not (str(e.get("id")) == card_id and str(e.get("date")) == today and str(e.get("slot") or "") == (slot or ""))]
        entry = {
            "id": card_id, "title": spec["title"], "slot": slot or "manual", "date": today,
            "builtAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "video": str(final_path.name), "postKit": kit_path.name, "script": script,
            "voice": voice, "rate": rate, "pitch": pitch, "format": fmt, "layout": layout,
            "voiceTheme": voice_theme_id,
        }
        if layout == "roundup":
            entry["cardIds"] = [str(c.get("id") or "") for c in cards]
        tracker.append(entry)
        TRACKER.parent.mkdir(parents=True, exist_ok=True)
        TRACKER.write_text(json.dumps(tracker[-200:], indent=1, ensure_ascii=False), encoding="utf-8")

    print(f"[done] {final_path} ({final_path.stat().st_size / 1e6:.1f} MB, {total:.2f}s)")
    print(f"[kit] {kit_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
