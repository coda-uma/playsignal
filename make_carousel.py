#!/usr/bin/env python3
"""Build a 3-slide 1080x1920 carousel + 1-line caption from a data.json card.

Usage:
    py make_carousel.py --out carousel
    py make_carousel.py --out carousel --index 1 --hook "FREE UNTIL THU 11 AM ET"

Needs Pillow. Outputs slide-1.png, slide-2.png, slide-3.png, caption.txt, and
contrast.txt (measured text contrast). Before rendering, the selected card runs
through content_check.py: expired cards and unverifiable numbers block the build
unless --ignore-check is passed for a private draft. Layout stays inside the
phone-safe text zone and adds a scrim to any text block under 4.5:1 contrast.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
except ImportError:
    sys.exit("Pillow is required: py -m pip install --user pillow")

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import content_check as cc
import playsignal_links as pl

W, H = 1080, 1920
# Phone-safe text zone for 1080x1920 social posts: keeps copy clear of the
# top status area, the right-hand action rail, and the bottom caption/UI area.
SAFE_X0, SAFE_X1 = 90, 940
SAFE_TOP, SAFE_BOTTOM = 130, 1600
CONTRAST_MIN = 4.5
CONTRAST_REPORT: list[dict] = []
BG = (11, 17, 24)
BG2 = (18, 29, 41)
PANEL = (27, 40, 56)
INK = (255, 255, 255)
SOFT = (199, 213, 224)
ACCENT = (255, 109, 0)
ACCENT2 = (255, 154, 46)
AMBER = (255, 209, 102)
LIME = (182, 255, 59)
FONT_DIR = Path(os.environ.get("WINDIR", "")) / "Fonts"


def load_font(name: str, size: int, bold: bool = False):
    path = FONT_DIR / name
    try:
        f = ImageFont.truetype(str(path), size)
        if bold:
            try:
                f.set_variation_by_name("Bold")
            except Exception:
                pass
        return f
    except OSError:
        return ImageFont.load_default(size=size)


def fade(canvas: Image.Image, color, y0: int, y1: int, a0: int, a1: int) -> None:
    """Overlay a vertical alpha gradient between y0 and y1."""
    y0, y1 = max(0, y0), min(canvas.height, y1)
    if y1 <= y0:
        return
    band = y1 - y0
    mask = Image.new("L", (1, band))
    mask.putdata([int(a0 + (a1 - a0) * i / max(1, band - 1)) for i in range(band)])
    mask = mask.resize((canvas.width, band))
    layer = Image.new("RGBA", (canvas.width, band), tuple(color[:3]) + (255,))
    layer.putalpha(mask)
    canvas.alpha_composite(layer, (0, y0))


def glow(canvas: Image.Image, center, radius: int, color, strength: int) -> None:
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    cx, cy = center
    ImageDraw.Draw(layer).ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=tuple(color) + (strength,))
    canvas.alpha_composite(layer.filter(ImageFilter.GaussianBlur(radius * 0.55)))


# ---- contrast measurement + legibility scrim -------------------------------

def _srgb_to_linear(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _rel_luminance(rgb) -> float:
    r, g, b = (c / 255.0 for c in rgb[:3])
    return 0.2126 * _srgb_to_linear(r) + 0.7152 * _srgb_to_linear(g) + 0.0722 * _srgb_to_linear(b)


def contrast_ratio(fg, bg) -> float:
    a, b = _rel_luminance(fg), _rel_luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def _box_bg_luminance(canvas: Image.Image, box, pct: float = 0.95) -> float:
    """95th-percentile background brightness inside box (worst-case busy art)."""
    x0, y0, x1, y1 = (int(v) for v in box)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(canvas.width, x1), min(canvas.height, y1)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    hist = canvas.crop((x0, y0, x1, y1)).convert("L").histogram()
    target = sum(hist) * pct
    acc = 0
    for level, count in enumerate(hist):
        acc += count
        if acc >= target:
            return _srgb_to_linear(level / 255.0)
    return 1.0


def _worst_ratio(canvas: Image.Image, box, colors) -> tuple[float, str]:
    bg = _box_bg_luminance(canvas, box)
    worst, weakest = 999.0, ""
    for rgb, name in colors:
        fg = _rel_luminance(rgb)
        hi, lo = max(fg, bg), min(fg, bg)
        ratio = (hi + 0.05) / (lo + 0.05)
        if ratio < worst:
            worst, weakest = ratio, name
    return worst, weakest


def _scrim(canvas: Image.Image, box, alpha: float) -> None:
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(
        [int(v) for v in box], radius=28, fill=(5, 8, 12, int(alpha * 255))
    )
    canvas.alpha_composite(layer)


def ensure_contrast(canvas: Image.Image, box, colors, label: str, min_ratio: float = CONTRAST_MIN) -> dict:
    """Measure the real pixels behind a text block; add a dark scrim until legible."""
    ratio, weakest = _worst_ratio(canvas, box, colors)
    scrim = 0.0
    while ratio < min_ratio and scrim < 0.8:
        scrim += 0.1
        _scrim(canvas, box, scrim)
        ratio, weakest = _worst_ratio(canvas, box, colors)
    entry = {"label": label, "ratio": round(ratio, 2), "min": min_ratio, "scrim": round(scrim, 2),
             "pass": ratio >= min_ratio, "weakest": weakest}
    CONTRAST_REPORT.append(entry)
    return entry


def record_contrast(canvas: Image.Image, box, colors, label: str, min_ratio: float = CONTRAST_MIN) -> dict:
    ratio, weakest = _worst_ratio(canvas, box, colors)
    entry = {"label": label, "ratio": round(ratio, 2), "min": min_ratio, "scrim": 0.0,
             "pass": ratio >= min_ratio, "weakest": weakest}
    CONTRAST_REPORT.append(entry)
    return entry


def fallback_art(w: int, h: int) -> Image.Image:
    grad = Image.new("RGB", (1, h))
    grad.putdata([tuple(int((32, 52, 72)[c] + ((11, 17, 24)[c] - (32, 52, 72)[c]) * i / (h - 1)) for c in range(3)) for i in range(h)])
    canvas = grad.resize((w, h)).convert("RGBA")
    glow(canvas, (int(w * 0.72), int(h * 0.32)), int(w * 0.42), ACCENT, 80)
    glow(canvas, (int(w * 0.18), int(h * 0.78)), int(w * 0.35), ACCENT2, 35)
    return canvas


def fetch_art(url: str | None) -> Image.Image | None:
    if not url or not re.match(r"^https?://", str(url)):
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; PlaysignalCarousel/1.0)"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            ctype = (resp.headers.get_content_type() or "").lower()
            if getattr(resp, "status", 200) != 200 or not ctype.startswith("image/"):
                raise ValueError("unexpected response")
            raw = resp.read(10_000_000)
        if len(raw) < 1024:
            raise ValueError("empty response")
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            art = im.convert("RGB")
        if art.width < 64 or art.height < 64:
            raise ValueError("image too small")
        return art
    except Exception as exc:
        print(f"Art download failed ({type(exc).__name__}); using gradient fallback.")
        return None


def cover(art: Image.Image, size, focus=(0.5, 0.4)) -> Image.Image:
    return ImageOps.fit(art, size, Image.Resampling.LANCZOS, centering=focus)


def wrap_text(text: str, fnt, max_width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if fnt.getlength(trial) <= max_width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def fit_wrapped(text: str, name: str, max_width: int, max_lines: int, hi: int, lo: int) -> tuple:
    size = hi
    while size > lo:
        fnt = load_font(name, size)
        lines = wrap_text(text, fnt, max_width)
        if len(lines) <= max_lines and all(fnt.getlength(line) <= max_width for line in lines):
            return fnt, lines
        size -= 4
    fnt = load_font(name, lo)
    return fnt, wrap_text(text, fnt, max_width)[:max_lines]


def fit_single(text: str, name: str, max_width: int, hi: int, lo: int, bold: bool = False):
    size = hi
    while size > lo:
        fnt = load_font(name, size, bold=bold)
        if fnt.getlength(text) <= max_width:
            return fnt
        size -= 2
    return load_font(name, lo, bold=bold)


def tracked_width(text: str, fnt, tracking: int) -> float:
    return sum(fnt.getlength(ch) for ch in text) + tracking * max(0, len(text) - 1)


def draw_tracked(draw: ImageDraw.ImageDraw, xy, text: str, fnt, fill, tracking: int = 4, center: bool = False) -> None:
    x, y = xy
    if center:
        x -= tracked_width(text, fnt, tracking) / 2
    for ch in text:
        draw.text((x, y), ch, font=fnt, fill=fill)
        x += fnt.getlength(ch) + tracking


def shadow_text(canvas: Image.Image, xy, text: str, fnt, fill, offset: int = 6) -> None:
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((xy[0] + offset, xy[1] + offset), text, font=fnt, fill=(0, 0, 0, 190))
    canvas.alpha_composite(layer.filter(ImageFilter.GaussianBlur(offset * 0.9)))
    ImageDraw.Draw(canvas).text(xy, text, font=fnt, fill=fill)


def draw_arrow(draw: ImageDraw.ImageDraw, x: int, y: int, size: int, color) -> None:
    h = size * 0.5
    w = size * 0.14
    draw.line([(x, y), (x + h, y)], fill=color, width=max(4, int(w)))
    draw.polygon([(x + h, y - size * 0.34), (x + size, y), (x + h, y + size * 0.34)], fill=color)


def draw_header(canvas: Image.Image, card: dict, page: str | None = None) -> None:
    d = ImageDraw.Draw(canvas)
    x, y = SAFE_X0, 150
    dot = LIME if str(card.get("badgeTone", "")).lower() in ("lime", "green") else ACCENT
    d.ellipse([x, y + 10, x + 20, y + 30], fill=dot)
    fnt = load_font("impact.ttf", 46)
    tx = x + 34
    for ch in "PLAYSIGNAL":
        d.text((tx, y), ch, font=fnt, fill=INK)
        tx += fnt.getlength(ch) + 3
    badge = str(card.get("badge") or "").strip().replace("−", "-").replace("–", "-").upper()
    if badge and page is None:
        bf = load_font("bahnschrift.ttf", 32, bold=True)
        tw = min(bf.getlength(badge), SAFE_X1 - SAFE_X0 - 260)
        while bf.getlength(badge) > tw and bf.size > 20:
            bf = load_font("bahnschrift.ttf", bf.size - 2, bold=True)
        tw = bf.getlength(badge)
        x0, x1 = SAFE_X1 - tw - 52, SAFE_X1
        d.rounded_rectangle([x0, y + 2, x1, y + 60], radius=29, fill=dot)
        d.text(((x0 + x1) / 2, y + 31), badge, font=bf, fill=BG, anchor="mm")
    elif page:
        d.text((SAFE_X1, y + 12), page, font=load_font("consolab.ttf", 32), fill=SOFT, anchor="ra")


# ---- card copy helpers -----------------------------------------------------

def facts(card: dict) -> list[tuple[str, str]]:
    out = []
    for item in card.get("facts") or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            out.append((str(item[0]), str(item[1])))
    return out[:3]


def deadline_display(card: dict) -> str:
    for label, value in facts(card):
        if label.strip().lower() in ("claim by", "ends", "expires", "deadline"):
            parts = [p.strip() for p in value.split("·") if p.strip()]
            if len(parts) == 2:
                day = parts[0].split(",")[0].strip()
                return f"{day} {parts[1].strip()}"
    dl = str(card.get("deadline") or "").replace("Ends ", "").replace("·", " ").strip()
    return dl or "soon"


def short_title(title: str, max_words: int = 4, split_colon: bool = True) -> str:
    """Compact a title for a punchy hook (drop subtitle/season tags, keep roman numeral)."""
    head = re.split(r"\s*[·•]\s*", str(title or "").strip())[0]
    if split_colon:
        head = re.split(r"\s*[:—]\s*|\s+-\s+", head)[0]
    else:
        head = re.sub(r"\s+[-—]\s+S\d+.*$", "", head)
    head = re.sub(r"\bGrand Theft Auto\s+(V|VI|IV)\b", r"GTA \1", head, flags=re.I)
    words = head.split()
    roman = re.compile(r"^(II|III|IV|V|VI|VII|VIII|IX|X)$", re.I)
    for i in range(len(words) - 1, 0, -1):
        if roman.match(words[i].rstrip(",.")):
            words = words[: i + 1]
            break
    else:
        words = words[:max_words]
    return " ".join(words).upper().rstrip(":")


def fact_map(card: dict) -> dict:
    return {label.strip().lower(): value.strip() for label, value in facts(card)}


def build_hook(card: dict) -> str:
    """Slide-1 hook must pass the first-3-seconds gate: name the subject and carry
    a concrete stake (free, % off, price, rank, date, or the specific twist)."""
    cat = str(card.get("category") or "").lower()
    title = str(card.get("title") or "")
    badge = str(card.get("badge") or "").strip()
    badge_up = badge.upper()
    if cat == "free":
        name = short_title(title)
        if not name:
            return "FREE GAME ALERT"
        if badge_up == "NEXT UP":
            return f"{name} UNLOCKS {deadline_display(card).upper()}"
        return f"{name} IS FREE"
    if cat == "steam":
        m = re.search(r"(\d+)\s*%", badge.replace("−", "-"))
        name = short_title(title)
        if m and name:
            return f"{name} {m.group(1)}% OFF"
        if m:
            return f"{m.group(1)}% OFF RIGHT NOW"
        if name:
            return f"{name} ON SALE"
    if cat == "streaming":
        name = short_title(title, max_words=6, split_colon=False)
        brand = str(card.get("source") or "").strip().upper()
        if name and badge_up.startswith("#") and brand:
            return f"{name} IS {badge_up} ON {brand}"
        if name and badge_up == "TODAY":
            return f"{name} STREAMS TODAY"
        if name and re.match(r"^[A-Z]{3} \d{1,2}$", badge_up):
            return f"{name} STREAMS {badge_up}"
        if name:
            return name
    if cat == "patches":
        pitch_hook = str((card.get("pitch") or {}).get("hook") or "").strip().rstrip(".!?")
        if pitch_hook and len(pitch_hook) <= 72:
            return pitch_hook.upper()
        line = short_line(card).rstrip(".!? ")
        if line and len(line) <= 78:
            return line.upper()
        name = short_title(title, max_words=5)
        if name:
            return f"{name}: {badge_up or 'NEW UPDATE'}"
    return badge_up or "WORTH A LOOK"


def build_subline(card: dict) -> str:
    """Second-line detail under the slide-1 hook (deadline, price, or where/when)."""
    cat = str(card.get("category") or "").lower()
    fm = fact_map(card)
    badge_up = str(card.get("badge") or "").strip().upper()
    if cat == "free":
        if badge_up == "NEXT UP":
            window = fm.get("window", "").upper()
            return f"FREE · {window}" if window else f"FREE UNTIL {deadline_display(card).upper()}"
        return f"FREE UNTIL {deadline_display(card).upper()}"
    if cat == "steam":
        price = fm.get("price", "").split("·")[0].strip()
        ends = deadline_display(card).upper()
        parts = [p for p in (price, f"ENDS {ends}" if ends else "") if p]
        return "  ·  ".join(parts)
    if cat == "streaming":
        badge = badge_up
        brand = str(card.get("source") or "").strip().upper()
        if badge and brand:
            return f"{badge} ON {brand}"
    eyebrow = str(card.get("eyebrow") or "").strip()
    return eyebrow.upper() if eyebrow else ""


def short_line(card: dict) -> str:
    why = str(card.get("why") or "").strip()
    if why:
        return re.split(r"(?<=[.!?])\s", why)[0]
    eyebrow = str(card.get("eyebrow") or "").strip()
    if eyebrow:
        return " - ".join(p.strip() for p in eyebrow.split("·") if p.strip())
    return ""


SOURCE_TAGS = {
    "epic games store": "#EpicGames",
    "steam": "#Steam",
    "peacock": "#Peacock",
    "hulu": "#Hulu",
    "disney+": "#DisneyPlus",
    "apple tv": "#AppleTV",
}

CATEGORY_TAGS = {
    "free": ("#FreeGames", "#FreeGame", "#EpicFreeGames", "#PCGaming"),
    "steam": ("#SteamDeals", "#SteamSale", "#PCGaming", "#GamingDeals"),
    "streaming": ("#Streaming", "#TVShows", "#Movies", "#WhatToWatch"),
    "patches": ("#PatchNotes", "#GamingNews", "#Gaming"),
}


def build_caption(card: dict, short_link: str = "") -> str:
    title = str(card.get("title") or "").strip()
    source = str(card.get("source") or "store").strip()
    brand = source.split()[0]
    cat = str(card.get("category") or "").lower()
    fm = fact_map(card)
    ends = deadline_display(card)

    if cat == "free":
        sentence = f"{title} is FREE on {brand} until {ends} — claim it once and it's yours to keep. 🎮"
    elif cat == "steam":
        pct = re.search(r"(\d+)\s*%", str(card.get("badge") or "").replace("−", "-"))
        price = ", ".join(p.strip() for p in fm.get("price", "").split("·") if p.strip())
        deal = f"{pct.group(1)}% off" if pct else "on sale"
        sentence = f"{title} is {deal} on Steam right now — {price}. Ends {ends}. 🎮" if price else f"{title} is {deal} on Steam right now. Ends {ends}. 🎮"
    else:
        why = str(card.get("why") or "").strip()
        if why:
            sentence = why if why[-1] in ".!?" else why + "."
        else:
            sentence = f"{title} is worth a look on {brand} right now."

    tag_title = re.split(r"\s*[·•]\s*", title)[0]
    stop = {"the", "of", "a", "an", "in", "on", "to", "for"}
    words = [w for w in re.findall(r"[A-Za-z0-9]+", tag_title) if w.lower() not in stop][:4]
    title_tag = "#" + "".join(w[0].upper() + w[1:] for w in words) if words else "#Gaming"
    source_tag = SOURCE_TAGS.get(source.lower()) or ("#" + "".join(w[0].upper() + w[1:] for w in re.findall(r"[A-Za-z0-9]+", source)[:2]))
    tags = []
    for tag in (title_tag, source_tag, *CATEGORY_TAGS.get(cat, ("#GamingDeals", "#Gaming"))):
        if tag not in tags and len(tag) > 2 and len(tags) < 6:
            tags.append(tag)
    link_line = f"{short_link}\n" if short_link else ""
    return f"{sentence}\n{link_line}{' '.join(tags)}"


# ---- slides ----------------------------------------------------------------

def make_slide_1(card: dict, art: Image.Image | None, hook: str) -> Image.Image:
    if art is not None:
        canvas = cover(art, (W, H)).convert("RGBA")
        fade(canvas, (5, 8, 12), 0, 460, 170, 0)
        fade(canvas, (5, 8, 12), 460, H, 0, 248)
    else:
        canvas = fallback_art(W, H)
    draw_header(canvas, card)

    x0 = SAFE_X0
    max_w = SAFE_X1 - SAFE_X0
    fnt, lines = fit_wrapped(hook, "impact.ttf", max_w, 3, 236, 96)
    line_h = int(fnt.size * 1.04)
    title_f = load_font("bahnschrift.ttf", 58, bold=True)
    title_lines = wrap_text(str(card.get("title") or ""), title_f, max_w)[:2]
    title_h = len(title_lines) * int(title_f.size * 1.25)
    sub = build_subline(card)
    sub_f = load_font("bahnschrift.ttf", 46, bold=True)
    sub_h = int(sub_f.size * 1.5) if sub else 0
    gap = 46
    block_h = len(lines) * line_h
    top_limit = SAFE_TOP + 110
    y = max(top_limit, SAFE_BOTTOM - title_h - gap - block_h - sub_h - (10 if sub else 0))
    bottom = y + block_h + gap + title_h + (10 + sub_h if sub else 0)

    # Measure the pixels behind the whole hook/title/sub block and scrim if needed.
    ensure_contrast(
        canvas,
        (x0 - 28, y - 70, SAFE_X1 + 24, min(H - 8, bottom + 18)),
        [(INK, "INK"), (SOFT, "SOFT"), (AMBER, "AMBER")],
        "slide-1 hook block",
    )

    d = ImageDraw.Draw(canvas)
    d.rectangle([x0, y - 52, x0 + 130, y - 38], fill=ACCENT)
    for line in lines:
        shadow_text(canvas, (x0, y), line, fnt, INK, offset=7)
        y += line_h
    y += gap
    d = ImageDraw.Draw(canvas)
    for line in title_lines:
        d.text((x0, y), line, font=title_f, fill=SOFT)
        y += int(title_f.size * 1.25)
    if sub:
        y += 10
        d.text((x0, y), sub, font=sub_f, fill=AMBER)

    footer_y = SAFE_BOTTOM - 40
    d.text((SAFE_X0, footer_y), "1 / 3", font=load_font("consolab.ttf", 32), fill=(199, 213, 224, 200))
    swipe_f = load_font("consolab.ttf", 34)
    arrow_x = SAFE_X1 - 44
    d.text((arrow_x - 16, footer_y), "SWIPE", font=swipe_f, fill=ACCENT2, anchor="ra")
    draw_arrow(d, arrow_x, footer_y + 20, 44, ACCENT2)
    return canvas.convert("RGB")


def make_slide_2(card: dict, art: Image.Image | None) -> Image.Image:
    canvas = Image.new("RGBA", (W, H), BG + (255,))
    art_h = 720
    if art is not None:
        canvas.paste(cover(art, (W, art_h), (0.5, 0.35)), (0, 0))
    else:
        canvas.alpha_composite(fallback_art(W, art_h), (0, 0))
    fade(canvas, (5, 8, 12), 0, 380, 170, 0)
    fade(canvas, BG, art_h - 280, art_h, 0, 255)
    draw_header(canvas, card)

    eyebrow = " · ".join(str(card.get("eyebrow") or "").upper().split(" · ")).strip()
    fnt, lines = fit_wrapped(str(card.get("title") or ""), "impact.ttf", SAFE_X1 - SAFE_X0, 2, 92, 60)
    title_step = int(fnt.size * 1.06)
    y = art_h - 44
    block_bottom = y + (56 if eyebrow else 0) + len(lines) * title_step + 10
    ensure_contrast(
        canvas,
        (SAFE_X0 - 26, y - 22, SAFE_X1 + 26, min(H - 8, block_bottom)),
        [(ACCENT2, "ACCENT2"), (INK, "INK")],
        "slide-2 title block",
    )

    d = ImageDraw.Draw(canvas)
    if eyebrow:
        draw_tracked(d, (SAFE_X0, y), eyebrow, load_font("consolab.ttf", 30), ACCENT2, tracking=3)
        y += 56

    for line in lines:
        d.text((SAFE_X0, y), line, font=fnt, fill=INK)
        y += title_step
    y += 30

    d.rectangle([SAFE_X0, y, SAFE_X0 + 90, y + 8], fill=ACCENT)
    y += 30

    row_h, row_gap = 124, 16
    CONTRAST_REPORT.append({
        "label": "slide-2 fact panels",
        "ratio": round(min(contrast_ratio(INK, PANEL), contrast_ratio(ACCENT2, PANEL)), 2),
        "min": CONTRAST_MIN, "scrim": 0.0,
        "pass": min(contrast_ratio(INK, PANEL), contrast_ratio(ACCENT2, PANEL)) >= CONTRAST_MIN,
        "weakest": "ACCENT2" if contrast_ratio(ACCENT2, PANEL) < contrast_ratio(INK, PANEL) else "INK",
    })
    for label, value in facts(card):
        d.rounded_rectangle([SAFE_X0, y, SAFE_X1, y + row_h], radius=24, fill=PANEL + (235,))
        d.rounded_rectangle([SAFE_X0, y, SAFE_X0 + 14, y + row_h], radius=7, fill=ACCENT)
        d.text((SAFE_X0 + 38, y + 14), label.upper(), font=load_font("consolab.ttf", 26), fill=ACCENT2)
        vf = fit_single(value, "bahnschrift.ttf", SAFE_X1 - (SAFE_X0 + 38) - 24, 52, 32, bold=True)
        d.text((SAFE_X0 + 38, y + 50), value, font=vf, fill=INK)
        y += row_h + row_gap

    line = short_line(card)
    if line:
        y += 12
        lf, llines = fit_wrapped(line, "bahnschrift.ttf", SAFE_X1 - SAFE_X0, 2, 44, 30)
        for ll in llines:
            d.text((SAFE_X0, y), ll, font=lf, fill=AMBER)
            y += int(lf.size * 1.3)
    if y > SAFE_BOTTOM + 4:
        print(f"[layout] warn: slide-2 content ends at y={y}, past safe zone {SAFE_BOTTOM}")

    footer_y = SAFE_BOTTOM - 40
    d.text((SAFE_X1, footer_y), "2 / 3", font=load_font("consolab.ttf", 32), fill=(199, 213, 224, 200), anchor="ra")
    return canvas.convert("RGB")


def make_slide_3(card: dict, cta: str = "FOLLOW FOR DAILY DEALS", short_link: str = "") -> Image.Image:
    grad = Image.new("RGB", (1, H))
    grad.putdata([tuple(int(BG2[c] + (BG[c] - BG2[c]) * i / (H - 1)) for c in range(3)) for i in range(H)])
    canvas = grad.resize((W, H)).convert("RGBA")
    glow(canvas, (W // 2, int(H * 0.5)), 560, ACCENT, 62)
    glow(canvas, (int(W * 0.12), int(H * 0.16)), 300, ACCENT2, 34)
    draw_header(canvas, card, page="3 / 3")

    d = ImageDraw.Draw(canvas)
    cx = W // 2
    draw_tracked(d, (cx, 590), "FULL DETAILS ON", load_font("bahnschrift.ttf", 58, bold=True), SOFT, tracking=8, center=True)

    name_f = load_font("impact.ttf", 190)
    while name_f.getlength("PLAYSIGNAL") > SAFE_X1 - SAFE_X0 and name_f.size > 90:
        name_f = load_font("impact.ttf", name_f.size - 6)
    shadow_text(canvas, (cx - name_f.getlength("PLAYSIGNAL") / 2, 680), "PLAYSIGNAL", name_f, ACCENT, offset=8)
    d = ImageDraw.Draw(canvas)
    d.rectangle([cx - 90, 930, cx + 90, 940], fill=ACCENT2)

    cta = cta.strip().upper() or "FOLLOW FOR DAILY DEALS"
    cf = load_font("impact.ttf", 74)
    while cf.getlength(cta) + 150 > SAFE_X1 - SAFE_X0 and cf.size > 36:
        cf = load_font("impact.ttf", cf.size - 2)
    tw = cf.getlength(cta)
    pill_w, pill_h = int(tw + 150), 132
    x0, y0 = cx - pill_w // 2, 1060
    d.rounded_rectangle([x0, y0, x0 + pill_w, y0 + pill_h], radius=pill_h // 2, fill=INK)
    d.text((x0 + 56, y0 + pill_h / 2 - 2), cta, font=cf, fill=BG, anchor="lm")
    draw_arrow(d, x0 + 56 + int(tw) + 18, y0 + pill_h // 2, 46, ACCENT)
    record_contrast(canvas, (x0 + 8, y0 + 8, x0 + pill_w - 8, y0 + pill_h - 8), [(BG, "BG on pill")], "slide-3 CTA pill")

    display_link = short_link or pl.short_display(pl.resolve_slug(card))
    link_y = y0 + pill_h + 52
    lf = fit_single(display_link, "consolab.ttf", SAFE_X1 - SAFE_X0, 40, 24)
    record_contrast(canvas, (SAFE_X0, link_y, SAFE_X1, link_y + 52), [(INK, "INK")], "slide-3 short link")
    d.text((cx, link_y), display_link, font=lf, fill=INK, anchor="ma")
    tagline_y = link_y + 62
    record_contrast(canvas, (SAFE_X0, tagline_y, SAFE_X1, tagline_y + 46), [(SOFT, "SOFT")], "slide-3 tagline")
    d.text((cx, tagline_y), "Free drops · Steam deals · Streaming picks", font=load_font("bahnschrift.ttf", 34), fill=(199, 213, 224), anchor="ma")

    title_y = 1450
    title = str(card.get("title") or "").strip()
    title_f = fit_single(title, "bahnschrift.ttf", SAFE_X1 - SAFE_X0, 44, 28, bold=True)
    record_contrast(canvas, (SAFE_X0, title_y, SAFE_X1, title_y + 54), [(INK, "INK")], "slide-3 title")
    d.text((cx, title_y), title, font=title_f, fill=INK, anchor="ma")
    meta = " · ".join(p for p in (str(card.get("source") or "").upper(), str(card.get("badge") or "").upper()) if p)
    meta_y = 1516
    if meta:
        record_contrast(canvas, (SAFE_X0, meta_y, SAFE_X1, meta_y + 36), [(ACCENT2, "ACCENT2")], "slide-3 meta")
        draw_tracked(d, (cx, meta_y), meta, load_font("consolab.ttf", 26), ACCENT2, tracking=3, center=True)
    return canvas.convert("RGB")


def main() -> int:
    ap = argparse.ArgumentParser(description="Build a 3-slide PlaySignal carousel from data.json.")
    ap.add_argument("--data", default=str(ROOT / "data.json"), help="path to data.json")
    ap.add_argument("--index", type=int, default=0, help="card index in signals (default 0 = top card)")
    ap.add_argument("--out", default="carousel", help="output directory")
    ap.add_argument("--hook", default="", help="override slide 1 hook")
    ap.add_argument("--cta", default="", help="override slide 3 call-to-action pill text")
    ap.add_argument("--short-slug", default="", help="override short-link slug (e.g. spyro)")
    ap.add_argument("--ignore-check", action="store_true", help="build a private draft even if the short-form checklist fails")
    args = ap.parse_args()

    try:
        data = json.loads(Path(args.data).read_text(encoding="utf-8"))
        signals = data["signals"]
        card = signals[args.index]
        if not isinstance(card, dict) or not card.get("title"):
            raise ValueError("card missing title")
    except Exception as exc:
        print(f"Could not read card from data file ({type(exc).__name__}); aborting.")
        return 1

    # Short-form checklist gate: block expired cards, unverifiable numbers, and
    # broken scripts before a single pixel is rendered.
    issues = cc.check_card(card)
    override = args.hook.strip()
    if override:
        if not cc.names_subject(override, card.get("title") or ""):
            issues["warnings"].append("hook override does not clearly name the game/show")
        if not cc.STAKE_RE.search(override):
            issues["warnings"].append("hook override has no concrete stake")
        for phrase in cc.VAGUE_PHRASES:
            if phrase in override.lower():
                issues["warnings"].append(f"hook override uses vague teaser phrase: '{phrase}'")
        if "—" in override:
            issues["errors"].append("hook override contains an em dash")
    for item in issues["warnings"]:
        print(f"[check] warn: {item}")
    if issues["errors"]:
        for item in issues["errors"]:
            print(f"[check] FAIL: {item}")
        if not args.ignore_check:
            print("[check] Blocked by short-form checklist. Fix the card or pass --ignore-check for a private draft.")
            return 2
        print("[check] --ignore-check set: building despite failures (do not post as-is).")

    hook = args.hook.strip() or build_hook(card)
    art = fetch_art(card.get("image"))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    link_slug = pl.resolve_slug(card, args.short_slug)
    short_link = pl.short_display(link_slug)
    CONTRAST_REPORT.clear()
    slides = [make_slide_1(card, art, hook), make_slide_2(card, art), make_slide_3(card, args.cta, short_link)]
    for i, img in enumerate(slides, 1):
        img.save(out / f"slide-{i}.png", "PNG", optimize=True)
    caption = build_caption(card, short_link)
    (out / "caption.txt").write_text(caption + "\n", encoding="utf-8")

    report_lines = []
    for entry in CONTRAST_REPORT:
        status = "PASS" if entry["pass"] else "FAIL"
        line = (f"{status} {entry['label']}: {entry['ratio']}:1 (min {entry['min']}, scrim {entry['scrim']}, "
                f"weakest {entry['weakest']})")
        report_lines.append(line)
        print(f"[contrast] {line}")
    if report_lines:
        (out / "contrast.txt").write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    contrast_failed = [e for e in CONTRAST_REPORT if not e["pass"]]

    print(f"Card: {card['title']} ({card.get('source', '')})")
    print(f"Hook: {hook}")
    print(f"Short link: {short_link}  (page: {pl.short_url(link_slug)})")
    print(f"Caption:\n{caption}")
    print(f"Wrote 3 slides + caption.txt to {out}")
    if contrast_failed:
        print(f"[contrast] {len(contrast_failed)} text block(s) failed contrast after max scrim; review before posting.")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
