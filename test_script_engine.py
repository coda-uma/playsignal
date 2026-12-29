"""Offline checks for the facts-first script engine. Run: py test_script_engine.py"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import make_video as mv          # noqa: E402
import script_engine as se       # noqa: E402

DATA = json.loads((ROOT / "data.json").read_text(encoding="utf-8"))
CARDS = DATA.get("signals") or []


def profane_sentences(script: str) -> list[str]:
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", script) if s.strip()]
    return [s for s in sents if se.PROFANITY_RE.search(s)]


def check_single(card: dict, fmt: str) -> str:
    script = mv.default_script(card, fmt=fmt)
    problems = se.validate_script(script, [card], kind="single")
    assert not problems, f"{card['id']} [{fmt}] -> {problems}\n  {script}"
    assert len(profane_sentences(script)) <= 1, f"too many punches: {script}"
    assert script.lower().count("link in bio") == 1, script
    assert script.endswith("Link in bio."), script
    assert se.estimate_seconds(script) <= se.SINGLE_MAX_VO_SECONDS + 0.05, (se.estimate_seconds(script), script)
    title = se._spoken_title(card.get("title") or "")
    if card.get("category") in ("steam", "free", "streaming") and not (
        card.get("category") == "free" and str(card.get("badge") or "").upper() == "NEXT UP"
    ):
        assert title.lower() in script.lower(), f"cold-open title missing: {script}"
        first_sentence = script.split(".")[0]
        assert re.search(
            r"\b\d+ percent off\b|free|hits|just hit|number (?:one|two|three|four|five|\d+) movie|number \w+ on|on sale",
            first_sentence, re.I,
        ), (
            f"first sentence does not carry the deal: {script}"
        )
    return script


def main() -> int:
    checked = 0
    for card in CARDS:
        cat = card.get("category")
        if cat not in ("steam", "free", "streaming"):
            continue
        for fmt in se.VALID_FORMATS:
            check_single(card, fmt)
            checked += 1
        # cold open is the deal, not a label
        deal = mv.default_script(card, fmt="deal_alert")
        assert not deal.startswith(("Yo Chat", "Hot take", "Price check", "Hot take:")), deal
        assert "…" not in deal and "..." not in deal, deal
    print(f"[ok] {checked} single scripts across {len(CARDS)} cards / {len(se.VALID_FORMATS)} formats pass the catalogue validator")

    by_id = {c["id"]: c for c in CARDS}
    triples = [
        ("steam-1174180", "tv-59249-2026-12-21", "steam-3764200"),   # Dec 20 midday roundup
        ("steam-1174180", "epic-72467132b3e742c79481a79eaf6c9acc", "tv-59249-2026-12-21"),
        ("steam-1091500", "tv-48830-2026-12-22", "steam-1086940"),
    ]
    for ids in triples:
        cards = [by_id[i] for i in ids if i in by_id]
        if len(cards) < 2:
            continue
        script = mv.roundup_script(cards)
        problems = se.validate_script(script, cards, kind="roundup")
        assert not problems, f"roundup {ids} -> {problems}\n  {script}"
        assert len(profane_sentences(script)) <= 1, script
        assert script.endswith("Link in bio."), script
        assert script.lower().count("link in bio") == 1, script
        est = se.estimate_seconds(script)
        assert est <= se.ROUNDUP_MAX_VO_SECONDS + 0.05, (est, script)
        assert not script.startswith("Yo Chat"), script
        print(f"[ok] roundup {est:.1f}s vo: {script}")

    # LLM 'why' sanitizer: good line accepted, rule-breakers rejected
    rdr = by_id["steam-1174180"]
    good = se.clean_llm_why("Arthur Morgan and the Van der Linde Gang are outlaws on the run.", 14, rdr)
    assert good == "Arthur Morgan and the Van der Linde Gang are outlaws on the run.", good
    rejects = [
        "Red Dead Redemption 2 is a western masterpiece.",
        "It's 15 dollars for a huge open world.",
        "75 percent off for outlaw Arthur Morgan.",
        "Set in 1899 with Arthur Morgan and the gang.",
        "An epic thrilling unforgettable open-world adventure with Arthur Morgan.",
        "Unleash the wild west with Arthur Morgan.",
        "Great outlaw story. Link in bio.",
        "A fully voiced dog companion named Biscuit joins Arthur.",
        "Arthur Morgan is a cowboy. The Van der Linde Gang rides horses. Shit this is good, fuck yeah, hell yes.",
    ]
    for raw in rejects:
        out = se.clean_llm_why(raw, 14, rdr)
        assert out == "", f"should reject: {raw!r} -> {out!r}"
    print("[ok] LLM why-line sanitizer accepts grounded lines and rejects title/price/percent/digit/filler/ungrounded ones")

    # With a mocked LLM line the script uses it, stays in cap, still validates
    orig = se._request_llm_why
    orig_load, orig_save = se._load_cache, se._save_cache
    try:
        se._load_cache = lambda: {}
        se._save_cache = lambda cache: None
        se._request_llm_why = lambda card, max_words, log=None: (
            "Arthur Morgan and the Van der Linde Gang are outlaws on the run." if card.get("id") == "steam-1174180" else ""
        )
        script = se.build_single_script(rdr, fmt="deal_alert", helpers=mv._script_helpers(), log=None)
        assert "outlaws on the run" in script, script
        assert not se.validate_script(script, [rdr], kind="single"), script
        assert se.estimate_seconds(script) <= se.SINGLE_MAX_VO_SECONDS + 0.05, script
        print(f"[ok] mocked LLM why line used + valid ({se.estimate_seconds(script):.1f}s): {script}")
    finally:
        se._request_llm_why = orig

    # Offline fallback never throws even if the real network call blows up
    orig_urlopen = se.urllib.request.urlopen
    orig_key = se.os.environ.get("DEEPSEEK_API_KEY")
    orig_load, orig_save = se._load_cache, se._save_cache
    try:
        se._load_cache = lambda: {}
        se._save_cache = lambda cache: None
        se.os.environ["DEEPSEEK_API_KEY"] = "offline-test-placeholder"
        def _boom(*a, **k):
            raise OSError("simulated network failure")
        se.urllib.request.urlopen = _boom
        script = se.build_single_script(rdr, fmt="deal_alert", helpers=mv._script_helpers(), log=None)
        assert not se.validate_script(script, [rdr], kind="single"), script
        assert "outlaws on the run" in script, script
        print(f"[ok] network exception falls back to card copy safely: {script}")
    finally:
        se.urllib.request.urlopen = orig_urlopen
        se._load_cache, se._save_cache = orig_load, orig_save
        if orig_key is None:
            se.os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            se.os.environ["DEEPSEEK_API_KEY"] = orig_key
        se._request_llm_why = orig
        se._load_cache, se._save_cache = orig_load, orig_save

    print("ALL SCRIPT ENGINE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
