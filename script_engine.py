"""PlaySignal script engine: facts-first templates + optional LLM 'why' line.

Rules locked in the script-catalogue session (see SCRIPT_CATALOGUE.md):
  1. Cold open on the deal: title + discount/free/where in the first sentence.
  2. Hybrid copy: templates own every hard fact (title, %, deadline, CTA); an optional
     DeepSeek call writes ONE short human 'why' line grounded in the card's own copy.
     No API key / call fails / output fails validation -> fall back to the card's own
     cleaned 'why' so a video always builds.
  3. One punch max per script, zero when it doesn't fit (streaming/low-key gets none).
  4. Hard runtime caps: single 12-16s total, roundup 20-24s total (vo estimate + ~1s).

The module is standalone: make_video.py hands in a small helpers dict (fact_map,
spoken_dt, brand_name, clean_why, short_why, roundup_why, punch) so there is no
circular import and the templates can be tested offline.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CACHE_PATH = ROOT / ".script-cache.json"

# Spoken-length estimator is calibrated on ~10.9 chars/s (Ana +12%) + pauses.
SINGLE_MAX_VO_SECONDS = 15.0    # + ~1.0s lead/tail => ~16s total
ROUNDUP_MAX_VO_SECONDS = 22.9   # + ~1.0s lead/tail => ~24.0s total
SINGLE_WHY_MAX_WORDS = 12
ROUNDUP_WHY_MAX_WORDS = 8
LLM_TIMEOUT = 15
PROMPT_VERSION = "why-v1"

VALID_FORMATS = (
    "deal_alert", "hot_take", "this_is_your_sign", "price_check",
    "my_pick", "last_chance", "would_you",
)

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can", "do", "does",
    "for", "from", "had", "has", "have", "he", "her", "his", "in", "into", "is", "it",
    "its", "just", "me", "more", "my", "no", "not", "of", "on", "one", "or", "our",
    "out", "she", "so", "that", "the", "their", "them", "then", "there", "these", "they",
    "this", "to", "up", "was", "we", "were", "what", "when", "where", "which", "who",
    "will", "with", "you", "your",
}

_DANGLING = {
    "a", "an", "and", "at", "by", "for", "from", "in", "into", "of", "on", "or", "the",
    "to", "with", "across", "as", "that", "where", "while", "but", "is", "are", "was",
    "were", "be", "been", "featuring", "set", "based", "starring", "following",
    "centered", "centers", "follows", "features", "brings", "takes", "sees", "sits", "has",
}

PROFANITY_RE = re.compile(r"\b(fuck\w*|shit\w*|hell|damn\w*|bitch\w*|asshole\w*)\b", re.I)
PRICE_RE = re.compile(r"\$\s*\d|\b\d+(?:\.\d{1,2})?\s*dollars?\b", re.I)
BANNED_PHRASES = (
    "get ready", "don't miss out", "dont miss out", "hurry", "act fast", "unleash",
    "elevate", "game-changer", "game changer", "welcome back", "let's dive in",
    "dive in", "limited time only", "buy now",
)
FILLER_WORDS_RE = re.compile(
    r"\b(exciting|thrilling|amazing|incredible|stunning|ultimate|immersive|"
    r"breathtaking|unforgettable|heart-pounding|heart-stopping|action-packed|"
    r"critically acclaimed|must-play|must-watch|dive into|prepare to)\b", re.I,
)


# --------------------------------------------------------------- basics ------
def estimate_seconds(text: str) -> float:
    """Cheap spoken-length estimate (~10.9 chars/s plus small pauses)."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if not t:
        return 0.0
    pauses = 0.07 * len(re.findall(r"[,;:]", t)) + 0.16 * len(re.findall(r"[.!?]", t))
    return len(t) / 10.9 + pauses


def _join(*parts: str) -> str:
    return " ".join(str(p).strip() for p in parts if p and str(p).strip())


def _spoken_title(title: str) -> str:
    t = re.sub(r"[™®©]", "", str(title or ""))
    t = re.sub(r"\s*[·•]\s*", ", ", t)
    return re.sub(r"\s+", " ", t).strip(" ,")


def _word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9'’]+", str(text or "")))


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(text or "").lower()) if w not in STOPWORDS}


def _trim_words(text: str, max_words: int) -> str:
    """Trim a line to <= max_words ONLY at a clause boundary; '' if that isn't possible cleanly."""
    t = str(text or "").strip()
    if _word_count(t) <= max_words:
        return t
    parts = [p.strip() for p in re.split(r"\s*(?:,\s+|;\s+|—\s+|\s+—\s+)", t) if p.strip()]
    out = ""
    for part in parts:
        cand = (out + ", " + part) if out else part
        if _word_count(cand) > max_words:
            break
        out = cand
    if out and _word_count(out) >= 4:
        return out.rstrip(",;: —–-") + "."
    return ""


# ------------------------------------------------------- LLM 'why' line ------
def _load_dotenv(path: Path = ROOT / ".env") -> None:
    """Silent .env loader (existing environment variables win). Never logs values."""
    try:
        if not path.is_file():
            return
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
    except OSError:
        pass


def _deepseek_config() -> tuple[str, str, str]:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        _load_dotenv()
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    model = os.environ.get("DEEPSEEK_MODEL", "deepseek-flash").strip() or "deepseek-flash"
    base = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip() or "https://api.deepseek.com"
    return key, base, model


_WHY_SYSTEM = (
    "You write ONE short spoken line for PlaySignal, a short-form channel that talks to its chat "
    "like a sharp-tongued friend at 2am. The line gives ONE real reason this deal/show matters to "
    "a viewer: who it is for, what you actually do in it, or the one thing people love about it.\n"
    "Hard rules:\n"
    "- Use ONLY facts present in the card JSON (why/description, facts, reviews). Never invent "
    "features, awards, updates, characters, or numbers.\n"
    "- At most {max_words} words. One sentence. Plain spoken words a person would say out loud.\n"
    "- No prices, no dollar amounts, no percentages, no dates or deadlines, no digits at all.\n"
    "- No 'Link in bio', no swearing, no exclamation marks.\n"
    "- Do NOT repeat the game/show title or the discount; the template already says that.\n"
    "- No marketing filler: epic, thrilling, amazing, stunning, immersive, ultimate, unleash, "
    "elevate, game-changer, dive in, get ready, don't miss out, prepare to, critically acclaimed.\n"
    "- If the card has nothing concrete beyond filler, return an empty string.\n"
    'Return JSON only: {{"why_line": "..."}}'
)


def _prompt_card(card: dict) -> dict:
    facts = card.get("facts") or []
    flat_facts = []
    for item in facts:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            flat_facts.append(f"{item[0]}: {item[1]}")
        elif isinstance(item, str):
            flat_facts.append(item)
    return {
        "id": card.get("id"),
        "category": card.get("category"),
        "title": card.get("title"),
        "source": card.get("source"),
        "badge": card.get("badge"),
        "facts": flat_facts,
        "why": re.sub(r"\s+", " ", str(card.get("why") or ""))[:420],
    }


def _cache_key(card: dict, max_words: int) -> str:
    src = json.dumps(
        [PROMPT_VERSION, max_words, card.get("id"), card.get("title"), card.get("why"), card.get("facts")],
        sort_keys=True, ensure_ascii=False, default=str,
    )
    return hashlib.sha1(src.encode("utf-8")).hexdigest()


def _load_cache() -> dict:
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_cache(cache: dict) -> None:
    try:
        tmp = CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(CACHE_PATH)
    except Exception:
        pass


def clean_llm_why(raw: str, max_words: int, card: dict) -> str:
    """Validate an LLM 'why' line. Returns '' when it breaks any catalogue rule."""
    if not isinstance(raw, str):
        return ""
    t = re.sub(r"\s+", " ", raw).strip().strip("\"'“”").strip()
    t = re.sub(r"^(why_line|why)\s*:\s*", "", t, flags=re.I).strip()
    if not t:
        return ""
    if len(t) > 140 or "…" in t or "..." in t:
        return ""
    if t[-1] not in ".!?":
        t += "."
    if t[-1] == "!":
        t = t[:-1] + "."
    low = t.lower()
    title = _spoken_title(str(card.get("title") or "")).lower()
    if title and len(title) > 3 and title in low:
        return ""
    if re.search(r"\b(title|discount|percent off|steam)\b", low):
        return ""
    if re.search(r"\d", t):
        return ""
    if PRICE_RE.search(t) or PROFANITY_RE.search(t) or "link in bio" in low:
        return ""
    if any(b in low for b in BANNED_PHRASES) or FILLER_WORDS_RE.search(t):
        return ""
    if _word_count(t) > max_words:
        t = _trim_words(t, max_words)
        if not t:
            return ""
    if _word_count(t) < 4:
        return ""
    # Grounding: at least one concrete content word must come from the card's own copy.
    source = " ".join([
        str(card.get("why") or ""),
        " ".join(f"{a} {b}" for a, b in (card.get("facts") or []) if isinstance(a, (str, int))),
    ])
    why_tokens = _tokens(t)
    overlap = why_tokens & _tokens(source)
    if len(overlap) < 2 or (why_tokens and len(overlap) / len(why_tokens) < 0.45):
        return ""
    t = t[0].upper() + t[1:]
    return t


def _request_llm_why(card: dict, max_words: int, log=None) -> str:
    key, base, model = _deepseek_config()
    if not key:
        return ""
    endpoint = f"{base.rstrip('/')}/chat/completions"
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": _WHY_SYSTEM.format(max_words=max_words)},
            {"role": "user", "content": json.dumps(_prompt_card(card), ensure_ascii=False)},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": 120,
        "temperature": 0.8,
        "thinking": {"type": "disabled"},
        "stream": False,
    }
    req = urllib.request.Request(
        endpoint, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=LLM_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        choices = payload.get("choices") or []
        content = (((choices[0] if choices else {}).get("message") or {}).get("content")) or ""
        if not str(content).strip():
            return ""
        parsed = json.loads(content)
        raw = parsed.get("why_line", "") if isinstance(parsed, dict) else ""
        return clean_llm_why(raw, max_words, card)
    except Exception as exc:  # guarded: any failure falls back to the card's own copy
        if log:
            log(f"[script] LLM why line unavailable ({type(exc).__name__}); using card copy")
        return ""


def llm_why_line(card: dict, max_words: int, log=None) -> str:
    """Cached LLM 'why' line, or '' when unavailable/invalid."""
    key = _cache_key(card, max_words)
    cache = _load_cache()
    if key in cache and isinstance(cache[key], str) and cache[key]:
        return cache[key]
    line = _request_llm_why(card, max_words, log=log)
    if line:
        cache[key] = line
        _save_cache(cache)
    return line


# ----------------------------------------------------- facts & copy helpers --
def _pct(card: dict) -> str:
    m = re.search(r"(\d+)\s*%", str(card.get("badge") or "").replace("−", "-"))
    return m.group(1) if m else ""


def _deadline(card: dict, h: dict) -> str:
    fm = h["fact_map"](card)
    raw = fm.get("ends") or card.get("deadline") or ""
    val = h["spoken_dt"](raw)
    return "" if str(val).strip().lower() in ("", "soon", "n/a") else str(val).strip()


def _claim_by(card: dict, h: dict) -> str:
    fm = h["fact_map"](card)
    raw = fm.get("claim by") or card.get("deadline") or ""
    val = h["spoken_dt"](raw)
    return "" if str(val).strip().lower() in ("", "soon", "n/a") else str(val).strip()


_WEEKDAY_DATE_RE = re.compile(
    r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+(?:[A-Z][a-z]+\s+\d{1,2}\s+)?(.+)$"
)


def _short_claim(text: str) -> str:
    """Compact deadline: 'Sunday, December 20 at 11 a.m. Eastern' -> 'Sunday at 11 a.m. Eastern'."""
    t = str(text or "").strip()
    m = _WEEKDAY_DATE_RE.match(t)
    return f"{m.group(1)} {m.group(2)}" if m and m.group(2) else t


def _streaming_when(card: dict, h: dict) -> tuple[str, str]:
    """(date_like, spoken badge) for streaming cards."""
    when = h["spoken_dt"](str(card.get("badge") or "").strip())
    date_like = bool(re.match(
        r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|mon|tue|wed|thu|fri|sat|sun|\d)",
        when, re.I,
    ))
    return date_like, when


def _rank_movie(card: dict) -> str | None:
    """'#1 MOVIE' -> 'one' so templates can say 'the number one movie on Apple TV'."""
    raw = str(card.get("badge") or "").strip()
    m = re.match(r"^#(\d+)\s*(.*)$", raw)
    if not m:
        return None
    num = {"1": "one", "2": "two", "3": "three", "4": "four", "5": "five"}.get(m.group(1), m.group(1))
    return num


def _streaming_fact_line(card: dict, h: dict) -> str:
    title = _spoken_title(card.get("title") or "")
    brand = h["brand_name"](card)
    num = _rank_movie(card)
    if num:
        if "movie" in str(card.get("badge") or "").lower():
            return f"{title} is the number {num} movie on {brand}."
        return f"{title} is number {num} on {brand}'s chart."
    date_like, when = _streaming_when(card, h)
    low = when.lower()
    if low in ("today", "tonight", "tomorrow"):
        return f"{title} is on {brand} {low}."
    if date_like:
        return f"{title} hits {brand} {when}."
    return f"{title} just hit {brand}."


_LOW_VALUE_SENTENCE_RE = re.compile(
    r"^(?:the new episode is|the new season is|season \d+ premieres|nobody knows)\b", re.I,
)


def _fallback_why(card: dict, h: dict, max_chars: int = 110) -> str:
    """Card copy fallback for the 'why' beat: drops promo shouting, filler and fact-restating junk."""
    cat = str(card.get("category") or "").lower()
    drop = ("premieres", "arrives on") if cat == "streaming" else ()
    title = str(card.get("title") or "")
    why = h["short_why"](h["spoken_dt"](h["clean_why"](card)), title, max_chars=max_chars, drop=drop)
    return _filter_card_why(why)


def _filter_card_why(why: str) -> str:
    """Drop promo shouting, filler and fact-restating junk from card copy."""
    why = str(why or "").strip()
    if not why:
        return ""
    kept = []
    for sent in re.split(r"(?<=[.!?])\s+", why):
        s = sent.strip()
        if not s:
            continue
        if _LOW_VALUE_SENTENCE_RE.search(s) or FILLER_WORDS_RE.search(s):
            continue
        # Drop ALL-CAPS store shouting ("THE CRITICALLY ACCLAIMED FANTASY ACTION RPG.").
        letters = [ch for ch in s if ch.isalpha()]
        if len(letters) >= 8 and sum(1 for ch in letters if ch.isupper()) / len(letters) > 0.6:
            continue
        kept.append(s)
    out = " ".join(kept).strip()
    return out if len(_tokens(out)) >= 3 else ""


def _why_for(card: dict, h: dict, max_words: int, log=None, *, use_llm: bool = True) -> tuple[str, str]:
    """Return (why_line, source) where source is 'llm' | 'card' | 'none'."""
    if use_llm:
        line = llm_why_line(card, max_words, log=log)
        if line:
            return line, "llm"
    line = _fallback_why(card, h)
    if line:
        trimmed = _trim_words(line, max(max_words + 4, 8)) if len(re.findall(r"\S+", line)) > max_words + 4 else line
        if trimmed:
            return trimmed, "card"
    return "", "none"


# ------------------------------------------------------------ singletons -----
def _single_pieces(card: dict, fmt: str, hype: str, h: dict, log=None) -> dict:
    """Assemble fact hook + optional why + optional hype + optional punch + tail + CTA."""
    cat = str(card.get("category") or "").lower()
    fmt = fmt if fmt in VALID_FORMATS else "deal_alert"
    title = _spoken_title(card.get("title") or "")
    brand = h["brand_name"](card)
    fm = h["fact_map"](card)
    pct = _pct(card)
    disc = f"{pct} percent off" if pct else "on sale"
    deadline = _deadline(card, h)
    claim = _claim_by(card, h)
    hype = str(hype or "").strip()
    if hype:
        hype = hype[0].upper() + hype[1:]
        if hype[-1] not in ".!?":
            hype += "."
    cta = "Link in bio."

    if cat == "steam":
        hooks = {
            "deal_alert": f"{title} is {disc} on Steam.",
            "hot_take": f"Skipping {title} at {disc} on Steam should be illegal.",
            "this_is_your_sign": f"{title} is {disc} on Steam. If you haven't played it, this is your sign.",
            "price_check": f"{title} on Steam: {disc} right now, chat.",
            "my_pick": f"{title}, {disc} on Steam. That's my pick this week.",
            "would_you": f"Would you pay full price for {title} when it's {disc} on Steam?",
        }
        if fmt == "last_chance" and deadline:
            hook = f"{title} is {disc} on Steam, and it ends {deadline}."
            tail = ""
        else:
            hook = hooks.get(fmt, hooks["deal_alert"])
            tail = f"Ends {deadline}." if deadline else ""
        why, src = _why_for(card, h, SINGLE_WHY_MAX_WORDS, log=log)
        return {"hook": hook, "why": why, "hype": hype, "punch": h["punch"]("steam"), "tail": tail, "cta": cta, "cat": cat, "why_src": src}

    if cat == "free":
        if str(card.get("badge") or "").upper() == "NEXT UP":
            unlocks = h["spoken_dt"](fm.get("unlocks") or fm.get("starts") or fm.get("deadline") or card.get("deadline") or "")
            window = fm.get("window") or "24 hours only"
            hook = (f"Epic's next mystery game unlocks {unlocks} and stays free for {window}."
                    if unlocks else "Epic's next mystery game is coming.")
            return {"hook": _join(hook, "Nobody knows what it is yet."), "why": "", "hype": hype,
                    "punch": h["punch"]("next_up"), "tail": "", "cta": cta, "cat": cat, "why_src": "none"}
        hooks = {
            "deal_alert": f"{title} is free on {brand}.",
            "hot_take": f"{title} is free on {brand}, and skipping it should be illegal.",
            "this_is_your_sign": f"{title} is free on {brand}. If you haven't played it, this is your sign.",
            "price_check": f"{title} on {brand}: free.",
            "my_pick": f"{title} is free on {brand}. That's my pick this week.",
            "would_you": f"Would you say no to {title} for free on {brand}? Didn't think so.",
        }
        if fmt == "last_chance" and claim:
            hook = f"Last chance: {title} is free on {brand} until {claim}."
            tail = ""
        else:
            hook = hooks.get(fmt, hooks["deal_alert"])
            tail = f"Claim it before {claim} and it's yours forever." if claim else "Yours to keep forever."
        why, src = _why_for(card, h, SINGLE_WHY_MAX_WORDS, log=log)
        return {"hook": hook, "why": why, "hype": hype, "punch": h["punch"]("free"), "tail": tail, "cta": cta, "cat": cat, "why_src": src}

    if cat == "streaming":
        fact = _streaming_fact_line(card, h)
        base_hook = fact
        tail = "Add it to the watchlist."
        if fmt == "hot_take":
            hook = fact[:-1] + " — add it to the watchlist."
            tail = ""
        elif fmt == "this_is_your_sign":
            hook = fact + " If you haven't watched it, this is your sign."
            tail = ""
        elif fmt == "my_pick":
            hook = fact + " That's my pick this week."
        elif fmt == "would_you":
            hook = fact + " Would you watch it?"
        else:
            hook = base_hook
        if _rank_movie(card) is not None:
            why, src = "", "none"  # chart cards: the hook already IS the whole fact, a 'why' only repeats it
        else:
            why, src = _why_for(card, h, 12, log=log)
        # Streaming gets no swear-punch: the watchlist line is the close.
        return {"hook": hook, "why": why, "hype": hype, "punch": "", "tail": tail, "cta": cta, "cat": cat, "why_src": src}

    # other / unknown category
    why, src = _why_for(card, h, SINGLE_WHY_MAX_WORDS, log=log)
    hook = f"{title} is worth a look." if title else ""
    return {"hook": hook, "why": why, "hype": hype, "punch": "", "tail": "", "cta": cta, "cat": "other", "why_src": src}


def _assemble(p: dict, why: str, punch: str, hype: str) -> str:
    return _join(p["hook"], why, hype, punch, p["tail"], p["cta"])


def _fit_candidates(p: dict):
    """Yield (why, punch, hype) variants from richest to leanest."""
    why, punch, hype = p["why"], p["punch"], p["hype"]
    yield why, punch, hype
    yield why, "", hype
    for words in (10, 7, 5):
        trimmed = _trim_words(why, words) if why else ""
        if trimmed:
            yield trimmed, punch, hype
            yield trimmed, "", hype
    yield "", punch, hype
    yield "", "", hype
    yield "", "", ""


def _safe_single(card: dict, h: dict) -> str:
    p = _single_pieces(card, "deal_alert", "", h, log=None)
    return _assemble(p, "", "", "")


def build_single_script(card: dict, fmt: str = "deal_alert", hype: str = "", helpers: dict | None = None, log=None) -> str:
    """Facts-first single-deal script with a hard runtime cap and one punch max."""
    if not isinstance(card, dict) or not helpers:
        return ""
    p = _single_pieces(card, fmt, hype, helpers, log=log)
    cap = SINGLE_MAX_VO_SECONDS
    chosen = ""
    for why, punch, hy in _fit_candidates(p):
        cand = _assemble(p, why, punch, hy)
        if estimate_seconds(cand) <= cap:
            chosen = cand
            break
    if not chosen:
        chosen = _assemble(p, "", "", "")
    problems = validate_script(chosen, [card], kind="single")
    if problems:
        if log:
            log(f"[script] WARN rejected generated script ({'; '.join(problems)}); using facts-only fallback")
        chosen = _safe_single(card, helpers)
        remaining = validate_script(chosen, [card], kind="single", cap=cap + 4)
        if remaining and log:
            log(f"[script] WARN fallback still flagged: {'; '.join(remaining)}")
    if log:
        log(f"[script] {estimate_seconds(chosen):.1f}s vo | why={p['why_src']} | {chosen}")
    return chosen


# ---------------------------------------------------------------- roundup ----
ROUNDUP_MARKS = ("One", "Two", "Three")
ROUNDUP_NUM_WORDS = {1: "one", 2: "two", 3: "three"}


def _beat_fallback_why(card: dict, title: str, why_words: int, h: dict, drop: tuple[str, ...] = ()) -> str:
    if why_words <= 0:
        return ""
    return _filter_card_why(h["roundup_why"](card, title, max_words=why_words, drop=drop))


def _roundup_beat(card: dict, mark: str, h: dict, why_words: int | None, compact: bool, why_line: str, omit_platform: bool = False) -> str:
    cat = str(card.get("category") or "").lower()
    title = _spoken_title(card.get("title") or "") or "This one"
    fm = h["fact_map"](card)
    brand = h["brand_name"](card)
    steam_why = 13 if why_words is None else why_words
    stream_why = 7 if why_words is None else why_words
    other_why = 10 if why_words is None else why_words

    if cat == "steam":
        pct = _pct(card)
        disc = f"{pct} percent off" if pct else "on sale"
        deadline = _deadline(card, h)
        why = why_line if why_line else _beat_fallback_why(card, title, steam_why, h)
        why = why[:1].upper() + why[1:] if why else ""
        end = f" Ends {deadline}." if deadline and deadline.lower() not in ("soon", "n/a") else ""
        if compact:
            where = "" if omit_platform else " on Steam"
            tail = f", ends {deadline}." if end else "."
            return f"{mark}: {title}, {disc}{where}{tail}"
        return _join(f"{mark}: {title} is {disc} on Steam.", why, end or "")
    if cat == "free":
        if str(card.get("badge") or "").upper() == "NEXT UP":
            unlocks = h["spoken_dt"](fm.get("unlocks") or fm.get("starts") or fm.get("deadline") or card.get("deadline") or "")
            window = re.sub(r"\s+only$", "", fm.get("window") or "24 hours")
            if unlocks:
                body = f"Epic's next mystery game unlocks {unlocks}" + (f", free for {window}" if window else "") + ". Nobody knows what it is yet."
            else:
                body = "Epic's next mystery game is coming."
            return f"{mark}: {body}"
        claim = _claim_by(card, h)
        source_raw = str(card.get("source") or "").strip()
        brand_short = "Epic" if source_raw.lower().startswith("epic") else source_raw
        where = f" on {brand_short}" if brand_short else ""
        if compact:
            short_claim = _short_claim(claim)
            body = (f"{title} is free{where} until {short_claim}." if short_claim
                    else f"{title} is free{where} right now.")
            return f"{mark}: {body}"
        if claim:
            body = f"{title} is free{where} until {claim} — yours to keep forever."
        else:
            body = f"{title} is free{where} right now — yours to keep forever."
        why = why_line if why_line else _beat_fallback_why(card, title, other_why, h)
        why = why[:1].upper() + why[1:] if why else ""
        return _join(f"{mark}: {body}", why)
    if cat == "streaming":
        fact = _streaming_fact_line(card, h)
        if compact or _rank_movie(card) is not None:
            why = ""
        else:
            why = why_line if why_line else _beat_fallback_why(
                card, title, stream_why, h, drop=("arrives on", "premieres", "premiere")
            )
        close = "" if compact else " Add it to the watchlist."
        return _join(f"{mark}: {fact}", why) + close
    why = why_line if why_line else _beat_fallback_why(card, title, other_why, h)
    return f"{mark}: {why}" if why else f"{mark}: {title}."


def _safe_roundup(cards: list[dict], h: dict) -> str:
    n = min(len(cards), 3)
    word = ROUNDUP_NUM_WORDS.get(n, str(n))
    header = f"{word.capitalize()} live deal{'s' if n != 1 else ''}."
    beats = []
    seen_steam = False
    for i, c in enumerate(cards[:3]):
        cat = str(c.get("category") or "").lower()
        beats.append(_roundup_beat(c, ROUNDUP_MARKS[i], h, 0, True, "", omit_platform=(seen_steam and cat == "steam")))
        seen_steam = seen_steam or cat == "steam"
    return _join(header, " ".join(beats), "Link in bio.")


def build_roundup_script(cards: list[dict], count: int | None = None, helpers: dict | None = None, log=None) -> str:
    """Multi-deal script: cold header, fact beats, one optional punch, <= 24s total."""
    if not helpers:
        return ""
    cards = [c for c in (cards or []) if isinstance(c, dict)]
    limit = len(ROUNDUP_MARKS) if not count else min(len(ROUNDUP_MARKS), int(count))
    cards = cards[:limit]
    n = len(cards)
    if n == 0:
        return ""
    word = ROUNDUP_NUM_WORDS.get(n, str(n))
    header = f"{word.capitalize()} live deal{'s' if n != 1 else ''} right now."
    compact_header = f"{word.capitalize()} live deal{'s' if n != 1 else ''}."
    punch = helpers["punch"]("roundup") if n > 1 else ""
    llm_whys = []
    for c in cards:
        cat = str(c.get("category") or "").lower()
        if (cat == "free" and str(c.get("badge") or "").upper() == "NEXT UP") or (cat == "streaming" and _rank_movie(c) is not None):
            llm_whys.append("")
            continue
        llm_whys.append(llm_why_line(c, ROUNDUP_WHY_MAX_WORDS, log=log))

    def build(why_words, compact, with_punch):
        beats = []
        seen_steam = False
        for i, c in enumerate(cards):
            omit = compact and seen_steam and str(c.get("category") or "").lower() == "steam"
            beats.append(_roundup_beat(c, ROUNDUP_MARKS[i], helpers, why_words, compact, llm_whys[i], omit_platform=omit))
            if str(c.get("category") or "").lower() == "steam":
                seen_steam = True
        tail = _join(punch if with_punch else "", "Link in bio.")
        return _join(compact_header if compact else header, " ".join(beats), tail)

    cap = ROUNDUP_MAX_VO_SECONDS
    chosen = ""
    for why_words, compact in ((None, False), (8, False), (5, False), (3, False), (0, False), (0, True)):
        for with_punch in (True, False):
            cand = build(why_words, compact, with_punch)
            if estimate_seconds(cand) <= cap:
                chosen = cand
                break
        if chosen:
            break
    if not chosen:
        chosen = build(0, True, False)
    problems = validate_script(chosen, cards, kind="roundup")
    if problems:
        if log:
            log(f"[script] WARN rejected roundup script ({'; '.join(problems)}); using facts-only fallback")
        chosen = _safe_roundup(cards, helpers)
        remaining = validate_script(chosen, cards, kind="roundup", cap=cap + 4)
        if remaining and log:
            log(f"[script] WARN fallback still flagged: {'; '.join(remaining)}")
    if log:
        log(f"[script] {estimate_seconds(chosen):.1f}s vo | roundup | {chosen}")
    return chosen


# -------------------------------------------------------------- validator ----
def validate_script(script: str, cards: list[dict], kind: str = "single", cap: float | None = None) -> list[str]:
    """Catalogue rules a script must pass before it can be rendered."""
    problems: list[str] = []
    s = re.sub(r"\s+", " ", str(script or "")).strip()
    cards = [c for c in (cards or []) if isinstance(c, dict)]
    cap = cap if cap is not None else (ROUNDUP_MAX_VO_SECONDS if kind == "roundup" else SINGLE_MAX_VO_SECONDS)
    if not s:
        return ["empty script"]
    if not s.endswith("Link in bio."):
        problems.append("must end with 'Link in bio.'")
    if len(re.findall(r"link in bio", s, re.I)) != 1:
        problems.append("'Link in bio.' must appear exactly once")
    if PRICE_RE.search(s):
        problems.append("hard dollar price in script")
    if "…" in s or "..." in s:
        problems.append("truncated ellipsis in script")
    est = estimate_seconds(s)
    if est > cap + 0.05:
        problems.append(f"over runtime cap ({est:.1f}s > {cap}s)")
    sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+", s) if x.strip()]
    punches = [x for x in sents if PROFANITY_RE.search(x)]
    if len(punches) > 1:
        problems.append(f"{len(punches)} punch sentences (max 1)")
    low = s.lower()
    for phrase in BANNED_PHRASES:
        if phrase in low:
            problems.append(f"banned filler '{phrase}'")
    filler = FILLER_WORDS_RE.search(s)
    if filler:
        problems.append(f"marketing filler '{filler.group(0)}'")
    # Near-duplicate sentences (ignore short fact-only lines like 'Ends January 4.')
    long_sents = [(x, _tokens(x)) for x in sents if len(_tokens(x)) >= 4]
    for i in range(len(long_sents)):
        for j in range(i + 1, len(long_sents)):
            a, b = long_sents[i][1], long_sents[j][1]
            if not a or not b:
                continue
            inter = len(a & b)
            jac = inter / len(a | b)
            cont = inter / min(len(a), len(b))
            if jac >= 0.6 or cont >= 0.85:
                problems.append(f"near-duplicate sentences: '{long_sents[i][0][:40]}' / '{long_sents[j][0][:40]}'")
    # Fact checks per card.
    for c in cards:
        cat = str(c.get("category") or "").lower()
        title = _spoken_title(c.get("title") or "")
        if title and not (cat == "free" and str(c.get("badge") or "").upper() == "NEXT UP"):
            if title.lower() not in low:
                problems.append(f"missing title '{title}'")
        pct = _pct(c)
        if cat == "steam" and pct and f"{pct} percent off" not in low:
            problems.append(f"missing discount '{pct} percent off'")
        if cat == "steam":
            dl = _deadline(c, {"fact_map": _fact_map_standalone, "spoken_dt": _spoken_dt_standalone})
            if dl and dl.lower() not in low:
                problems.append(f"missing deadline '{dl}'")
        if cat == "free" and str(c.get("badge") or "").upper() != "NEXT UP":
            claim = _claim_by(c, {"fact_map": _fact_map_standalone, "spoken_dt": _spoken_dt_standalone})
            if claim and claim.lower() not in low and _short_claim(claim).lower() not in low:
                problems.append(f"missing claim-by '{claim}'")
    return problems


# Standalone fallbacks so validate_script can be called without make_video helpers.
def _fact_map_standalone(card: dict) -> dict:
    out = {}
    for item in card.get("facts") or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            out[str(item[0]).strip().lower()] = str(item[1]).strip()
    return out


_SPOKEN_MAP = {
    "thu": "Thursday", "thurs": "Thursday", "fri": "Friday", "sat": "Saturday", "sun": "Sunday",
    "mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "dec": "December", "jan": "January",
    "feb": "February", "mar": "March", "apr": "April", "jun": "June", "jul": "July",
    "aug": "August", "sep": "September", "oct": "October", "nov": "November",
}


def _spoken_dt_standalone(value: str) -> str:
    v = re.sub(r"\s+", " ", str(value or "").replace("·", " at ")).strip()
    v = re.sub(r"\bET\b", "Eastern", v)
    v = re.sub(r"\bAM\b", "a.m.", v)
    v = re.sub(r"\bPM\b", "p.m.", v)
    return re.sub(r"\s+", " ", re.sub(r"\b[A-Za-z]{3}\b", lambda m: _SPOKEN_MAP.get(m.group(0).lower(), m.group(0)), v)).strip()
