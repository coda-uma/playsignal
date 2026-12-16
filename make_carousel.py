#!/usr/bin/env python3
"""Build a 3-slide 1080x1920 carousel + 1-line caption from a data.json card.

Usage:
    py make_carousel.py --out carousel
    py make_carousel.py --out carousel --index 1 --hook "FREE UNTIL THU 11 AM ET"

Needs Pillow. Outputs slide-1.png, slide-2.png, slide-3.png, caption.txt.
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
W, H = 1080, 1920
BG = (11, 17, 24)
BG2 = (18, 29, 41)
PANEL = (27, 40, 56)
INK = (255, 255, 255)
SOFT = (199, 213, 224)
ACCENT = (255, 109, 0)
ACCENT2 = (255, 154, 46)
AMBER = (255, 209, 102)
LIME = (182, 255, 59)
SITE_HOST = "coda-uma.github.io/playsignal"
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
    x, y = 64, 86
    dot = LIME if str(card.get("badgeTone", "")).lower() in ("lime", "green") else ACCENT
    d.ellipse([x, y + 10, x + 20, y + 30], fill=dot)
    fnt = load_font("impact.ttf", 46)
    tx = x + 34
    for ch in "PLAYSIGNAL":
        d.text((tx, y), ch, font=fnt, fill=INK)
        tx += fnt.getlength(ch) + 3
    badge = str(card.get("badge") or "").strip().upper()
    if badge and page is None:
        bf = load_font("bahnschrift.ttf", 32, bold=True)
        tw = bf.getlength(badge)
        x0, x1 = W - 64 - tw - 52, W - 64
        d.rounded_rectangle([x0, y + 2, x1, y + 60], radius=29, fill=dot)
        d.text(((x0 + x1) / 2, y + 31), badge, font=bf, fill=BG, anchor="mm")
    elif page:
        d.text((W - 64, y + 12), page, font=load_font("consolab.ttf", 32), fill=SOFT, anchor="ra")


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


def short_title(title: str, max_words: int = 4) -> str:
    """Compact a game title for a punchy hook (drop subtitles, keep roman numeral)."""
    head = re.split(r"\s*[:—]\s*|\s+-\s+", str(title or "").strip())[0]
    head = re.sub(r"\bGrand Theft Auto\s+(V|VI|IV)\b", r"GTA \1", head, flags=re.I)
    words = head.split()
    roman = re.compile(r"^(II|III|IV|V|VI|VII|VIII|IX|X)$", re.I)
    for i in range(len(words) - 1, 0, -1):
        if roman.match(words[i].rstrip(",.")):
            words = words[: i + 1]
            break
    else:
        words = words[:max_words]
    return " ".join(words).upper()


def build_hook(card: dict) -> str:
    cat = str(card.get("category") or "").lower()
    if cat == "free":
        return f"FREE UNTIL {deadline_display(card).upper()}"
    badge = str(card.get("badge") or "")
    if cat == "steam":
        m = re.search(r"(\d+)\s*%", badge.replace("−", "-"))
        name = short_title(card.get("title") or "")
        if m and name:
            return f"{name} {m.group(1)}% OFF NOW"
        if m:
            return f"{m.group(1)}% OFF RIGHT NOW"
    return badge.strip().upper() or "WORTH A LOOK"


def short_line(card: dict) -> str:
    eyebrow = str(card.get("eyebrow") or "").strip()
    if eyebrow:
        return " — ".join(p.strip() for p in eyebrow.split("·") if p.strip())
    why = str(card.get("why") or "").strip()
    return re.split(r"(?<=[.!?])\s", why)[0] if why else ""


def build_caption(card: dict) -> str:
    title = str(card.get("title") or "").strip()
    source = str(card.get("source") or "store").strip()
    brand = source.split()[0]
    cat = str(card.get("category") or "").lower()
    if cat == "free":
        sentence = f"{title} is free on {brand} until {deadline_display(card)}."
    elif cat == "steam":
        m = re.search(r"(\d+)\s*%", str(card.get("badge") or "").replace("−", "-"))
        if m:
            sentence = f"{title} is {m.group(1)}% off on {brand} right now."
        else:
            sentence = f"{title} is on sale on {brand} right now."
    else:
        sentence = f"{title} is worth a look on {brand} right now."

    words = re.findall(r"[A-Za-z0-9]+", title)
    title_tag = "#" + "".join(w[0].upper() + w[1:] for w in words[:3]) if words else "#Gaming"
    source_tag = "#" + "".join(w[0].upper() + w[1:] for w in re.findall(r"[A-Za-z0-9]+", source)[:2])
    third = {"free": "#FreeGames", "steam": "#SteamDeals", "streaming": "#Streaming"}.get(cat, "#GamingDeals")
    tags = []
    for tag in (title_tag, source_tag, third):
        if tag not in tags and len(tag) > 1:
            tags.append(tag)
    for pad in ("#Gaming", "#Deals"):
        if len(tags) >= 3:
            break
        if pad not in tags:
            tags.append(pad)
    return f"{sentence}\n{' '.join(tags[:3])}"


# ---- slides ----------------------------------------------------------------

def make_slide_1(card: dict, art: Image.Image | None, hook: str) -> Image.Image:
    if art is not None:
        canvas = cover(art, (W, H)).convert("RGBA")
        fade(canvas, (5, 8, 12), 0, 460, 170, 0)
        fade(canvas, (5, 8, 12), 520, H, 0, 248)
    else:
        canvas = fallback_art(W, H)
    draw_header(canvas, card)

    max_w = W - 128
    fnt, lines = fit_wrapped(hook, "impact.ttf", max_w, 3, 236, 96)
    line_h = int(fnt.size * 1.04)
    title_f = load_font("bahnschrift.ttf", 58, bold=True)
    title_lines = wrap_text(str(card.get("title") or ""), title_f, max_w)[:2]
    title_h = len(title_lines) * int(title_f.size * 1.25)
    gap = 46
    block_h = len(lines) * line_h
    y = max(700, 1650 - title_h - gap - block_h)

    d = ImageDraw.Draw(canvas)
    d.rectangle([64, y - 52, 64 + 130, y - 38], fill=ACCENT)
    for line in lines:
        shadow_text(canvas, (64, y), line, fnt, INK, offset=7)
        y += line_h
    y += gap
    d = ImageDraw.Draw(canvas)
    for line in title_lines:
        d.text((66, y), line, font=title_f, fill=SOFT)
        y += int(title_f.size * 1.25)

    d.text((64, H - 92), "1 / 3", font=load_font("consolab.ttf", 32), fill=(199, 213, 224, 200))
    swipe_f = load_font("consolab.ttf", 34)
    d.text((W - 64, H - 92), "SWIPE", font=swipe_f, fill=ACCENT2, anchor="ra")
    draw_arrow(d, W - 64 + 22, H - 92 + 20, 44, ACCENT2)
    return canvas.convert("RGB")


def make_slide_2(card: dict, art: Image.Image | None) -> Image.Image:
    canvas = Image.new("RGBA", (W, H), BG + (255,))
    art_h = 840
    if art is not None:
        canvas.paste(cover(art, (W, art_h), (0.5, 0.35)), (0, 0))
    else:
        canvas.alpha_composite(fallback_art(W, art_h), (0, 0))
    fade(canvas, (5, 8, 12), 0, 380, 170, 0)
    fade(canvas, BG, art_h - 320, art_h, 0, 255)
    draw_header(canvas, card)

    d = ImageDraw.Draw(canvas)
    y = art_h - 56
    eyebrow = " · ".join(str(card.get("eyebrow") or "").upper().split(" · ")).strip()
    if eyebrow:
        draw_tracked(d, (64, y), eyebrow, load_font("consolab.ttf", 30), ACCENT2, tracking=3)
        y += 62

    fnt, lines = fit_wrapped(str(card.get("title") or ""), "impact.ttf", W - 128, 2, 104, 64)
    for line in lines:
        d.text((64, y), line, font=fnt, fill=INK)
        y += int(fnt.size * 1.06)
    y += 34

    d.rectangle([64, y, 64 + 90, y + 8], fill=ACCENT)
    y += 34

    for label, value in facts(card):
        row_h = 132
        d.rounded_rectangle([64, y, W - 64, y + row_h], radius=24, fill=PANEL + (235,))
        d.rounded_rectangle([64, y, 78, y + row_h], radius=7, fill=ACCENT)
        d.text((104, y + 20), label.upper(), font=load_font("consolab.ttf", 27), fill=ACCENT2)
        vf = fit_single(value, "bahnschrift.ttf", W - 64 - 104 - 36, 56, 34, bold=True)
        d.text((104, y + 60), value, font=vf, fill=INK)
        y += row_h + 20

    line = short_line(card)
    if line:
        y += 22
        lf, llines = fit_wrapped(line, "bahnschrift.ttf", W - 128, 2, 50, 34)
        for ll in llines:
            d.text((64, y), ll, font=lf, fill=AMBER)
            y += int(lf.size * 1.3)

    d.text((W - 64, H - 92), "2 / 3", font=load_font("consolab.ttf", 32), fill=(199, 213, 224, 200), anchor="ra")
    return canvas.convert("RGB")


def make_slide_3(card: dict) -> Image.Image:
    grad = Image.new("RGB", (1, H))
    grad.putdata([tuple(int(BG2[c] + (BG[c] - BG2[c]) * i / (H - 1)) for c in range(3)) for i in range(H)])
    canvas = grad.resize((W, H)).convert("RGBA")
    glow(canvas, (W // 2, int(H * 0.5)), 560, ACCENT, 62)
    glow(canvas, (int(W * 0.12), int(H * 0.16)), 300, ACCENT2, 34)
    draw_header(canvas, card, page="3 / 3")

    d = ImageDraw.Draw(canvas)
    cx = W // 2
    draw_tracked(d, (cx, 640), "FULL DETAILS ON", load_font("bahnschrift.ttf", 58, bold=True), SOFT, tracking=8, center=True)

    name_f = load_font("impact.ttf", 190)
    while name_f.getlength("PLAYSIGNAL") > W - 120 and name_f.size > 90:
        name_f = load_font("impact.ttf", name_f.size - 6)
    shadow_text(canvas, (cx - name_f.getlength("PLAYSIGNAL") / 2, 730), "PLAYSIGNAL", name_f, ACCENT, offset=8)
    d = ImageDraw.Draw(canvas)
    d.rectangle([cx - 90, 980, cx + 90, 990], fill=ACCENT2)

    cta = "LINK IN BIO"
    cf = load_font("impact.ttf", 74)
    tw = cf.getlength(cta)
    pill_w, pill_h = int(tw + 150), 132
    x0, y0 = cx - pill_w // 2, 1110
    d.rounded_rectangle([x0, y0, x0 + pill_w, y0 + pill_h], radius=pill_h // 2, fill=INK)
    d.text((x0 + 56, y0 + pill_h / 2 - 2), cta, font=cf, fill=BG, anchor="lm")
    draw_arrow(d, x0 + 56 + int(tw) + 18, y0 + pill_h // 2, 46, ACCENT)

    d.text((cx, y0 + pill_h + 62), SITE_HOST, font=load_font("consolab.ttf", 32), fill=SOFT, anchor="ma")
    d.text((cx, y0 + pill_h + 118), "Free drops · Steam deals · Streaming picks", font=load_font("bahnschrift.ttf", 34), fill=(199, 213, 224, 170), anchor="ma")

    title = str(card.get("title") or "").strip()
    d.text((cx, 1638), title, font=fit_single(title, "bahnschrift.ttf", W - 140, 44, 28, bold=True), fill=INK, anchor="ma")
    meta = " · ".join(p for p in (str(card.get("source") or "").upper(), str(card.get("badge") or "").upper()) if p)
    if meta:
        draw_tracked(d, (cx, 1708), meta, load_font("consolab.ttf", 26), ACCENT2, tracking=3, center=True)
    return canvas.convert("RGB")


def main() -> int:
    ap = argparse.ArgumentParser(description="Build a 3-slide PlaySignal carousel from data.json.")
    ap.add_argument("--data", default=str(ROOT / "data.json"), help="path to data.json")
    ap.add_argument("--index", type=int, default=0, help="card index in signals (default 0 = top card)")
    ap.add_argument("--out", default="carousel", help="output directory")
    ap.add_argument("--hook", default="", help="override slide 1 hook")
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

    hook = args.hook.strip() or build_hook(card)
    art = fetch_art(card.get("image"))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    slides = [make_slide_1(card, art, hook), make_slide_2(card, art), make_slide_3(card)]
    for i, img in enumerate(slides, 1):
        img.save(out / f"slide-{i}.png", "PNG", optimize=True)
    caption = build_caption(card)
    (out / "caption.txt").write_text(caption + "\n", encoding="utf-8")

    print(f"Card: {card['title']} ({card.get('source', '')})")
    print(f"Hook: {hook}")
    print(f"Caption:\n{caption}")
    print(f"Wrote 3 slides + caption.txt to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
