# PlaySignal Social Playbook

Goal: 3 short videos + carousels per day, built by `make_video.py` / `make_carousel.py`, pointing to clean short links on the PlaySignal short domain.

## Short-form checklist (non-negotiable gates)

Built from the Herk Edit Kit playbook. Every script, carousel, and post must pass these before it goes out.

### First-3-seconds gate
- Ask: in the first 3 seconds, is someone convinced they need to watch to the end? If not, rewrite the hook; do not decorate it.
- The hook must name the subject (game / show / studio) AND carry a concrete stake from the card facts: free, % off, price, deadline/date, chart rank, record number, or the specific twist. Lead with the subject and stake.
- It must work muted: a viewer reading only the hook (slide 1 on a carousel, the first spoken line on video) gets the point.
- Banned vague hooks: "is worth your attention", "is making waves", "here is what changed", "is back", "next week" without a date, "take note", "stay tuned", "here is the latest".
- Good / bad from the live feed: BAD "Mayfair Witches is back for Season 3 on AMC+ next week." -> GOOD "Mayfair Witches Season 3 premieres Monday, Dec 21 on AMC+." BAD "Atomic Heart: The Cube is a solo-friendly take on Destiny, per IGN." -> GOOD "IGN calls Atomic Heart: The Cube a solo-friendly take on Destiny."

### Human voice (how the copy should read)
- Write like a real person telling a friend about a deal, not a press release or a wiki. Use contractions (it's, you're, don't, won't), talk directly to "you", and mix one short punchy line with a normal sentence. Read it out loud in your head; if it sounds like an ad or a summary, rewrite it.
- Vary openings. Don't start every hook with "[Title] is...", every payoff with "That is..." or "It is...", or every CTA with "Open...".
- Hook: the exciting part the way a friend would text it (price, freebie, surprise, deadline). Context: explain what it is like the listener never heard of it, in one breath. Payoff: exact number or date plus one honest reaction you can back up from the facts. CTA: a natural nudge with where to tap and when it ends.
- Banned AI filler: "here's the thing", "let's dive in", "the clock is running", "worth noting", "whether you're a fan or not", "look no further", "in today's gaming world".
- Before -> after: "Red Dead Redemption 2 is 75% off on Steam right now." -> "Red Dead Redemption 2 is down to $14.99 on Steam, 75% off." | "The price is $14.99, down from $59.99, and the deal ends Jan 4." -> "You're paying $14.99 instead of $59.99, and the sale wraps up Jan 4." | "Open Epic Games Store and claim My Time at Sandrock before 11 AM ET." -> "Tap the link and claim it on Epic before 11 AM ET."
- The DeepSeek prompt in `update_data.py` carries these rules for future refreshes; `content_check.py` flags the banned filler and phrasing.

### Story spine (every video / carousel)
1. Hook: subject + stake (above).
2. Context: one credibility line, what it is and where/when. Do not repeat the hook's number.
3. Payoff: concrete price, date, deadline, rank, or twist, plus why it matters now. Close the promise made in the hook before the CTA.
4. CTA: one clear action. Show the resource first (`play-signal.org/<slug>` on slide 3 / pinned comment), then the action. Never promise a clickable link that is not live.
- Word budget for a ~30 second take: 68-84 words total, beats target 8-16 / 18-26 / 18-28 / 8-14. Cut filler, never facts.
- altHooks are genuinely different angles (deadline, price, twist), not paraphrases.

### Truthfulness
- Every number in a script (price, percent, date, year, count) must already exist in the card's facts, title, badge, deadline, or source description. Never calculate, round, or invent a number or result. `content_check.py` fails any script with a number that is not in the card data.
- Never post expired cards or cards whose unlock time already passed. Carousels now refuse to build them by default.

### Carousel layout and contrast (1080x1920)
- Phone-safe zone: text stays inside x 90-940 and y 130-1600, clear of the top status area, the right-hand action rail, and the bottom caption UI.
- Every text block over art is measured against the real pixels behind it (95th-percentile background brightness) and must reach 4.5:1 contrast. If not, the build adds a dark scrim until it passes. The measurements are written to `contrast.txt` next to the slides; a failed measurement exits non-zero.
- One consistent look per card: dark rounded scrim panels, accent bars, same caption colors across slides.
- Slide 1 = hook + title + deadline/price subline; slide 2 = eyebrow + title + up to 3 fact rows + one-line why; slide 3 = CTA pill + short link + title/meta, all inside the safe zone.

### Audio / video (make_video.py)
- Voice stays dominant; music bed around 11 dB under voice; SFX only on visible actions with a soft palette.
- Master near -14 LUFS, true peak at or below -1.5 dBTP, measured on the final encoded file. Never cut the last spoken word.

### Check commands
```powershell
py content_check.py                 # audit every card's pitch script; exit 1 on failures
py content_check.py --strict        # warnings count as failures
py content_check.py --card <id>     # audit one card
py make_carousel.py --index 0 --out carousel   # runs the checklist gate + contrast report
```
`make_carousel.py` blocks on expired cards, unverifiable numbers, em dashes/hashtags/cliches in the pitch, and writes `contrast.txt`. `--ignore-check` builds a private draft despite failures (never post as-is).

## Human voice scripts

- Pitch beats (hook, context, payoff, CTA) are written like a friend telling you about a deal: contractions, direct "you", varied sentence openings, one honest reaction in the payoff. The DeepSeek prompt in `update_data.py` enforces this and bans AI filler ("here's the thing", "the clock is running", "let's dive in", "look no further").
- `make_video.py` uses the card's `hook + context + payoff + cta` as the default voiceover script (`pitch_script`), so better copy flows straight into videos and calendars.
- Re-run `py content_check.py` after any copy change.

## Recording your own voiceover

Use your own take instead of TTS for any video:

```powershell
py make_video.py --id steam-1174180 --voice-file path\to\take.m4a --script "<exact words you recorded>" --force
```

- Queue JSON fields: `"voice_file"` (absolute path or relative to `~/Videos/playsignal`) and optional `"voice_words"`.
- When `voice_file` is set, TTS is skipped (`voice`, `rate`, `pitch` are ignored). The recording is normalized to mono 48k, delayed by `LEAD`, loudness-normalized to -14 LUFS with the same music/SFX mix as TTS builds.
- Caption timing: pass `--voice-words words.json` (same shape as `vo.json`: list of `{w, s, e}`) for exact alignment. Otherwise the script tries local `faster-whisper` (`base.en`); if it is not in the active Python, set `PLAYSIGNAL_WHISPER_PYTHON` to a Python that has it and optionally `PLAYSIGNAL_WHISPER_DIR` to a model cache folder. If neither is available it falls back to estimated timing and prints a warning — check `captions-*.srt` before posting.
- If the aligned word count is far from the script word count, the build prints a warning that captions may not match.
- Recording tips: record the whole script in one take, leave small breaths at punctuation, hit the first words cleanly, keep a steady distance from the mic. The post-kit records `Voice source: recorded (...)`.

## Audio library: music + SFX (YouTube Audio Library main, Freesound backup)

Layout under `~/Videos/playsignal` (override the root with `PLAYSIGNAL_AUDIO_DIR`):

- `music/tracks/` — music files (existing CC0/CC-BY tracks stay here).
- `sfx/` — sound effects. Filenames start with a role prefix: `whoosh_*`, `tap_*`, `chime_*`, `click_*` (a file named exactly `whoosh.wav` also works). Multiple variants are rotated deterministically per card.
- `audio-library.json` — provenance manifest (source, license, attribution, URL).
- `AUDIO_CREDITS.md` — generated human-readable credits.

### YouTube Audio Library (main music + SFX source)
- In YouTube Studio > Audio Library, download tracks/SFX (logged in). Register each file so credits and post kits stay accurate:

```powershell
py audio_tools.py add --kind music --file "C:\Downloads\track.mp3" --title "Track Title" --artist "Artist" --source youtube-audio-library --license "YouTube Audio Library (attribution not required)"
py audio_tools.py add --kind sfx --role whoosh --file "C:\Downloads\whoosh.mp3" --title "Soft Whoosh" --source youtube-audio-library --license "YouTube Audio Library"
```

- License notes: YouTube Audio Library tracks are copyright-safe on YouTube (no Content ID claims there). "Attribution not required" tracks are oriented to YouTube use and are a grey area on TikTok/Instagram; Creative Commons (CC-BY) library tracks can travel off-platform with the exact credit in the description; YouTube's guarantee does not cover other platforms. For multi-platform posts prefer CC-BY (credited) or CC0 sounds. Always keep the license label in the manifest.
- Slot music defaults: morning `8bit Bossa.mp3`, midday `montage-music-20130526@200928.ogg`, evening `Superhero_fullmix_0.ogg`. Drop a chosen YouTube Audio Library track into `music/tracks/` under the exact default filename, or set `"music"` in the slot queue JSON.

### Freesound (SFX backup)
- Prefer CC0 (no credit needed) or CC BY (credit required); avoid Creative Commons Attribution NonCommercial (CC BY-NC) if the content is monetized. Save the sound page URL and creator.
- Manual path: download from freesound.org, then register:

```powershell
py audio_tools.py add --kind sfx --role chime --file "C:\Downloads\chime.wav" --title "Warm Chime" --artist "Creator" --source freesound --license "CC0 1.0" --source-url "https://freesound.org/s/1234/" --attribution "Chime by Creator (freesound.org/s/1234/) CC0"
```

- Helper path (downloads high-quality previews, no OAuth): set `FREESOUND_API_KEY` in the environment (never commit it), then:

```powershell
py audio_tools.py freesound --query "soft air whoosh" --role whoosh --license CC0 --max 3
py audio_tools.py freesound --query "warm notification chime" --role chime --license CC-BY --max 2
```

- Only CC0 and CC BY filters are accepted; CC-BY-NC is rejected. Original-quality downloads need OAuth on freesound.org. Freesound's free API terms are non-commercial; commercial API use needs an agreement with Freesound, while manual site downloads followed by `audio_tools.py add` follow each sound's license.
- CC-BY credits are generated automatically in `AUDIO_CREDITS.md`; each post kit lists the music credit and every SFX cue with its credit.

### SFX and music mixing in make_video.py
- Default SFX cues follow visible actions only: soft tap when the card lands (~0.18s), air whoosh on the scene change to mid art/trailer (`t=intro`), warm chime when the end card lands (`t=intro+mid`). Missing role files are skipped.
- Controls: `--no-sfx`, queue `"sfx": false`, `"sfx_volume": 0.30` (tap 0.75x, chime 1.05x), `--no-music` / queue `"music": null`, `"music_volume": 0.12`.
- Palette guidance: soft taps, dry clicks, paper/air whooshes, one warm tone. No laser zaps, pitch-drop plops, sci-fi chirps, or a whoosh on every cut. Voice stays dominant; music bed sits well under it; final master around -14 LUFS and <= -1.5 dBTP.
- Inspect: `py audio_tools.py list`, `py audio_tools.py credits`.

## Short-link system (single source of truth)

- Base URL: `PLAYSIGNAL_BASE_URL` (repo Variable / local env), default `https://play-signal.org`. Change that one value, run `python build_short_links.py --write-cname`, and every generated page, overlay, post kit, calendar, and site meta tag switches domains.
- Per-deal landing pages: `play-signal.org/<slug>` — e.g. `play-signal.org/spyro`, `play-signal.org/ted`, `play-signal.org/mystery`. Each is a static page with its own title/OG/Twitter metadata, PlaySignal branding, the deal card and big store CTA ("Open on Steam" / "Claim on Epic") at the top on mobile, one-line "what this is", affiliate disclosure, privacy and contact links. The store button goes straight to the official store — no redirect chains.
- Category hubs: `play-signal.org/steam`, `/free` (`/epic` alias), `/streaming`, `/patches`.
- Platform entry redirects (for bios/story links; one hop, UTMs live on the redirect, never in displayed text):
  - `play-signal.org/tiktok` → hub with `utm_source=tiktok&utm_medium=bio`
  - `play-signal.org/youtube` → hub with `utm_source=youtube&utm_medium=bio`
  - `play-signal.org/instagram` → hub with `utm_source=instagram&utm_medium=bio`
- `links.json` is the slug registry (card id → stable slug). Slugs never move while a deal stays live; ended deals keep their page with a "Deal ended — see live deals" notice.
- Tracking: landing pages emit `page_view`, `outbound_click`, and `internal_click` events (localStorage `eh_clicks_v1` by default; Plausible/gtag/dataLayer/`eh-analytics-endpoint` if configured) and append UTM tags to outbound store links on click. Nothing ugly is shown in comments, captions, or overlays.
- Never paste the old `coda-uma.github.io/playsignal/?utm...#signal-...` style URL into public posts. Use the short link and let the page handle attribution.

## Channel matrix

| Platform | Handle / name | Format | Link placement | Status / next step |
| --- | --- | --- | --- | --- |
| TikTok | @playsignal0 | 9:16 photo carousels + videos | End-card overlay shows `play-signal.org/<slug>`; pinned comment carries caption line + `play-signal.org/<slug>`. Bio link only if clickable. | Live, 0 followers. Carousel automation 3x/day. Check in-app whether a free Business account unlocks website-in-bio before 1k; switch only with approval. |
| YouTube Shorts | @PlaySignal (claim handle if free) | 9:16 vertical, <=60s, title ends with `#Shorts` | Description line 1 = `https://play-signal.org/<slug>`; pinned comment = same link. | Create channel/branding via logged-in Google account, upload 3/day using post kits. |
| Instagram Reels | @playsignal0 (match TikTok if free) | 9:16 Reels, cover frame from storecard | Bio link = `https://play-signal.org/instagram`; Story link sticker = `https://play-signal.org/<slug>`; feed captions are not clickable. | Create/convert to professional account, cross-post same video + caption. |
| Snapchat Spotlight / Pinterest | optional | 9:16 Idea Pins / Spotlight | Short deal link in description where clickable. | Only after TikTok + Shorts + Reels are stable. |

### Profile copy (all platforms)
- Name: `PlaySignal — Free Games & Deals`
- Bio: `Free game drops, Steam deals & streaming picks, checked daily. 3 posts a day.`
- Bio link (once clickable): `https://play-signal.org/tiktok` (use `/youtube` and `/instagram` on those profiles — the redirects handle channel tracking).
- Avatar/banner: reuse `og-image-v2.png` / branded orange-on-dark style.

## Platform CTA copy (post kits generate this automatically)

- **TikTok:** Don't promise a clickable bio or comment URL while the account has no website-in-bio slot. Say "Link in the pinned comment" and show `play-signal.org/<slug>` on the end-card overlay and in the pinned comment. If a free Business account unlocks website-in-bio and the link is visibly clickable, set `PLAYSIGNAL_TIKTOK_BIO_ACTIVE=1` so kits switch the note to the live bio link.
- **YouTube Shorts:** Short link is line 1 of the description (`https://play-signal.org/<slug>`) and repeated in the pinned comment. Title ends with `#Shorts`.
- **Instagram Reels:** Feed captions are not clickable. Put `https://play-signal.org/instagram` in the profile bio (once the account has the link field) and add the deal link with the Story Link sticker — text `play-signal.org/<slug>`. Story sticker instructions are included in every post kit.

## Daily slot schedule (America/New_York)
| Slot | Build time | Content preference | Music |
| --- | --- | --- | --- |
| morning | 09:00 ET | Epic free / mystery drop | 8bit Bossa.mp3 |
| midday | 12:00 ET | Steam deal (before 1 PM ET expiries) | montage-music-20130526@200928.ogg |
| evening | 18:30 ET | Streaming pick | Superhero_fullmix_0.ogg |

## Automation already set up
- `PlaySignal video morning` — cron `0 9 * * *` America/New_York — runs `daily_video.py --slot morning` → `make_video.py --auto --slot morning`.
- `PlaySignal video midday` — cron `0 12 * * *` America/New_York — `--slot midday`.
- `PlaySignal video evening` — cron `30 18 * * *` America/New_York — `--slot evening`.
- `daily_video.py` pulls, refreshes stale data safely, regenerates `CONTENT_CALENDAR.md` + short-link pages/`links.json` (`build_short_links.py`), then builds the slot video. Tracker: `~/Videos/playsignal/video-built.json` (prevents duplicate card+date+slot).
- Queue overrides: `~/Videos/playsignal/queue/YYYY-MM-DD-<slot>.json`.
- GitHub Actions refresh (every 6h) also runs `build_short_links.py` and commits `data.json`, `CONTENT_CALENDAR.md`, `links.json`, and generated short-link pages.

## On-the-fly edits
Edit the queue file for the slot (or pass flags) and rerun with `--force`:

```powershell
py make_video.py --auto --slot midday --force
py make_video.py --id steam-996580 --script "..." --hook "..." --cta "LINK IN PINNED COMMENT" --short-slug spyro --force
py make_video.py --auto --slot evening --no-music --force
py daily_video.py --slot midday --force
py make_carousel.py --index 2 --out carousel --short-slug spyro
py make_calendar.py
py build_short_links.py
```

Queue JSON fields include all previous overrides plus `short_slug` (changes `play-signal.org/<slug>` in the overlay and post kit without touching the registry default).

Everything is plain JSON/Python/ffmpeg; a rebuild takes ~15-30s. Keep the previous `.mp4.bak` until the new file is verified.

## YouTube upload metadata template
- Title: `<hook / deal>` + ` #Shorts` (under 100 chars, lead with game + discount/free).
- Description:
  ```
  https://play-signal.org/<slug>
  <caption body>
  #Shorts #gaming #gamingdeals <platform tags>
  ```
- Visibility: Public. Category: Gaming. Audience: not made for kids.
- Playlist: `Daily Deals` (auto-add each upload).

## Safety / success rules
- Never post expired deadlines: check `expires` against now before publishing; Steam deals ending 1 PM ET must go out before 1 PM ET.
- Never claim a bio link is clickable before the platform shows the link field is live (TikTok under 1k followers generally has no website-in-bio unless the app shows otherwise). Until then use the short domain in the overlay and pinned comment, and never write "click the link in bio".
- Keep at least 9:16 1080x1920, <=60s, audio normalized around -14 LUFS.
- One card per slot per day; do not repeat the same card id within 36h.
- Run `python build_short_links.py --check` after data refreshes; it verifies every active deal has a page with canonical + OG metadata + CTA.
