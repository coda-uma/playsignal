# PlaySignal Voice Guide (TikTok / Shorts VO and spoken copy)

The spoken scripts should sound like the owner talking to his chat at 2am — not like an ad read.
`default_script()` in `make_video.py` follows these rules; use the same guide when writing
`script` / `hook` overrides in a queue JSON or CLI flag.

## Rules

1. **Straight to the point.** Short form = hook, deal, why, deadline, CTA. No intro, no "welcome back", no "in today's video".
2. **Cold open on the deal, like a headline.** First sentence = title + discount/free + where ("Red Dead Redemption 2 is 75 percent off on Steam."). No "Yo Chat", no spoken "Hot take:" label, no throat-clearing before the value lands. (Locked 2026-12-20 — see `SCRIPT_CATALOGUE.md`.)
3. **One reason it matters — one line max.** A sharp, human half-sentence beats a pasted store description. The generator asks DeepSeek for ONE grounded "why" line (≤12 words single, ≤8 roundup); offline it falls back to the card's cleaned `why` (store shouting + filler dropped). Never read a whole blurb.
4. **Deadline, plainly.** "Ends January 4." / "Claim it before Sunday, December 20 at 11 a.m. Eastern." No "hurry!", no "act fast".
5. **No dollar prices in text.** Don't read out or overlay exact prices (`$14.99`, `was $59.99`, `just 15 dollars down from 60`) — it feels scammy. Lead with **percent off / free + where + deadline**: "75 percent off on Steam right now", "free on Epic until Sunday, December 20". (Discount % and free are fine; hard price tags are not.)
6. **CTA is always the same:** "Link in bio." Never "click the link in the bio below" or "check the PlaySignal website".
7. **Sound like a person.** Contractions, fragments, "right now", "nobody knows what it is yet", "add it to the watchlist" are all fine.
8. **One real punch per script MAX — zero when it doesn't fit.** Swear at the peak like a person, not every sentence: "Are you fucking kidding me?", "That's a fucking no-brainer.", "Fuck yeah, grab it.", "Cheap as hell." Don't sand the profanity off into LinkedIn copy, but never stack two punches ("Are you fucking kidding me?" AND "The fuck?!" in one deal_alert is retired). Streaming gets none. The validator counts profane sentences and rejects >1.
9. **Opinion when true.** "That's actually insane." / "Cheap as hell." / "That's a no-brainer." If the deal is mid, just state the facts.
10. **Length (hard caps, enforced in code):** 12–16 seconds total for a single-deal video, 20–24 seconds total for a roundup. One idea per breath. `script_engine.validate_script()` rejects anything over cap.

## Rotate phrasing

The same category runs 3x a day, so `default_script()` rotates 2–3 variants per category by day.
When writing override scripts, don't reuse yesterday's punchline verbatim.

## Signature cadence (legacy flavor — NOT the default anymore)

> Dec 20 2026 note: the generator cold-opens on the deal now (see rule 2 + `SCRIPT_CATALOGUE.md`).
> The cadence below is kept as a reference for manual `--script` / queue overrides where the
> "Yo Chat + disbelief" energy fits; generated scripts no longer use it as the default.

> "Yo Chat, Cyberpunk 2077 is 70 percent off on Steam right now! Are you fucking kidding me? An open-world, action-adventure RPG set in the dark future of Night City. Cyberpunk 2077 is 70 percent off?! Just like that?! after the edgerunners 2 update too?! the FUCK?! *whisper* Ends January 4. Link in bio."

Beats: "Yo Chat," → hook (title + % off + where) → disbelief question → short game line → re-hook "…is [X]% off?! Just like that?!" → optional card-specific beat (`hype`) → "The fuck?!" → whispered deadline + "Link in bio."

- Card-specific beats (like "after the Edgerunners 2 update too?!") go in the queue JSON as `"hype": "..."` or the CLI flag `--hype "..."`; `default_script()` drops them in before "The fuck?!".
- The whisper is applied automatically at render time: the closing "Ends <deadline>. Link in bio." is whispered (no `*whisper*` markup needed in the script text).

## Theme accents (voice matching)

When a card has an unmistakable regional/country theme, match the voice instead of using the daily rotation (queue/CLI `voice`, `rate`, `pitch` still override):

- **Southern drawl / western** (`red dead`, `redemption`, `outlaw`, `cowboy`, `frontier`, `heartland`, `western`, `saloon`, `sheriff`...): `en-US-AndrewNeural` slowed to `-8%` and pitched `-6Hz` for a weathered country drawl. Edge TTS has no dedicated Southern US voice, so this is the closest warm/deep male read — keep it for country/western cards (Red Dead Redemption 2 etc.).
- **British themes** (`hogwarts`, `harry potter`, `sherlock`, `peaky blinders`, London/England...): `en-GB-OliverNeural`.
- **Australian themes** (`mad max`, `outback`, `australia`...): `en-AU-WilliamMultilingualNeural`.
- **Irish themes** (`irish`, `ireland`, `dublin`...): `en-IE-ConnorNeural`.
- **Canadian themes** (`canada`, `toronto`...): `en-CA-LiamNeural`.

Don't fake an accent when the theme is generic — daily voice rotation wins. Match the main character's vibe where the card makes it obvious.

## Running bit (Red Dead Redemption 2 / RDR1 footage)

When RDR2 uses RDR1 gameplay footage (fine, it's close enough), own the joke in the VO: "By the way, I know the game's Red Dead one. I'm not a fucking idiot." The render hard-cuts the VO mid-`idiot` and immediately drops into the whispered "Ends <deadline>. Link in bio." — no pause, no tail of the word. `make_voice` still triggers the hard-cut whenever a script contains "not a fucking idiot" before the closing tail.

> Dec 20 2026: auto-insertion of this aside was removed from `apply_overrides` (audit: 4.5s of filler + a second swear aimed at nobody). Only add it manually in a queue override if the footage really is RDR1.

## Say this

- "Yo Chat," · "right now" · "Are you fucking kidding me?" · "Just like that?!" · "The fuck?!" · "cheap as hell" · "hell yeah" · "on the house" · "yours to keep forever" · "add it to the watchlist" · "that's a no-brainer" · "nobody knows what it is yet"

## Not this

- "Get ready, gamers!" · "Don't miss out!" · "Hurry, limited time!" · "Act fast" · "Unleash" · "Elevate" · "game-changer" · "Welcome back" · "Let's dive in" · full store marketing paragraphs · flat listless delivery.

## Examples (good)

- Steam: "Yo Chat, Cyberpunk 2077 is 70 percent off on Steam right now! Are you fucking kidding me? An open-world, action-adventure RPG set in the dark future of Night City. Cyberpunk 2077 is 70 percent off?! Just like that?! The fuck?! Ends January 4. Link in bio."
- Steam (western theme): "Yo Chat, Red Dead Redemption 2 is 75 percent off on Steam right now! Are you fucking kidding me? Arthur Morgan and the Van der Linde Gang are outlaws on the run. Red Dead Redemption 2 is 75 percent off?! Just like that?! Ends January 4. Link in bio." — delivered with the slowed southern drawl voice.
- Free (Epic): "1000xRESIST is free right now on Epic Games Store! Claim it before Sunday, December 20 at 11 a.m. Eastern and it's yours forever. Hell fucking yes. Link in bio."
- Mystery drop: "Ugh, the waiting is bullshit. Epic's next mystery game unlocks Sunday, December 20 at 11 a.m. Eastern and stays free for 24 hours only. Nobody knows what it is yet. Link in bio."
- Streaming: "Anne Rice's Mayfair Witches hits AMC+ December 21! [one short line] Hell yeah, add it to the watchlist. Link in bio."
