#!/usr/bin/env python3
"""Pre-post check for PlaySignal scripts against the short-form checklist.

Stdlib only. Reads data.json and audits every card's Quick Pitch script
(hook / context / payoff / cta) before it goes into a post or carousel.

Checks:
  * first-3-seconds hook gate: names the subject, carries a concrete stake,
    and avoids vague teaser phrasing
  * four-beat story spine present, beat word ranges and 68-84 word budget
  * truthfulness: every number in the script must already exist in the card data
  * style bans: em dashes, hashtags, emojis, cliche hype phrases
  * freshness: expired or upcoming cards are flagged

Usage:
  py content_check.py                # audit data.json
  py content_check.py --strict       # treat warnings as failures
  py content_check.py --json         # machine-readable report
  py content_check.py --card <id>    # audit one card by id
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_FILE = ROOT / "data.json"

# Prompt word ranges (from update_data.py SYSTEM_PROMPT).
BEAT_RANGES = {"hook": (8, 16), "context": (18, 26), "payoff": (18, 28), "cta": (8, 14)}
TAKE_BUDGET = (68, 84)

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "your", "you", "his", "her",
    "its", "are", "was", "were", "has", "have", "had", "not", "but", "new", "now", "out", "how",
    "why", "what", "who", "will", "just", "more", "than", "over", "after", "before", "about",
    "game", "games", "show", "season", "series", "movie", "film", "update", "edition", "deluxe",
    "steam", "epic", "free", "deal", "deals", "review", "preview", "trailer", "announcement",
    "news", "patch", "notes", "dlc", "final", "part", "vol", "the", "of", "a", "an", "in", "on",
    "to", "at", "is", "it", "as", "by", "or", "be", "can", "all",
}

# Concrete stake tokens that make a hook feel like a reason to stop scrolling.
STAKE_RE = re.compile(
    r"(\d|%|\$|\bfree\b|\bfreebie|\bgive\s?away|\bgiving away\b|\boff\b|\btoday\b|\btonight\b|"
    r"\btomorrow\b|\bnow\b|\buntil\b|\bbefore\b|\bends?\b|\bdebut|\bhits?\b|\bdrops?\b|"
    r"\breturns?\b|\blaunch|\bfinal\b|\bnew\b|\bbanned\b|\bsale\b|\brecord|\bhighest\b|"
    r"\blowest\b|\bnumber (one|two|three|four|five|\d)|\bno\.? ?1\b|\bfirst\b|\blast\b|"
    r"\btwist\b|\bseason \d|\bs\d+e\d+)",
    re.I,
)

# Teaser phrasing that usually fails the first-3-seconds gate.
VAGUE_PHRASES = [
    "worth your attention", "worth a look", "making waves", "making headlines",
    "has everyone talking", "here is the latest", "here is what changed",
    "check it out", "is back", "next week", "take note", "stay tuned",
    "you need to see", "what happens next",
]

CLICHES = [
    "game-changer", "game changer", "you won't believe", "you will not believe",
    "mind-blowing", "insane", "must-see", "in the gaming world", "taking the world by storm",
    "here's the thing", "let's dive in", "look no further", "in today's gaming",
]

EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF]")
NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")

# Short aliases so short titles in hooks still count as naming the subject.
SUBJECT_ALIASES = {
    "grand theft auto": ["gta"],
    "red dead redemption": ["rdr"],
    "counter-strike": ["cs2", "counter strike"],
    "team fortress": ["tf2"],
    "baldur's gate": ["bg3"],
    "resident evil": ["re"],
    "the legend of zelda": ["zelda"],
}


def words(text) -> int:
    return len(re.findall(r"[A-Za-z0-9$%#][A-Za-z0-9$%#.,'’\-]*", str(text or "")))


def norm_numbers(text: str) -> set[str]:
    out = set()
    for raw in NUMBER_RE.findall(str(text or "").replace("−", "-").replace("–", "-")):
        token = raw.replace(",", "").rstrip(".")
        try:
            value = float(token)
        except ValueError:
            continue
        if value.is_integer():
            out.add(str(int(value)))
        else:
            out.add(f"{value:.2f}".rstrip("0").rstrip("."))
    return out


def subject_terms(title: str) -> list[str]:
    low = str(title or "").lower().replace("’", "'")
    terms = []
    for full, aliases in SUBJECT_ALIASES.items():
        if full in low:
            terms.extend(aliases)
    for token in re.findall(r"[a-z0-9][a-z0-9'\-]+", low):
        if len(token) >= 4 and token not in STOPWORDS and not token.isdigit():
            terms.append(token)
    return terms


def names_subject(hook: str, title: str) -> bool:
    low = str(hook or "").lower().replace("’", "'")
    for term in subject_terms(title):
        if term in low:
            return True
    return False


def allowed_text(card: dict) -> str:
    parts = [
        card.get("title"), card.get("badge"), card.get("eyebrow"), card.get("deadline"),
        card.get("why"), card.get("source"), card.get("linkLabel"), card.get("tags"), card.get("date"),
    ]
    for fact in card.get("facts") or []:
        if isinstance(fact, (list, tuple)):
            parts.extend(str(x) for x in fact)
    return " ".join(str(p) for p in parts if p)


def parse_dt(value) -> dt.datetime | None:
    if not value:
        return None
    try:
        text = str(value).strip().replace("Z", "+00:00")
        parsed = dt.datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except ValueError:
        return None


def check_card(card: dict, now: dt.datetime | None = None) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    pitch = card.get("pitch") if isinstance(card.get("pitch"), dict) else {}
    title = str(card.get("title") or "")

    hook = str(pitch.get("hook") or "").strip()
    context = str(pitch.get("context") or "").strip()
    payoff = str(pitch.get("payoff") or "").strip()
    cta = str(pitch.get("cta") or "").strip()
    alt_hooks = [str(h) for h in (pitch.get("altHooks") or []) if str(h).strip()]
    alt_ctas = [str(c) for c in (pitch.get("altCtas") or []) if str(c).strip()]

    if not hook or not context or not payoff or not cta:
        errors.append("pitch is missing one of hook/context/payoff/cta")

    # --- first-3-seconds hook gate -----------------------------------------
    if hook:
        if not names_subject(hook, title):
            warnings.append("hook does not clearly name the game/show from the title")
        if not STAKE_RE.search(hook):
            warnings.append("hook has no concrete stake (price, %, date, free, rank, record, twist)")
        low_hook = hook.lower()
        for phrase in VAGUE_PHRASES:
            if phrase in low_hook:
                warnings.append(f"hook uses vague teaser phrase: '{phrase}'")
    for index, alt in enumerate(alt_hooks, 1):
        if not names_subject(alt, title):
            warnings.append(f"altHook {index} does not clearly name the game/show")
        if not STAKE_RE.search(alt):
            warnings.append(f"altHook {index} has no concrete stake")
        for phrase in VAGUE_PHRASES:
            if phrase in alt.lower():
                warnings.append(f"altHook {index} uses vague teaser phrase: '{phrase}'")
    if hook and alt_hooks and len({h.lower() for h in [hook, *alt_hooks]}) < 1 + len(alt_hooks):
        warnings.append("hooks are duplicated")

    # --- word counts and budget --------------------------------------------
    counts = {"hook": words(hook), "context": words(context), "payoff": words(payoff), "cta": words(cta)}
    for beat, (lo, hi) in BEAT_RANGES.items():
        if counts[beat] and not (lo <= counts[beat] <= hi):
            warnings.append(f"{beat} is {counts[beat]} words (target {lo}-{hi})")
    total = sum(counts.values())
    if not (TAKE_BUDGET[0] <= total <= TAKE_BUDGET[1]):
        warnings.append(f"script is {total} words (target {TAKE_BUDGET[0]}-{TAKE_BUDGET[1]})")
    for index, (a_hook, a_cta) in enumerate(zip(alt_hooks, alt_ctas), 1):
        alt_total = words(a_hook) + counts["context"] + counts["payoff"] + words(a_cta)
        if not (TAKE_BUDGET[0] <= alt_total <= TAKE_BUDGET[1]):
            warnings.append(f"alternate take {index} is {alt_total} words (target {TAKE_BUDGET[0]}-{TAKE_BUDGET[1]})")

    # --- truthfulness: numbers must come from the card ---------------------
    allowed = norm_numbers(allowed_text(card))
    fields = {"hook": hook, "context": context, "payoff": payoff, "cta": cta}
    for index, alt in enumerate(alt_hooks, 1):
        fields[f"altHook {index}"] = alt
    for index, alt in enumerate(alt_ctas, 1):
        fields[f"altCta {index}"] = alt
    for field, text in fields.items():
        if not text:
            continue
        bad = sorted(norm_numbers(text) - allowed, key=lambda x: float(x))
        if bad:
            errors.append(f"{field} has number(s) not found in card facts: {', '.join(bad)}")

    # --- style bans ---------------------------------------------------------
    for field, text in fields.items():
        if not text:
            continue
        if "—" in text:
            errors.append(f"{field} contains an em dash")
        if re.search(r"(?:^|\s)#[A-Za-z][A-Za-z0-9_]*", text):
            errors.append(f"{field} contains a hashtag")
        if EMOJI_RE.search(text):
            errors.append(f"{field} contains an emoji")
        low = text.lower()
        for cliche in CLICHES:
            if cliche in low:
                errors.append(f"{field} uses cliche phrasing: '{cliche}'")

    # --- freshness ----------------------------------------------------------
    now = now or dt.datetime.now(dt.timezone.utc)
    expires = parse_dt(card.get("expires"))
    upcoming = str(card.get("badge") or "").strip().upper() in {"NEXT UP", "UPCOMING", "SOON"}
    if expires and expires < now:
        if upcoming:
            errors.append(f"unlock time passed {card.get('expires')} and data looks stale (do not post)")
        else:
            errors.append(f"card expired {card.get('expires')} (do not post)")

    return {
        "id": str(card.get("id") or ""),
        "title": title,
        "category": str(card.get("category") or ""),
        "hook": hook,
        "words": {**counts, "total": total},
        "errors": errors,
        "warnings": warnings,
    }


def audit(payload: dict, now: dt.datetime | None = None, card_id: str | None = None) -> list[dict]:
    signals = payload.get("signals") if isinstance(payload, dict) else []
    results = []
    for card in signals if isinstance(signals, list) else []:
        if not isinstance(card, dict):
            continue
        if card_id and str(card.get("id")) != card_id:
            continue
        results.append(check_card(card, now=now))
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit PlaySignal scripts against the short-form checklist.")
    ap.add_argument("--data", default=str(DATA_FILE), help="path to data.json")
    ap.add_argument("--card", default="", help="audit only this card id")
    ap.add_argument("--now", default="", help="ISO timestamp to use for expiry checks")
    ap.add_argument("--strict", action="store_true", help="treat warnings as failures")
    ap.add_argument("--json", action="store_true", help="print JSON report")
    args = ap.parse_args()

    try:
        payload = json.loads(Path(args.data).read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[check] ERROR could not read data file ({type(exc).__name__})")
        return 1
    now = parse_dt(args.now) if args.now else None
    if args.now and now is None:
        print("[check] ERROR --now must be an ISO timestamp")
        return 1
    results = audit(payload, now=now, card_id=args.card or None)
    if not results:
        print("[check] no matching cards")
        return 1

    failed = [r for r in results if r["errors"] or (args.strict and r["warnings"])]
    if args.json:
        print(json.dumps({"checked": len(results), "failed": len(failed), "results": results}, indent=2, ensure_ascii=False))
    else:
        for r in results:
            if not r["errors"] and not r["warnings"]:
                continue
            status = "FAIL" if r["errors"] or (args.strict and r["warnings"]) else "WARN"
            print(f"[{status}] {r['id']} ({r['words']['total']}w): {r['hook'][:72]}")
            for item in r["errors"]:
                print(f"   error: {item}")
            for item in r["warnings"]:
                print(f"   warn:  {item}")
        clean = sum(1 for r in results if not r["errors"] and not r["warnings"])
        print(f"[check] {len(results)} cards checked, {len(failed)} failing, {clean} clean")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
