#!/usr/bin/env python3
"""Build a 7-day short-form posting calendar from data.json.

Stdlib only. Intended to run after update_data.py in the refresh workflow so
CONTENT_CALENDAR.md always mirrors the latest refreshed cards.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import playsignal_links as pl

DATA_FILE = ROOT / "data.json"
CALENDAR_FILE = ROOT / "CONTENT_CALENDAR.md"
CATEGORY_LABEL = {
    "free": "Free Games",
    "steam": "Steam Deals",
    "streaming": "Streaming Picks",
    "patches": "Patch Notes & DLC",
}
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def load_signals(path: Path) -> tuple[list[dict], str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"[calendar] WARN could not read data.json: {type(exc).__name__}")
        return [], "", {}
    signals = data.get("signals") if isinstance(data, dict) else []
    updated = str(data.get("updatedAt") or "") if isinstance(data, dict) else ""
    support = data.get("support") if isinstance(data, dict) and isinstance(data.get("support"), dict) else {}
    if not isinstance(support.get("url"), str) or not support.get("url", "").startswith(("http://", "https://")):
        support = {}
    if not isinstance(signals, list):
        return [], updated, support
    valid = [s for s in signals if isinstance(s, dict) and s.get("id") and s.get("title") and isinstance(s.get("pitch"), dict)]
    return valid, updated, support


def offer_lines(card: dict) -> list[str]:
    offers = card.get("offers") if isinstance(card.get("offers"), list) else []
    lines = []
    for offer in offers[:3]:
        if isinstance(offer, dict) and isinstance(offer.get("url"), str) and offer["url"].startswith(("http://", "https://")):
            label = str(offer.get("label") or "View offer").replace("[", "").replace("]", "")
            lines.append(f"- **Offer:** [{label}]({offer['url']})")
    return lines


def pick_week(signals: list[dict]) -> list[list[dict]]:
    """14 picks (2/day): rotate categories so every day has variety."""
    ordered_cats = ["free", "steam", "streaming", "patches"]
    by_cat = {cat: sorted([s for s in signals if s.get("category") == cat], key=lambda s: -int(s.get("score") or 0)) for cat in ordered_cats}
    pools = {cat: list(items) for cat, items in by_cat.items()}
    picks: list[dict] = []
    while len(picks) < 14:
        added = False
        for cat in ordered_cats:
            if len(picks) >= 14:
                break
            if pools.get(cat):
                picks.append(pools[cat].pop(0))
                added = True
        if not added:
            break
    # If fewer than 14 cards exist, cycle through what we have.
    if picks and len(picks) < 14:
        idx = 0
        while len(picks) < 14:
            picks.append(picks[idx % len(picks)])
            idx += 1
    return [picks[i:i + 2] for i in range(0, len(picks), 2)][:7]


def pitch_of(card: dict) -> dict:
    pitch = card.get("pitch") if isinstance(card.get("pitch"), dict) else {}
    hooks = [pitch.get("hook")] + list(pitch.get("altHooks") or [])
    hooks = [h for h in hooks if isinstance(h, str) and h.strip()]
    ctas = [pitch.get("cta")] + list(pitch.get("altCtas") or [])
    ctas = [c for c in ctas if isinstance(c, str) and c.strip()]
    return {
        "hook": hooks[0] if hooks else str(card.get("why") or card.get("title") or ""),
        "alt_hook": hooks[1] if len(hooks) > 1 else "",
        "context": str(pitch.get("context") or card.get("why") or ""),
        "payoff": str(pitch.get("payoff") or ""),
        "cta": ctas[0] if ctas else str(card.get("linkLabel") or "Check the link."),
        "alt_cta": ctas[1] if len(ctas) > 1 else "",
    }


def build_markdown(signals: list[dict], updated: str, support: dict | None = None) -> str:
    week = pick_week(signals)
    today = dt.datetime.now(dt.timezone.utc).date()
    lines = [
        "# PlaySignal — 7-Day Posting Calendar",
        "",
        f"_Generated from `data.json` (snapshot {updated or 'unknown'}). Refresh data every 6 hours; regenerate this file with `python make_calendar.py`._",
        "",
        f"**How to use:** open a card on the site → Quick Pitch → Copy script → film/record with voiceover → post with the short link below (`{pl.display_base()}/<deal>`). Displayed links stay clean; tracking runs on the short-link page and platform entry redirects.",
        "",
    ]
    for day_index, day_cards in enumerate(week):
        day = today + dt.timedelta(days=day_index)
        lines.append(f"## Day {day_index + 1} — {DAY_NAMES[day.weekday()]}, {day.strftime('%b %d')}")
        lines.append("")
        for slot_index, card in enumerate(day_cards):
            category = str(card.get("category") or "")
            label = CATEGORY_LABEL.get(category, category.title() or "Signal")
            parts = pitch_of(card)
            link_slug = pl.resolve_slug(card)
            short_url = pl.short_url(link_slug)
            short_display = pl.short_display(link_slug)
            lines.extend([
                f"### {label}: {card.get('title', 'Untitled')}",
                f"- **Status:** {card.get('badge', '')} — {card.get('deadline', '')}",
                f"- **Why it matters:** {card.get('why', '')}",
                f"- **Hook:** {parts['hook']}",
                f"- **Context:** {parts['context']}",
                f"- **Payoff:** {parts['payoff']}",
                f"- **CTA:** {parts['cta']}",
                f"- **Short link:** {short_url}  ({short_display})",
                f"- **YouTube Shorts:** description line 1 = {short_url}; pinned comment = same link",
                f"- **TikTok:** pinned comment = {short_display}; end-card overlay shows it; don't promise a clickable bio/comment link unless the bio link is live",
                f"- **Instagram:** Story link sticker = {short_url}; bio link = {pl.short_url('instagram')}",
                f"- **Source:** {card.get('link', '')}",
                *offer_lines(card),
                "- [ ] Script copied",
                "- [ ] Clip filmed / edited",
                "- [ ] Posted (TikTok / Shorts / Reels)",
                "- [ ] Pinned comment: short link + support link",
                "",
            ])
    lines.extend([
        "---",
        "",
        f"**Tip:** use the platform entry links in bios so tracking separates channels without UTM soup: {pl.short_url('tiktok')}, {pl.short_url('youtube')}, {pl.short_url('instagram')}.",
        "",
        f"_Short-link base: `{pl.base_url()}` (set `PLAYSIGNAL_BASE_URL` to switch domains; pages are rebuilt by `build_short_links.py`)._",
        "",
    ])
    if isinstance(support, dict) and support.get("url"):
        label = str(support.get("label") or "Support PlaySignal")
        lines.extend([
            f"**Support link (pin in comments):** [{label}]({support['url']})",
            "",
        ])
    return "\n".join(lines)


def main() -> int:
    signals, updated, support = load_signals(DATA_FILE)
    if not signals:
        print("[calendar] No usable signals in data.json; leaving existing CONTENT_CALENDAR.md untouched.")
        return 0
    markdown = build_markdown(signals, updated, support)
    if len(markdown) < 100:
        print("[calendar] Refusing to write an empty-looking calendar.")
        return 1
    temp = CALENDAR_FILE.with_name(f".{CALENDAR_FILE.name}.tmp")
    temp.write_text(markdown, encoding="utf-8", newline="\n")
    temp.replace(CALENDAR_FILE)
    print(f"[calendar] Wrote {CALENDAR_FILE.name} with {len(signals)} usable card(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
