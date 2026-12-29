#!/usr/bin/env python3
"""PlaySignal content layouts: different *visual* templates for short videos.

The script-format axis (content_formats.py) changes what the video says. This module
changes what the video *looks like* — same rotate / score / prune loop, separate state.

Layouts
-------
- stack      current default: hook card -> mid art/gameplay clip -> end card
- fullbleed  edge-to-edge gameplay/art for the whole video, giant hook title + big price stamp
- split      media on the top half, persistent data panel (pill/title/price/deadline) on the bottom
- countdown  full-bleed media with a giant ENDS / CLAIM BY deadline band up top (steam + free)
- roundup    one video covering 3 live deals from data.json (multi-card script + per-deal cuts)

Loop
----
1. `make_video.py` picks a layout per build: forced override > performance-weighted pick
   (from ~/Videos/playsignal/layout-scores.json) > day+slot rotation. Deterministic per
   date+slot so `--force` rebuilds keep the same layout.
2. Every build is tagged with `layout` in video-built.json and in the post-kit ("Layout:" line);
   tiktok_auto.py carries the tag into video-posted.json.
3. `video_stats.py pull` -> video-metrics.json, `report` -> layout-scores.json + layout-state.json.
4. Once every REVIEW_DAYS, `review_state()` retires layouts below RETIRE_RATIO x the best median
   views (rotation never drops below MIN_ROTATION). `select_layout()` exploits winners and keeps
   exploring ~25% of the time (EXPLORE_RATE).
"""
from __future__ import annotations

import datetime as dt
import json
import random
from pathlib import Path

import content_formats as cf

EXPLORE_RATE = 0.25
MIN_POSTS_TO_RETIRE = 2
RETIRE_RATIO = 0.5
MIN_ROTATION = 2  # 5 layouts total: let weak ones retire while keeping at least 2 in rotation
REVIEW_DAYS = 7
STATE_NAME = "layout-state.json"

LAYOUT_ORDER = (
    "stack",
    "fullbleed",
    "split",
    "roundup",
    "countdown",
)

_ALL = ("steam", "free", "mystery", "streaming", "other")

LAYOUTS = {
    "stack": {
        "label": "Stack (hook card -> clip -> end card)",
        "applies": _ALL,
        "multi": False,
    },
    "fullbleed": {
        "label": "Full-bleed hook + discount stamp",
        "applies": _ALL,
        "multi": False,
    },
    "split": {
        "label": "Split screen (media top, data panel bottom)",
        "applies": _ALL,
        "multi": False,
    },
    "roundup": {
        "label": "Roundup (2-3 live deals, one video)",
        "applies": ("steam", "free", "mystery", "streaming"),
        "multi": True,
    },
    "countdown": {
        "label": "Countdown (giant ENDS deadline band)",
        "applies": ("steam", "free"),
        "multi": False,
    },
}

ALIASES = {
    "default": "stack",
    "classic": "stack",
    "cardstack": "stack",
    "full_bleed": "fullbleed",
    "full-bleed": "fullbleed",
    "fullscreen": "fullbleed",
    "stamp": "fullbleed",
    "split_screen": "split",
    "split-screen": "split",
    "panel": "split",
    "multi": "roundup",
    "multi_deal": "roundup",
    "3deals": "roundup",
    "three_deals": "roundup",
    "deadline": "countdown",
    "ends": "countdown",
    "timer": "countdown",
    "urgency": "countdown",
}


def normalize_layout(value) -> str | None:
    v = str(value or "").strip().lower().replace(" ", "_")
    v = ALIASES.get(v, v)
    return v if v in LAYOUTS else None


def applicable_layouts(card: dict, rotation: list[str] | None = None, roundup_ok: bool = True) -> list[str]:
    """Layouts that make sense for this card (roundup only when enough live deals exist)."""
    action = cf.action_of(card)
    out = [
        name for name in LAYOUT_ORDER
        if action in LAYOUTS[name]["applies"] and (not LAYOUTS[name]["multi"] or roundup_ok)
    ]
    if rotation:
        filtered = [name for name in out if name in rotation]
        if filtered:
            return filtered
    return out or ["stack"]


def _load_json(path) -> dict:
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _scores_state(scores_path) -> tuple[dict, dict]:
    """Scores + lifecycle state that sit next to each other (layout-scores.json / layout-state.json)."""
    if not scores_path:
        return {}, {}
    sp = Path(scores_path)
    return _load_json(sp), _load_json(sp.with_name(STATE_NAME))


def default_state(now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    return {
        "updatedAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "lastReviewAt": None,
        "rotation": list(LAYOUT_ORDER),
        "retired": {},
        "history": [],
    }


def _parse_iso(value) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None


def _active_rotation(state: dict) -> list[str]:
    """Rotation from state, auto-adding newly shipped layouts (never resurrecting retired ones)."""
    retired = set((state or {}).get("retired", {}).keys()) if isinstance((state or {}).get("retired"), dict) else set()
    raw = (state or {}).get("rotation")
    raw = raw if isinstance(raw, list) and raw else None
    rot = [name for name in (raw or LAYOUT_ORDER) if name in LAYOUTS and name not in retired]
    if raw:
        for name in LAYOUT_ORDER:
            if name not in rot and name not in retired and name not in raw:
                rot.append(name)
    if not rot:
        rot = [name for name in LAYOUT_ORDER if name not in retired] or ["stack"]
    return rot


def review_due(state: dict, now: dt.datetime | None = None) -> bool:
    now = now or dt.datetime.now(dt.timezone.utc)
    last = _parse_iso((state or {}).get("lastReviewAt"))
    if not last:
        return True
    return (now - last).total_seconds() >= REVIEW_DAYS * 86400


def review_state(state: dict, scores: dict, now: dt.datetime | None = None) -> tuple[dict, dict | None]:
    """Weekly pruning: retire proven underperformer layouts (median views < RETIRE_RATIO x best)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    state = dict(state or default_state(now))
    if not review_due(state, now):
        return state, None
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    rotation = _active_rotation(state)
    perf = (scores or {}).get("layouts") or {}
    measured: dict[str, tuple[int, float]] = {}
    for name in rotation:
        d = perf.get(name) or {}
        try:
            n = int(d.get("posts") or 0)
            mv = float(d.get("medianViews") or 0)
        except Exception:
            n, mv = 0, 0.0
        if n > 0 and mv > 0:
            measured[name] = (n, mv)
    ranking = sorted(measured, key=lambda name: -measured[name][1])
    retired: list[str] = []
    if len(measured) >= 2 and len(rotation) > MIN_ROTATION:
        top = measured[ranking[0]][1]
        cutoff = top * RETIRE_RATIO
        for name in reversed(ranking):  # weakest first
            if len(rotation) <= MIN_ROTATION:
                break
            n, mv = measured[name]
            if n >= MIN_POSTS_TO_RETIRE and mv < cutoff:
                rotation.remove(name)
                state.setdefault("retired", {})[name] = {
                    "retiredAt": stamp,
                    "reason": f"median views {mv:.0f} < {RETIRE_RATIO:.0%} of top {top:.0f} (n={n})",
                    "medianViews": mv,
                }
                retired.append(name)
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


def select_layout(card: dict, slot: str, day: str, ov: dict | None = None, scores_path=None,
                  roundup_ok: bool = True) -> str:
    """Pick the layout for a build: forced override > weighted performance pick > day/slot rotation."""
    ov = ov if isinstance(ov, dict) else {}
    forced = normalize_layout(ov.get("layout"))
    if forced:
        return forced
    scores, state = _scores_state(scores_path)
    rotation = _active_rotation(state)
    applicable = applicable_layouts(card, rotation, roundup_ok=roundup_ok)
    if len(applicable) == 1:
        return applicable[0]
    try:
        ordinal = dt.date.fromisoformat(str(day)[:10]).toordinal()
    except Exception:
        ordinal = dt.date.today().toordinal()
    slot_off = {"morning": 0, "midday": 1, "evening": 2}.get(str(slot or "").lower(), 0)
    # Different phase from content_formats so format and layout don't tick in lockstep.
    schedule = applicable[(ordinal + slot_off + 2) % len(applicable)]

    perf = scores.get("layouts") or {}
    views = {}
    for name in applicable:
        try:
            mv = float((perf.get(name) or {}).get("medianViews") or 0)
        except Exception:
            mv = 0.0
        if mv > 0:
            views[name] = mv
    rng = random.Random(f"{day}|{slot}|layout")
    if not views or rng.random() < EXPLORE_RATE:
        return schedule
    # Unmeasured layouts get the average of measured ones so new layouts still get tested.
    baseline = sum(views.values()) / len(views)
    weights = [views.get(name, baseline) ** 1.4 for name in applicable]
    return rng.choices(applicable, weights=weights, k=1)[0]
