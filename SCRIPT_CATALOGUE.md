# PlaySignal Script Catalogue

Living record of what we decided, what worked, and what failed — so every correction
becomes a lasting rule (not a one-off edit). Spoken/caption voice rules stay in
`VOICE_STYLE.md`; this file is the **decision log + evidence** for the script generator
(`script_engine.py`, called from `make_video.py`).

How to use it:
- New decision → append a dated row to **Locked rules** and flip the old rule to `retired`.
- New shipped example (good or bad) → add it to **Worked / Flopped** with the date + link/card id.
- A rule only enters code when it can be checked (validator gate or template change).

## Locked rules (2026-12-20, script-engine rewrite)

| # | Rule | What it means in code | Why we picked it |
|---|------|-----------------------|------------------|
| 1 | **Cold open on the deal** | First sentence is title + discount/free/where. No "Yo Chat", no "Hot take:" spoken label, no `.4s` label card before the value. | Audit: every video burned 1–3s on a label before the hook; deal hunters want the number in <1s. |
| 2 | **Hybrid copy: templates own facts, LLM writes the "why"** | Hard facts (title, % off, deadline, CTA) come from templates so they cannot hallucinate. Optional DeepSeek call writes ONE ≤12-word (single) / ≤8-word (roundup) human "why" line, grounded in the card's own copy, filtered by `clean_llm_why()`. Offline/failure → card's cleaned `why` (promo shouting + filler dropped). | Audit: pasted store blurbs (Cyberpunk's 13s Steam description), mangled prices, truncated sentences. Hybrid gives natural cadence without trusting the model with dates/prices. |
| 3 | **One punch max, zero when it doesn't fit** | At most one profane sentence per script (validator counts sentences). Streaming gets none (watchlist line is the close). Punch is dropped before facts when the runtime cap is hit. | Audit: "Are you fucking kidding me?" + "The fuck?!" in one deal_alert violated our own rule 8; "Shit, add it to the watchlist" read as stapled-on. |
| 4 | **Hard runtime caps** | Single: 12–16s total (vo estimate ≤15.0s + ~1s lead/tail). Roundup: 20–24s total (vo ≤22.9s). Enforced in `script_engine.validate_script()`. | Audit: singles ran 15–31s, roundups 29–31s, with repeated facts eating the middle. |
| 5 | **No repeats / no truncation / no dollar prices** | Validator flags near-duplicate sentences (Jaccard ≥0.6 or containment ≥0.85), `…`/`...` endings, `$`/`dollars`, missing title/discount/deadline, >1 CTA, filler phrases, marketing words. Failed script → facts-only fallback + `[script] WARN` log. | Audit: "It hits Apple TV #1 MOVIE. At No. 1 on the Apple TV top-movie chart.", "heir to a family of…", "just 14.99 dollars down from 59.99 dollars. 99 instead of $59.99." |
| 6 | **No forced RDR2 aside** | The auto-injected "I know the game's Red Dead one. I'm not a fucking idiot." was removed from `apply_overrides`. `make_voice` still supports the hard-cut if a queue script adds it manually. | Audit: 4.5s of filler + a second swear aimed at nobody; it also broke the one-punch rule. |
| 7 | **Roundup: no bookend repeat** | Header "Three live deals right now." (compact: "Three live deals."), fact beats, `Link in bio.` footer — the old "Three live deals. [punch]. Link in bio." echo is gone. Compact mode shortens claim dates ("Sunday at 11 a.m. Eastern") and elides a repeated "on Steam" only when the cap demands it. | Audit: Dec 20 roundup was 28.6s with "three live deals" said twice and "Shit, these are good." as filler. |

Retired: "Yo Chat" opener as default, "Hot take:" spoken prefix, 2+ punches per script, 25–35s roundups.

## Worked / Flopped (evidence log)

| Date | Card | Verdict | Line / issue |
|------|------|---------|--------------|
| 2026-12-19 | Red Dead Redemption 2 (manual) | ✅ Worked | "Skipping Red Dead Redemption 2 at 75 percent off on Steam should be illegal." — a real opinion, deal facts inside it. |
| 2026-12-19 | RDR2 why beat | ✅ Worked | "Arthur Morgan and the Van der Linde Gang are outlaws on the run." — concrete, sets the world in one line. |
| 2026-12-20 | RDR2 | ❌ Flopped | "By the way, I know the game's Red Dead one. I'm not a fucking idiot." — filler tangent, 4.5s, second swear. |
| 2026-12-19 | I Play Rocky | ❌ Flopped | "It hits Apple TV #1 MOVIE. At No. 1 on the Apple TV top-movie chart." — same fact twice; chart cards now skip the "why". |
| 2026-12-19 | Cyberpunk 2077 | ❌ Flopped | 13s verbatim Steam blurb ("…obsessed with power, glamor, and ceaseless body modification.") + "18 dollars / 60 dollars" vs facts $17.99/$59.99. |
| 2026-12-19 | 1000xRESIST | ❌ Flopped | "Hell fucking yes!" tacked onto a plain deadline sentence. |
| 2026-12-20 | Roundup | ❌ Flopped | "Three live deals. Shit, these are good." + header echo; 28.6s. |
| 2026-12-18 | Mayfair Witches | ❌ Flopped | Shipped truncated: "…heir to a family of… Link in the pinned comment." Validator now rejects ellipses + wrong CTA. |
| 2026-12-18 | Red Dead Redemption 2 | ❌ Flopped | "just 14.99 dollars down from 59.99 dollars. 99 instead of $59.99." — double-spoken price. |

## Template cheat sheet (`script_engine.py`)

- Single structure: `[cold-open fact sentence] + [why ≤12 words, optional] + [hype, optional] + [one punch, optional] + [deadline/claim line] + Link in bio.`
  - Steam hooks: `{title} is {disc} on Steam.` · hot_take `Skipping {title} at {disc} on Steam should be illegal.` · sign `…If you haven't played it, this is your sign.` · price_check `{title} on Steam: {disc} right now, chat.` · my_pick `{title}, {disc} on Steam. That's my pick this week.` · last_chance `{title} is {disc} on Steam, and it ends {deadline}.` · would_you `Would you pay full price for {title} when it's {disc} on Steam?`
  - Free: `{title} is free on {brand}.` + `Claim it before {claim} and it's yours forever.` · NEXT UP mystery: `Epic's next mystery game unlocks {unlocks} and stays free for {window}. Nobody knows what it is yet.`
  - Streaming: date → `{title} hits {brand} {when}.` / today-tonight-tomorrow → `{title} is on {brand} {tonight}.` / chart rank → `{title} is the number one movie on {brand}.` (no why on chart cards). Close: `Add it to the watchlist.` (no swear punch).
- Roundup: `Three live deals right now.` + `One: … Two: … Three: …` + optional one punch + `Link in bio.` Greedy trim: full why → 8 → 5 → 3 → 0 words → compact beats → drop punch, first variant under cap wins.
- Runtime estimator: `len(text)/10.9 + 0.07 per comma + 0.16 per sentence end` (calibrated on Ana +12%).

## LLM "why" line

- Provider: DeepSeek chat completions (`DEEPSEEK_API_KEY`, `DEEPSEEK_MODEL` default `deepseek-flash`, `DEEPSEEK_BASE_URL`). Key is read from env or `entertainment-hub-auto/.env` (gitignored) — same key `update_data.py` uses.
- No key / HTTP error / timeout (15s) / invalid output → silent fallback to the card's cleaned `why`; output is cached by card+copy hash in `.script-cache.json` (gitignored).
- `clean_llm_why()` rejects: digits, `$`, `%`, "percent off", title restatement, "Link in bio", swearing, exclamation spam, banned filler, truncation, >max words without a clause cut, <4 words, and <45% token overlap with the card's own why/facts.
- Note: setting `DEEPSEEK_API_KEY` also lets `update_data.py` run its normal AI copy pass, which improves the `why` fields that the offline fallback reads.

## Verification

`py test_script_engine.py` — offline; checks all cards × 7 formats against the validator,
3 roundup triples, the LLM sanitizer accept/reject cases, a mocked LLM line under cap,
and a simulated network failure falling back to card copy.

## Next rounds (still open from the audit)

1. Split layout is broken for 16:9 gameplay in 9:16 (huge black bands) — fix or drop from rotation.
2. Stats wiring: `layout-scores.json` / `format-scores.json` show `measuredPosts: 0` — auto rotation is blind. Hook `video_stats.py` output into the score files so rotation learns.
3. Caption/SRT chunking breaks mid-phrase ("hits AMC / + December 21") and leaves ~0.7s gaps; also the 0.4s dead lead-in before first word.
4. Roundup overlay title collides with poster wordmark; end-card link text too small to read on a phone.
5. Tech Deals Daily feed (Slickdeals URLError) and the TTS 1006 retry/fallback voice for the morning slot — reliability, not script quality.
