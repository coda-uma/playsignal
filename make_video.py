#!/usr/bin/env python3
"""PlaySignal autonomous short-video builder (1080x1920, 30fps, UMA voice).

Builds a branded storefront card -> captioned visual scenes -> end card video
from a data.json card, with optional trailer clips, CC0 music and editable
overrides.

Quick use:
    py make_video.py --auto --slot midday
    py make_video.py --id steam-996580 --hook "SPYRO 90% OFF" --script "..."
    py make_video.py --auto --slot morning --override my_edit.json --force

Record your own voiceover (any audio file ffmpeg can read: wav, m4a, mp3):
    py make_video.py --id steam-1174180 --voice-file path/to/take.m4a --script "exact words you read" --force
Pass --voice-words words.json if you have word timings (same shape as vo.json).
Otherwise captions align with local faster-whisper when available (install it in
the active Python or set PLAYSIGNAL_WHISPER_PYTHON / PLAYSIGNAL_WHISPER_DIR),
and fall back to estimated timing with a warning. No TTS is called when
--voice-file (or queue field "voice_file") is set.

On-the-fly edits: create/edit the slot queue file
    ~/Videos/playsignal/queue/YYYY-MM-DD-<slot>.json
then rerun the same command with --force. Any field can be overridden:
cardId, title, script, hook, pill, subline, cta, caption, hashtags, voice,
rate, pitch, music, music_volume, trailer, clip_starts, out_name, date_label,
badge_label, headline, headline_left, headline_right, voice_file, voice_words.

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
ASSETS = Path.home() / "Videos" / "playsignal"
AUDIO_DIR = Path(os.environ.get("PLAYSIGNAL_AUDIO_DIR") or ASSETS)
QUEUE_DIR = ASSETS / "queue"
TRAILERS = ASSETS / "trailers"
MUSIC_DIR = AUDIO_DIR / "music" / "tracks"
SFX_DIR = AUDIO_DIR / "sfx"
AUDIO_MANIFEST = AUDIO_DIR / "audio-library.json"
SFX_ROLES = ("whoosh", "tap", "chime", "click")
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
VOICE = "en-US-AvaMultilingualNeural"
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
                day = parts[0].split(",")[0].strip()
                if day.lower() in ("today", "tomorrow", "tonight"):
                    return f"{day} · {parts[1].strip()}"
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
    v = str(value or "").strip()
    v = v.replace("·", " at ")
    v = re.sub(r"\bET\b", "Eastern", v)
    v = re.sub(r"\bAM\b", "a.m.", v)
    v = re.sub(r"\bPM\b", "p.m.", v)

    def rep(m):
        w = m.group(0)
        return SPOKEN_MAP.get(w.lower(), w)

    return re.sub(r"\b[A-Za-z]{3}\b", rep, v)


def brand_name(card: dict) -> str:
    source = str(card.get("source") or "").strip()
    if source.lower().startswith("epic"):
        return "Epic Games Store"
    return source or "the store"


def clean_why(card: dict) -> str:
    why = str(card.get("why") or "").strip()
    why = re.sub(r"\s+(Ends|Unlocks|Starts|Claim by|Premieres)\s+[^.]+\.?\s*$", "", why, flags=re.I).strip()
    why = why.replace("SpyroT", "Spyro").replace("Spyro™", "Spyro")
    return re.sub(r"\s+", " ", why)


def default_script(card: dict) -> str:
    cat = str(card.get("category") or "").lower()
    title = str(card.get("title") or "").strip()
    fm = fact_map(card)
    pct = re.search(r"(\d+)\s*%", str(card.get("badge") or "").replace("−", "-"))
    if cat == "steam":
        price = fm.get("price", "")
        parts = [p.strip() for p in price.replace("was", "|was").split("|")]
        now = parts[0].replace("$", "") if parts else ""
        was = parts[1].replace("$", "").replace("was", "").strip() if len(parts) > 1 else ""
        disc = f"{pct.group(1)} percent off" if pct else "on sale"
        deadline = spoken_dt(fm.get("ends") or card.get("deadline") or "")
        why = clean_why(card)
        why = re.sub(r"^[^.]*is\s+\d+%?\s*off on Steam[^.]*\.\s*", "", why, flags=re.I)
        extra = f" {why}" if why and len(why) < 260 else ""
        money = f"just {now} dollars" if now else "a lower price"
        old = f" down from {was} dollars" if was else ""
        return (f"{title} is {disc} on Steam right now — {money}{old}.{extra} "
                f"This deal ends {deadline}. Link's in the pinned comment.")
    if cat == "free":
        why = clean_why(card)
        deadline = spoken_dt(fm.get("claim by") or card.get("deadline") or "")
        if str(card.get("badge") or "").upper() == "NEXT UP":
            return f"{why} Link's in the pinned comment."
        return (f"{title} is free right now on {brand_name(card)}. Claim it before {deadline} "
                f"and it is yours to keep forever. Link's in the pinned comment.")
    if cat == "streaming":
        why = clean_why(card)
        when = str(card.get("badge") or "").strip().lower()
        when = "today" if when == "today" else when
        return f"{title} is on {brand_name(card)} {when}. {why} Link's in the pinned comment."
    why = clean_why(card) or str(card.get("eyebrow") or title)
    return f"{why} Link's in the pinned comment."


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
        price = fm.get("price", "")
        parts = [p.strip() for p in price.split("·")]
        now = parts[0] if parts else ""
        was = parts[1] if len(parts) > 1 else ""
        return (was.upper(), now, "ON STEAM")
    if cat == "free":
        if str(card.get("badge") or "").upper() == "NEXT UP":
            return ("", "$0", "MYSTERY GAME")
        return ("", "$0", "FREE")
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


def make_voice(text: str, mp3: Path, words_json: Path, voice: str, rate: str, pitch: str) -> list[dict]:
    async def run():
        await asyncio.wait_for(_tts(text, mp3, words_json, voice, rate, pitch), timeout=90)
    asyncio.run(run())
    if not mp3.exists() or mp3.stat().st_size < 2000:
        raise RuntimeError("empty voiceover audio")
    return json.loads(words_json.read_text(encoding="utf-8"))


# ------------------------------------------------- recorded voice support ---
_WHISPER_SNIPPET = (
    "import json, os, sys\n"
    "from faster_whisper import WhisperModel\n"
    "audio = sys.argv[1]\n"
    "kw = {'device': 'cpu', 'compute_type': 'int8'}\n"
    "model_dir = (os.environ.get('PLAYSIGNAL_WHISPER_DIR') or '').strip()\n"
    "if model_dir:\n"
    "    kw['download_root'] = model_dir\n"
    "model = WhisperModel(os.environ.get('PLAYSIGNAL_WHISPER_MODEL') or 'base.en', **kw)\n"
    "segments, _ = model.transcribe(audio, word_timestamps=True)\n"
    "out = []\n"
    "for seg in segments:\n"
    "    for w in (seg.words or []):\n"
    "        text = (w.word or '').strip()\n"
    "        if text:\n"
    "            out.append({'w': text, 's': round(float(w.start), 2), 'e': round(float(w.end), 2)})\n"
    "print('WORDS_JSON=' + json.dumps(out))\n"
)


def transcribe_words(audio_path: Path) -> list[dict] | None:
    """Word-level caption timings for a recorded take. Returns None if unavailable."""
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception:
        WhisperModel = None  # noqa: N806
    if WhisperModel is not None:
        try:
            kw = {"device": "cpu", "compute_type": "int8"}
            model_dir = (os.environ.get("PLAYSIGNAL_WHISPER_DIR") or "").strip()
            if model_dir:
                kw["download_root"] = model_dir
            model = WhisperModel(os.environ.get("PLAYSIGNAL_WHISPER_MODEL") or "base.en", **kw)
            segments, _ = model.transcribe(str(audio_path), word_timestamps=True)
            words = []
            for seg in segments:
                for w in (seg.words or []):
                    text = (w.word or "").strip()
                    if text:
                        words.append({"w": text, "s": round(float(w.start), 2), "e": round(float(w.end), 2)})
            return words or None
        except Exception as exc:
            print(f"[voice] Whisper alignment failed ({type(exc).__name__}); trying fallback")
    helper = (os.environ.get("PLAYSIGNAL_WHISPER_PYTHON") or "").strip()
    if helper and Path(helper).exists():
        try:
            r = subprocess.run([helper, "-c", _WHISPER_SNIPPET, str(audio_path)], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=240)
            for line in reversed((r.stdout or "").splitlines()):
                if line.startswith("WORDS_JSON="):
                    words = json.loads(line[len("WORDS_JSON="):])
                    if words:
                        return words
        except Exception as exc:
            print(f"[voice] external Whisper alignment failed ({type(exc).__name__})")
    return None


def estimate_words(text: str, duration: float) -> list[dict]:
    """Proportional caption timings used only when real alignment is unavailable."""
    tokens = [t for t in re.split(r"\s+", re.sub(r"\s+", " ", str(text or "")).strip()) if t]
    if not tokens or duration <= 0:
        return []
    weights = [max(1, len(re.sub(r"[^A-Za-z0-9]", "", tok)) + 1) for tok in tokens]
    total_w = float(sum(weights))
    t, words = 0.0, []
    for tok, weight in zip(tokens, weights):
        span = duration * weight / total_w
        words.append({"w": tok, "s": round(t, 2), "e": round(t + span * 0.94, 2)})
        t += span
    return words


def prepare_recorded_voice(src: Path, work: Path, script: str, words_path: str = "") -> tuple[list[dict], str]:
    """Normalize a recorded take to work/vo.mp3 and return (words, timing_source)."""
    if not src.exists() or src.stat().st_size < 1024:
        raise RuntimeError(f"recorded voice file missing or too small: {src.name}")
    mp3 = work / "vo.mp3"
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "48000",
         "-c:a", "libmp3lame", "-b:a", "192k", str(mp3)],
        capture_output=True, text=True, timeout=180,
    )
    if r.returncode != 0 or not mp3.exists() or mp3.stat().st_size < 2000:
        raise RuntimeError("could not decode recorded voice file")
    dur = probe_duration(mp3)
    if dur < 1.0:
        raise RuntimeError("recorded voice file is shorter than 1 second")
    words, source = None, "estimated"
    if words_path:
        wp = Path(words_path)
        if wp.exists():
            try:
                loaded = json.loads(wp.read_text(encoding="utf-8"))
                if isinstance(loaded, list) and loaded and all(isinstance(w, dict) and w.get("w") for w in loaded):
                    words, source = loaded, "voice-words-json"
                else:
                    print(f"[voice] {wp.name} has no usable word timings; ignoring")
            except Exception as exc:
                print(f"[voice] could not read {wp.name} ({type(exc).__name__}); ignoring")
    if not words:
        found = transcribe_words(mp3)
        if found:
            words, source = found, "whisper"
    if not words:
        words, source = estimate_words(script, dur), "estimated"
    # Warn if the aligned word count is far from the script word count.
    script_tokens = re.findall(r"[A-Za-z0-9]+", script)
    if source != "estimated" and script_tokens:
        got = sum(len(re.findall(r"[A-Za-z0-9]+", str(w["w"]))) for w in words)
        if abs(got - len(script_tokens)) > max(3, int(len(script_tokens) * 0.22)):
            print(f"[voice] warn: transcript has {got} words but the script has {len(script_tokens)}; caption timing may not match")
    return words, source


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    return float(out.decode().strip())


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


# --------------------------------------------------------------- captions ----
def build_cues(words: list[dict], total: float) -> list[dict]:
    cues, cur = [], []
    for w in words:
        cur.append(w)
        joined = " ".join(x["w"] for x in cur)
        punct = any(ch in cur[-1]["w"] for ch in ".!?,;:")
        if len(cur) >= 2 or punct:
            cues.append({"text": joined, "s": cur[0]["s"] + LEAD - 0.03, "e": cur[-1]["e"] + LEAD + 0.06})
            cur = []
    if cur:
        cues.append({"text": " ".join(x["w"] for x in cur), "s": cur[0]["s"] + LEAD - 0.03, "e": cur[-1]["e"] + LEAD + 0.06})
    for i, c in enumerate(cues):
        c["s"] = round(max(0.0, c["s"]), 2)
        c["e"] = round(min(total, c["e"]), 2)
        if i + 1 < len(cues) and c["e"] > cues[i + 1]["s"] - 0.04:
            c["e"] = round(max(c["s"] + 0.12, cues[i + 1]["s"] - 0.04), 2)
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
def apply_overrides(card: dict, ov: dict) -> tuple[dict, dict]:
    c = dict(card)
    for k in ("title", "source", "badge", "eyebrow", "deadline"):
        if ov.get(k):
            c[k] = ov[k]
    fm = fact_map(card)
    pct = re.search(r"(\d+)\s*%", str(c.get("badge") or "").replace("−", "-"))
    dl = deadline_display(card)
    today = dt.datetime.now().strftime("%b %d, %Y").upper()
    left, main, right = default_headline(card)
    if pct:
        now = fm.get("price", "").split("·")[0].strip()
        main = now or main
    link_slug = pl.resolve_slug(card, str(ov.get("short_slug") or ov.get("slug") or ""))
    spec = {
        "title": ov.get("title") or str(card.get("title") or ""),
        "pill": ov.get("pill") or default_pill(card),
        "badge_label": ov.get("badge_label") or default_badge(card),
        "subline": ov.get("subline") or default_subline(card),
        "headline_left": ov.get("headline_left", left),
        "headline_main": ov.get("headline", main),
        "headline_right": ov.get("headline_right", right),
        "cta": ov.get("cta") or "LINK IN PINNED COMMENT",
        "short_slug": link_slug,
        "short_link": pl.short_display(link_slug),
        "date_label": ov.get("date_label") or today,
        "end_sub": ov.get("end_sub") or (
            f"{str(card.get('source') or '').strip()} · {dl}" if card.get("source") else dl
        ),
        "hook": ov.get("hook") or str(card.get("title") or "").upper(),
        "script": ov.get("script") or pitch_script(card),
    }
    return c, spec


def pitch_script(card: dict) -> str:
    """Prefer the card's human-voice Quick Pitch beats for the voiceover script."""
    pitch = card.get("pitch") if isinstance(card.get("pitch"), dict) else {}
    beats = [str(pitch.get(key) or "").strip() for key in ("hook", "context", "payoff", "cta")]
    if all(beats):
        return " ".join(beats)
    return default_script(card)


# ------------------------------------------------------- music + SFX library --
def load_audio_manifest() -> dict:
    try:
        raw = json.loads(AUDIO_MANIFEST.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {"music": dict(raw.get("music") or {}), "sfx": dict(raw.get("sfx") or {})}
    except Exception:
        pass
    return {"music": {}, "sfx": {}}


def audio_credit(manifest: dict, kind: str, filename: str) -> str:
    meta = (manifest.get(kind) or {}).get(filename) or {}
    if not meta:
        return "license not recorded (register with: py audio_tools.py add ...)"
    if str(meta.get("attribution") or "").strip():
        return str(meta["attribution"]).strip()
    bits = [str(meta.get("title") or filename)]
    if meta.get("artist"):
        bits.append(f"by {meta['artist']}")
    tail = " / ".join(str(x) for x in (meta.get("source"), meta.get("license")) if x)
    if meta.get("source_url"):
        tail = (tail + " " if tail else "") + str(meta["source_url"])
    return " ".join(bits) + (f" ({tail})" if tail else "")


def pick_sfx(role: str, seed: str = "") -> Path | None:
    """Deterministically choose an SFX file whose stem starts with the role prefix."""
    if not SFX_DIR.exists():
        return None
    files = sorted(p for p in SFX_DIR.iterdir()
                   if p.is_file() and p.suffix.lower() in {".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac"}
                   and (p.stem.lower() == role.lower() or p.stem.lower().startswith(role.lower() + "_")))
    if not files:
        return None
    return files[sum(ord(ch) for ch in seed) % len(files)]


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
    return body, tags


# --------------------------------------------------------------- selection ---
def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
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
    ap.add_argument("--cta", default="")
    ap.add_argument("--music", default="")
    ap.add_argument("--no-music", action="store_true")
    ap.add_argument("--no-sfx", action="store_true", help="disable automatic sound effects")
    ap.add_argument("--voice", default="")
    ap.add_argument("--voice-file", default="", help="path to a recorded voiceover audio file (skips TTS)")
    ap.add_argument("--voice-words", default="", help="optional JSON word timings for the recorded voice file")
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
    for key, val in (("hook", args.hook), ("script", args.script), ("cta", args.cta), ("music", args.music),
                     ("voice", args.voice), ("voice_file", args.voice_file), ("voice_words", args.voice_words),
                     ("rate", args.rate), ("trailer", args.trailer), ("out_name", args.out_name),
                     ("short_slug", args.short_slug)):
        if val:
            ov[key] = val
    if args.no_music:
        ov["music"] = None
    if args.no_sfx:
        ov["sfx"] = False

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
    ccard, spec = apply_overrides(card, ov)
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
    print(f"[card] {card_id} | {ccard.get('category')} | {spec['title']} | slot={slot or 'manual'}")

    # 1) art
    art = fetch_image(ccard.get("image"), work / "art.jpg")
    art.save(work / "art.png")

    # 2) voiceover (recorded take when --voice-file / "voice_file" is set, else TTS)
    voice = ov.get("voice") or VOICE
    rate = ov.get("rate") or "+15%"
    pitch = ov.get("pitch") or "-4Hz"
    script = re.sub(r"\s+", " ", spec["script"]).strip()
    voice_file = str(ov.get("voice_file") or "").strip()
    voice_source = "tts"
    if voice_file:
        vp = Path(voice_file)
        if not vp.is_absolute():
            vp = ASSETS / vp
        try:
            words, timing_source = prepare_recorded_voice(vp, work, script, str(ov.get("voice_words") or ""))
        except Exception as exc:
            print(f"[voice] recorded file failed ({type(exc).__name__}: {exc}); aborting without touching existing output.")
            return 1
        voice_source = f"recorded ({vp.name}, captions: {timing_source})"
        if timing_source == "estimated":
            print("[voice] WARN: caption timing is estimated from script length; check captions-*.srt or pass --voice-words")
        print(f"[voice] using recorded voice: {vp.name} [{timing_source}]")
    else:
        try:
            words = make_voice(script, work / "vo.mp3", work / "vo.json", voice, rate, pitch)
        except Exception as exc:
            print(f"[voice] failed ({type(exc).__name__}: {exc}); aborting without touching existing output.")
            return 1
    vo_dur = probe_duration(work / "vo.mp3")
    total = round(LEAD + vo_dur + TAIL, 2)
    intro = round(max(2.8, min(4.4, total * 0.20)), 2)
    end_dur = round(max(2.6, min(3.6, total * 0.16)), 2)
    mid = round(total - intro - end_dur, 2)
    if mid < 3.0:
        intro, end_dur = 2.8, 2.6
        mid = round(total - intro - end_dur, 2)
    print(f"[timing] vo={vo_dur:.2f}s total={total:.2f}s intro={intro} mid={mid} end={end_dur}")

    # 3) graphics
    make_storecard(ccard, art, spec, work / "storecard.png")
    make_endcard(ccard, art, spec, work / "endcard.png")
    make_midart(ccard, art, spec, work / "midart.png")

    # 4) captions
    cues = build_cues(words, total)
    min_t, max_t = intro + 0.05, total - end_dur - 0.05
    shown = []
    for i, c in enumerate(cues):
        s, e = max(c["s"], min_t), min(c["e"], max_t)
        if e - s < 0.18:
            continue
        shown.append({"text": c["text"].upper(), "s": round(s, 2), "e": round(e, 2)})

    trailer_path = None
    clip_starts = ov.get("clip_starts") or []
    if ov.get("trailer"):
        tp = Path(str(ov["trailer"]))
        if not tp.is_absolute():
            tp = ASSETS / tp
        if tp.exists():
            trailer_path = tp
        else:
            print(f"[trailer] missing {tp}; using art motion")

    has_trailer = trailer_path is not None and len(clip_starts) > 0
    cap_y = 640 if has_trailer else 1170
    dt_filters = []
    for i, c in enumerate(shown):
        txt = c["text"]
        size = fit_size("impact.ttf", txt, 720, 166)
        tf = work / f"cap_{i}.txt"
        tf.write_text(txt, encoding="utf-8")
        dt_filters.append(
            f"drawtext=fontfile=impact.ttf:textfile={tf.name}:expansion=none:"
            f"fontsize={size}:fontcolor=white:borderw=10:bordercolor=black:shadowx=5:shadowy=5:shadowcolor=black@0.45:"
            f"x=490-text_w/2:y={cap_y}-text_h/2:enable='between(t,{c['s']},{c['e']})'"
        )

    # 5) filter graph
    fc = []
    fc.append(f"[0:v]fps=30,trim=duration={intro},setpts=PTS-STARTPTS,format=yuv420p,setsar=1[s0]")
    mids = []
    if has_trailer:
        n = len(clip_starts)
        shot = round(mid / n, 3)
        durs = [shot] * (n - 1) + [round(mid - shot * (n - 1), 3)]
        fc.append(f"[1:v]split={n}" + "".join(f"[t{i}]" for i in range(n)))
        for i in range(n):
            fc.append(
                f"[t{i}]trim=start={float(clip_starts[i]):.3f}:duration={durs[i]:.3f},setpts=PTS-STARTPTS,fps=30,"
                f"crop=ih*9/16:ih:(iw-ih*9/16)/2:0,scale=1080:1920:flags=lanczos,unsharp=5:5:0.6:5:5:0.0,setsar=1,format=yuv420p[g{i}]"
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
    if dt_filters:
        fc.append("[cat]" + ",".join(dt_filters) + "[v]")
    else:
        fc.append("[cat]null[v]")

    # audio
    manifest = load_audio_manifest()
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
    vol = float(ov.get("music_volume", 0.12))

    # SFX cues follow visible actions only: card lands, scene move, end card lands.
    sfx_volume = float(ov.get("sfx_volume", 0.30))
    sfx_on = ov.get("sfx", True) is not False and not args.no_sfx
    sfx_cues: list[dict] = []
    if sfx_on and sfx_volume > 0:
        plan = [
            ("tap", 0.18, sfx_volume * 0.75),
            ("whoosh", intro, sfx_volume),
            ("chime", min(total - 0.2, intro + mid), sfx_volume * 1.05),
        ]
        for role, at, cue_vol in plan:
            path = pick_sfx(role, f"{card_id}:{slug}")
            if path is None:
                continue
            sfx_cues.append({"role": role, "path": path, "t": round(max(0.0, at), 2), "volume": round(cue_vol, 3)})
    for cue in sfx_cues:
        print(f"[sfx] {cue['role']}: {cue['path'].name} @ {cue['t']:.2f}s vol={cue['volume']}")

    fc.append(f"[3:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,adelay={int(LEAD * 1000)}:all=1,apad,atrim=0:{total},asetpts=PTS-STARTPTS,loudnorm=I=-15:TP=-1.5:LRA=13,aresample=48000[vo]")
    next_input = 4
    if music_path:
        music_index = next_input
        next_input += 1
        fade_out = max(0.0, total - 1.4)
        fc.append(
            f"[{music_index}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,aloop=loop=-1:size=2147483647,atrim=0:{total},"
            f"asetpts=PTS-STARTPTS,loudnorm=I=-20:TP=-2:LRA=11,volume={vol},afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out:.2f}:d=1.4[m]"
        )
    sfx_labels = []
    for j, cue in enumerate(sfx_cues):
        idx = next_input
        next_input += 1
        cue["index"] = idx
        delay_ms = int(round(cue["t"] * 1000))
        fc.append(
            f"[{idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,atrim=0:1.5,asetpts=PTS-STARTPTS,"
            f"volume={cue['volume']},adelay={delay_ms}:all=1,apad,atrim=0:{total}[s{j}]"
        )
        sfx_labels.append(f"[s{j}]")
    mix_labels = ["[vo]"] + (["[m]"] if music_path else []) + sfx_labels
    if len(mix_labels) > 1:
        fc.append("".join(mix_labels) + f"amix=inputs={len(mix_labels)}:normalize=0:duration=first,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,alimiter=limit=0.89[a]")
    else:
        fc.append("[vo]alimiter=limit=0.89[a]")
    graph = work / "filter.txt"
    graph.write_text(";\n".join(fc), encoding="utf-8")

    # 6) ffmpeg inputs
    cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-t", str(intro + 0.5), "-r", "30", "-i", str(work / "storecard.png")]
    if has_trailer:
        cmd += ["-i", str(trailer_path)]
    else:
        cmd += ["-loop", "1", "-t", str(mid + 0.5), "-r", "30", "-i", str(work / "midart.png")]
    cmd += ["-loop", "1", "-t", str(end_dur + 0.5), "-r", "30", "-i", str(work / "endcard.png"), "-i", str(work / "vo.mp3")]
    if music_path:
        cmd += ["-i", str(music_path)]
    for cue in sfx_cues:
        cmd += ["-i", str(cue["path"])]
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
    try:
        tmp_out.replace(final_path)
    except OSError:
        # Work dir and output dir can sit on different volumes (e.g. custom --out-dir).
        shutil.copy2(tmp_out, final_path)
        try:
            tmp_out.unlink()
        except OSError:
            pass

    # 7) sidecar files
    srt_lines = []
    for i, c in enumerate(cues, 1):
        srt_lines += [str(i), f"{fmt_ts(c['s'])} --> {fmt_ts(c['e'])}", c["text"], ""]
    srt_path = out_dir / f"captions-{slug}.srt"
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8", newline="\r\n")

    body, tags = build_caption(card, spec, ov)
    link_slug = spec["short_slug"]
    short_display = spec["short_link"]
    short_url = pl.short_url(link_slug)
    campaign = f"{today.replace('-', '')}_{(slot or 'video')}"
    anchor = pl.card_anchor(card)
    # Tracking lives on the short-link page and the platform entry redirects, never in displayed text.
    tracked_yt = f"{pl.site_url()}?utm_source=youtube&utm_medium=shorts&utm_campaign={campaign}{anchor}"
    tracked_ig = f"{pl.site_url()}?utm_source=instagram&utm_medium=reels&utm_campaign={campaign}{anchor}"
    bio_tiktok = pl.short_url("tiktok")
    bio_ig = pl.short_url("instagram")
    tiktok_bio_live = (os.environ.get("PLAYSIGNAL_TIKTOK_BIO_ACTIVE") or "").strip() == "1"
    if tiktok_bio_live:
        tiktok_note = f"Website-in-bio is live: {bio_tiktok} — pinned comment still carries {short_display}."
    else:
        tiktok_note = "Website-in-bio is not clickable at 0 followers (web Edit profile has no Website field; the URL in bio is plain text): do NOT say 'link in bio' or promise a clickable comment link. Pin the comment below; the end card shows the short link."
    first_line = body.splitlines()[0] if body else spec["title"]
    yt_title = f"{spec['title']} — {spec.get('subline') or ''} #Shorts".replace("  ", " ").strip()
    facts_txt = "\n".join(f"- {k.title()}: {v}" for k, v in fact_map(card).items())
    music_credit = audio_credit(manifest, "music", music_path.name) if music_path else "No music track used."
    if sfx_cues:
        sfx_lines = "\n".join(
            f"- {cue['role']}: {cue['path'].name} @ {cue['t']:.2f}s (vol {cue['volume']}) | {audio_credit(manifest, 'sfx', cue['path'].name)}"
            for cue in sfx_cues
        )
    else:
        sfx_lines = "- none (add files to sfx/ named whoosh_*, tap_*, chime_*, click_* or run audio_tools.py)"
    kit = f"""PLAYSIGNAL — VIDEO ({slot or 'manual'}) — {spec['date_label']}
Card: {spec['title']} ({card.get('source', '')})
Video: {final_path.name}  (1080x1920, {total:.2f}s, 30fps)
Extras: {srt_path.name}, frame-check-{slug}.png
Short link: {short_display}  (page: {short_url} — tracking is handled on the page/redirect, no UTM in displayed text)
Short slug: {link_slug}  (override with --short-slug or "short_slug" in the queue JSON)

VOICEOVER SCRIPT
----------------
{script}
Voice source: {voice_source}

POST CAPTION (shared body)
--------------------------
{body}
{tags}

TIKTOK (@playsignal0)
---------------------
Caption: use POST CAPTION above.
Pinned comment (paste as first comment, then pin):
{first_line}
{short_display}
Overlay: end card already shows {short_display}.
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
Story link sticker: {short_url}  (sticker text: {short_display})
Tracked link if needed: {tracked_ig}

FACTS
-----
{facts_txt or '- n/a'}

MUSIC
-----
{music_path.name if music_path else 'none'}
{music_credit}

SFX
---
{sfx_lines}
Full library credits: {AUDIO_DIR / 'AUDIO_CREDITS.md'}

ON-THE-FLY EDIT
---------------
Edit ~/Videos/playsignal/queue/{today}-{slot or 'morning'}.json
then rerun: py make_video.py --auto --slot {slot or 'morning'} --force
or pass --hook / --script / --cta / --short-slug / --voice-file <recording> / --no-music / --no-sfx / --override <file>.

POST-PUBLISH CHECKLIST
----------------------
[ ] Overlay / end card shows {short_display}
[ ] TikTok: posted + pinned comment added with short link
[ ] YouTube Shorts: description line 1 is {short_url} + pinned comment
[ ] Instagram: Reel posted + Story link sticker ({short_display}); bio link set only if clickable
"""
    kit_path = out_dir / f"post-kit-{slug}.txt"
    kit_path.write_text(kit, encoding="utf-8")

    # 8) frame check sheet
    chk_times = [round(x, 2) for x in (1.1, intro + mid * 0.25, intro + mid * 0.55, intro + mid * 0.82, max(0.1, total - 1.0))]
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
        tracker.append({
            "id": card_id, "title": spec["title"], "slot": slot or "manual", "date": today,
            "builtAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "video": str(final_path.name), "postKit": kit_path.name, "script": script,
        })
        TRACKER.parent.mkdir(parents=True, exist_ok=True)
        TRACKER.write_text(json.dumps(tracker[-200:], indent=1, ensure_ascii=False), encoding="utf-8")

    print(f"[done] {final_path} ({final_path.stat().st_size / 1e6:.1f} MB, {total:.2f}s)")
    print(f"[kit] {kit_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
