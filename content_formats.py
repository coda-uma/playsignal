#!/usr/bin/env python3
"""PlaySignal content formats: different *types* of short video, selection, weekly pruning and scoring.

Formats
-------
- deal_alert        signature "Yo Chat" hype callout (default for every category)
- hot_take          opinion-first framing ("Hot take: ...")
- this_is_your_sign "If you haven't played X, this is your sign" framing
- price_check       deadpan numbers-first framing (Steam / free only)
- my_pick           first-person weekly pick ("If I had to spend my own money...")
- last_chance       deadline urgency framing (Steam / free only)
- would_you         question hook that invites comments ("Would you pay X for ...?")

Loop
----
1. `make_video.py` picks a format per build: forced override > performance-weighted pick
   (from ~/Videos/playsignal/format-scores.json) > day+slot rotation. Selection is deterministic
   per date+slot so `--force` rebuilds keep the same format. Rotation only includes formats still
   in `format-state.json["rotation"]` (retired formats are dropped unless forced).
2. Every build is tagged with `format` in video-built.json and in the post-kit ("Format:" line);
   tiktok_auto.py carries the tag into video-posted.json.
3. `~/Videos/playsignal/video_stats.py pull` scrapes TikTok stats for posted videos into
   video-metrics.json and writes format-scores.json.
4. Once every REVIEW_DAYS, the report step runs `review_state()`: formats with enough measured
   posts whose median views are below RETIRE_RATIO x the current best get retired (rotation never
   drops below MIN_ROTATION). Winners stay in rotation; `select_format()` exploits the best and
   keeps exploring ~25% of the time (EXPLORE_RATE).
"""
from __future__ import annotations

import datetime as dt
import json
import random
from pathlib import Path

EXPLORE_RATE = 0.25
MIN_POSTS_TO_RETIRE = 2
RETIRE_RATIO = 0.5
MIN_ROTATION = 3
REVIEW_DAYS = 7
STATE_NAME = "format-state.json"

FORMAT_ORDER = (
    "deal_alert",
    "hot_take",
    "this_is_your_sign",
    "price_check",
    "my_pick",
    "last_chance",
    "would_you",
)

FORMATS = {
    "deal_alert": {
        "label": "Deal alert (hype)",
        "pill": None,  # keeps the category's own pill: STEAM DEAL / FREE GAME ALERT / ...
        "applies": ("steam", "free", "mystery", "streaming", "other"),
    },
    "hot_take": {
        "label": "Hot take (opinion-first)",
        "pill": "HOT TAKE",
        "applies": ("steam", "free", "mystery", "streaming"),
    },
    "this_is_your_sign": {
        "label": "This is your sign (mini-review)",
        "pill": "WORTH IT?",
        "applies": ("steam", "free", "streaming"),
    },
    "price_check": {
        "label": "Price check (numbers-first)",
        "pill": "PRICE CHECK",
        "applies": ("steam", "free"),
    },
    "my_pick": {
        "label": "My pick (first-person weekly pick)",
        "pill": "MY PICK",
        "applies": ("steam", "free", "mystery", "streaming"),
    },
    "last_chance": {
        "label": "Last chance (deadline urgency)",
        "pill": "LAST CHANCE",
        "applies": ("steam", "free"),
    },
    "would_you": {
        "label": "Would you? (question hook)",
        "pill": "WOULD YOU?",
        "applies": ("steam", "free", "streaming"),
    },
}

ALIASES = {
    "hype": "deal_alert",
    "default": "deal_alert",
    "sign": "this_is_your_sign",
    "your_sign": "this_is_your_sign",
    "price": "price_check",
    "pick": "my_pick",
    "lastchance": "last_chance",
    "wouldyou": "would_you",
}


def normalize_format(value) -> str | None:
    v = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    v = ALIASES.get(v, v)
    return v if v in FORMATS else None


def action_of(card: dict) -> str:
    """Which script action a card needs: steam / free / mystery / streaming / other."""
    cat = str(card.get("category") or "").strip().lower()
    if cat == "free":
        return "mystery" if str(card.get("badge") or "").upper() == "NEXT UP" else "free"
    if cat in ("steam", "streaming"):
        return cat
    return "other"


def applicable_formats(card: dict, rotation: list[str] | None = None) -> list[str]:
    action = action_of(card)
    out = [f for f in FORMAT_ORDER if action in FORMATS[f]["applies"]]
    if rotation:
        filtered = [f for f in out if f in rotation]
        if filtered:
            return filtered
    return out or ["deal_alert"]


def _load_json(path) -> dict:
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _scores_state(scores_path) -> tuple[dict, dict]:
    """Scores + lifecycle state that sit next to each other (format-scores.json / format-state.json)."""
    if not scores_path:
        return {}, {}
    sp = Path(scores_path)
    return _load_json(sp), _load_json(sp.with_name(STATE_NAME))


def default_state(now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    return {
        "updatedAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "lastReviewAt": None,
        "rotation": list(FORMAT_ORDER),
        "retired": {},
        "history": [],
    }


def _parse_iso(value) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None


def review_due(state: dict, now: dt.datetime | None = None) -> bool:
    now = now or dt.datetime.now(dt.timezone.utc)
    last = _parse_iso((state or {}).get("lastReviewAt"))
    if not last:
        return True
    return (now - last).total_seconds() >= REVIEW_DAYS * 86400


def review_state(state: dict, scores: dict, now: dt.datetime | None = None) -> tuple[dict, dict | None]:
    """Weekly pruning: retire proven underperformers (median views < RETIRE_RATIO x best).

    Returns (state, summary). summary is None when no review was due or nothing changed.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    state = dict(state or default_state(now))
    if not review_due(state, now):
        return state, None
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    rotation = [f for f in (state.get("rotation") or FORMAT_ORDER) if f in FORMATS]
    if not rotation:
        rotation = list(FORMAT_ORDER)
    perf = (scores or {}).get("formats") or {}
    measured: dict[str, tuple[int, float]] = {}
    for f in rotation:
        d = perf.get(f) or {}
        try:
            n = int(d.get("posts") or 0)
            mv = float(d.get("medianViews") or 0)
        except Exception:
            n, mv = 0, 0.0
        if n > 0 and mv > 0:
            measured[f] = (n, mv)
    ranking = sorted(measured, key=lambda f: -measured[f][1])
    retired: list[str] = []
    if len(measured) >= 2 and len(rotation) > MIN_ROTATION:
        top = measured[ranking[0]][1]
        cutoff = top * RETIRE_RATIO
        for f in reversed(ranking):  # weakest first
            if len(rotation) <= MIN_ROTATION:
                break
            n, mv = measured[f]
            if n >= MIN_POSTS_TO_RETIRE and mv < cutoff:
                rotation.remove(f)
                state.setdefault("retired", {})[f] = {
                    "retiredAt": stamp,
                    "reason": f"median views {mv:.0f} < {RETIRE_RATIO:.0%} of top {top:.0f} (n={n})",
                    "medianViews": mv,
                }
                retired.append(f)
    state["rotation"] = rotation
    state["lastReviewAt"] = stamp
    state["updatedAt"] = stamp
    summary = {
        "at": stamp,
        "ranking": ranking,
        "retired": retired,
        "rotationAfter": list(rotation),
    }
    state.setdefault("history", []).append(summary)
    state["history"] = state["history"][-24:]
    return state, summary


def select_format(card: dict, slot: str, day: str, ov: dict | None = None, scores_path=None) -> str:
    """Pick the format for a build: forced override > weighted performance pick > day/slot rotation."""
    ov = ov if isinstance(ov, dict) else {}
    forced = normalize_format(ov.get("format"))
    if forced:
        return forced
    scores, state = _scores_state(scores_path)
    rotation = [f for f in (state.get("rotation") or FORMAT_ORDER) if f in FORMATS] or list(FORMAT_ORDER)
    applicable = applicable_formats(card, rotation)
    if len(applicable) == 1:
        return applicable[0]
    try:
        ordinal = dt.date.fromisoformat(str(day)[:10]).toordinal()
    except Exception:
        ordinal = dt.date.today().toordinal()
    slot_off = {"morning": 0, "midday": 1, "evening": 2}.get(str(slot or "").lower(), 0)
    schedule = applicable[(ordinal + slot_off) % len(applicable)]

    perf = scores.get("formats") or {}
    views = {}
    for f in applicable:
        try:
            mv = float((perf.get(f) or {}).get("medianViews") or 0)
        except Exception:
            mv = 0.0
        if mv > 0:
            views[f] = mv
    rng = random.Random(f"{day}|{slot}")
    if not views or rng.random() < EXPLORE_RATE:
        return schedule
    # Unmeasured formats get the average of measured ones so they still get tested.
    baseline = sum(views.values()) / len(views)
    weights = [views.get(f, baseline) ** 1.4 for f in applicable]
    return rng.choices(applicable, weights=weights, k=1)[0]
