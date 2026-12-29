# PlaySignal Social Playbook

Goal: 3 short videos + carousels per day, built by `make_video.py` / `make_carousel.py`, pointing to clean short links on the PlaySignal short domain.

Spoken voiceovers and overrides follow `VOICE_STYLE.md` (owner's voice: straight to the point, casual, one punch per script). `default_script()` in `make_video.py` implements it.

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

## Content formats, layouts & performance loop

Goal: post a variety of content types *and* looks, learn which works, then keep the winning formula. Two independent axes: **formats** change what the video says (`content_formats.py`), **layouts** change how it looks (`content_layouts.py`).

- **Formats** (chosen per build in `content_formats.py`, tagged in `video-built.json` + post-kit `Format:` line + `video-posted.json`):
  - `deal_alert` — signature "Yo Chat" hype callout (default; keeps the category pill)
  - `hot_take` — opinion-first framing, pill `HOT TAKE`
  - `this_is_your_sign` — "If you haven't played X, this is your sign" mini-review, pill `WORTH IT?`
  - `price_check` — deadpan numbers-first framing (Steam/free only), pill `PRICE CHECK`
  - `my_pick` — first-person weekly pick ("If I had to spend my own money..."), pill `MY PICK`
  - `last_chance` — deadline urgency framing (Steam/free only), pill `LAST CHANCE`
  - `would_you` — question hook that invites comments ("Would you pay X for...?"), pill `WOULD YOU?`
- **Layouts** (chosen per build in `content_layouts.py`, tagged in `video-built.json` + post-kit `Layout:` line + `video-posted.json`):
  - `stack` — current default: hook card → mid art/gameplay clip → end card.
  - `fullbleed` — edge-to-edge gameplay/art for the whole video, giant kinetic hook title up top, big `% OFF` / `FREE` stamp, captions at the bottom (no card frames). Text slides/bobs in, then the big text/scrim clears after the first few seconds (~4s) so the clip plays clean with captions only.
  - `split` — media fills the top half, persistent dark data panel on the bottom (format pill, date, title, giant discount/free stamp, detail line, logo) with captions inside the panel.
  - `countdown` — deadline-urgency full-bleed look (auto for steam/free): animated orange `ENDS <deadline>` band (or `CLAIM BY` for free games) sliding in up top using the real card deadline, kinetic title under it, punch-in discount/free stamp + detail line, captions at the bottom. The band/title/stamp/scrim **clear after the first few seconds** (~4s, per-video `24%` capped 2.6–4.8s) so the gameplay/art plays clean with captions only. No invented countdown timers and **no dollar prices on overlay** — only `% OFF`, `FREE`, `ON STEAM`, deadline.
  - `roundup` — 2–3 live deals from `data.json` in one video (target ≤~35s): per-deal full-bleed scenes cut on the spoken "One: / Two: / Three:" WordBoundary timestamps (impact SFX punch + orange flash on each cut/end-card transition) + a deal end card with thumbnails, deal lines, and each card's short link. Script uses only real card fields (title, discount/free, deadline, one-line why) — no hard dollar prices; stamps/detail lines show `% OFF` + `ENDS ...` + `ON STEAM`. To protect the length cap, optional "why"/flavor lines are trimmed first (then dropped if needed); fixed facts (title, discount/free, deadline) are never dropped and nothing is invented. Cards auto-pick varied, top-score live deals (free/steam/streaming) avoiding the last 36h of builds, or force them with queue JSON `"cardIds": ["id1","id2","id3"]` (alias `roundup_cardIds`; 2 ids works too, auto-pick still wants 3). Roundup is always tagged `deal_alert` on the format axis (signature hype voice, excluded from one-card format medians; the layout axis scores it) — a forced `--format hot_take --layout roundup` ignores the format, says so in stdout, and notes the ignored format in the kit `Format:` line.
- **Voice & voice accents**: scripts keep one real curse punch per script in the owner's voice (never sanded into ad copy) and **no dollar prices in VO, captions, or overlays** — lead with `% off` / `free` + where + deadline (hard price stickers read scammy; see `VOICE_STYLE.md`). Card themes can override the daily voice rotation: western/Southern cards (Red Dead, outlaws, frontier...) use the slowed/deepened `en-US-AndrewNeural` southern-drawlish read, plus British/Australian/Irish/Canadian theme voices when the card names that world; queue/CLI `voice`/`rate`/`pitch` still wins, and the kit `Voice:` line + `video-built.json["voiceTheme"]` record when a theme was applied. No dedicated Southern Edge TTS voice exists, so the slowed low US read is the closest available. Red Dead Redemption 2 scripts also auto-add the RDR1-footage aside ("By the way, I know the game's Red Dead one. I'm not a fucking idiot.") and `make_voice` hard-cuts the VO mid-`idiot` straight into the whispered `Ends ... Link in bio.` tail (captions follow the cut).
- **Format selection** (`content_formats.select_format`): forced (`"format"` in queue JSON or `--format`) > performance-weighted pick from `~/Videos/playsignal/format-scores.json` > day+slot rotation over the current `format-state.json` rotation. Deterministic per date+slot; explores ~25% of the time (`EXPLORE_RATE`) so challengers keep getting tested. Aliases work (`hype`/`default`→`deal_alert`, `sign`→`this_is_your_sign`, `price`→`price_check`, `pick`→`my_pick`, `lastchance`→`last_chance`, `wouldyou`→`would_you`).
- **Layout selection** (`content_layouts.select_layout`): forced (`"layout"` in queue JSON or `--layout`) > performance-weighted pick from `~/Videos/playsignal/layout-scores.json` > day+slot rotation over `layout-state.json` (different phase from formats so the two axes don't tick in lockstep). Deterministic per date+slot; explores ~25%. Aliases work (`multi`/`3deals`/`multi_deal`→`roundup`, `deadline`/`ends`/`timer`/`urgency`→`countdown`, `full_bleed`→`fullbleed`, `split_screen`/`panel`→`split`, `default`/`classic`→`stack`) and stdout notes the alias mapping. `countdown` is auto-eligible only for `steam` + concrete `free` cards (not mystery NEXT UP drops); `roundup` is auto-eligible when `data.json` has ≥3 live concrete deals (or ≥2 explicit `cardIds`); if forced without enough it falls back to `stack` with a warning.
- **Stats pull**: `py ~/Videos/playsignal/video_stats.py pull` scrapes views/likes/comments/shares for posted videos into `video-metrics.json`; `report` rebuilds both `format-scores.json` (median views per format) and `layout-scores.json` (median views per layout). `daily_video.py` runs a best-effort pull after the morning slot; run `status` or `report` any time (status prints both rotations).
- **Weekly pruning** (in `video_stats.report` → `review_state` for each axis, runs at most once every 7 days automatically from the morning pull): formats/layouts with ≥`MIN_POSTS_TO_RETIRE` (2) measured posts whose median views are below `RETIRE_RATIO` (50%) of the current top on that axis get retired from rotation (never below `MIN_ROTATION`: 3 formats, 2 of 5 layouts). Retired entries are recorded in `format-state.json["retired"]` / `layout-state.json["retired"]` and skipped by auto-selection (a forced `--format` / `--layout` still works). Rotation and history live in `format-state.json` / `layout-state.json`.
- **Rule**: never tweak `*-scores.json` / `*-state.json` by hand — they are regenerated from stats; edit `content_formats.py` / `content_layouts.py` to change formats/layouts, pills, `EXPLORE_RATE`, or retirement thresholds, add new formats to `FORMAT_ORDER`/`FORMATS` + a `_<name>_script()` in `make_video.py`, or add layouts to `LAYOUT_ORDER`/`LAYOUTS` + a render branch in `make_video.py`.

## On-the-fly edits
Edit the queue file for the slot (or pass flags) and rerun with `--force`:

```powershell
py make_video.py --auto --slot midday --force
py make_video.py --id steam-996580 --script "..." --hook "..." --cta "LINK IN PINNED COMMENT" --short-slug spyro --force
py make_video.py --auto --slot evening --no-music --force
py make_video.py --id steam-1174180 --layout fullbleed --force
py make_video.py --layout roundup --force
py daily_video.py --slot midday --force
py make_carousel.py --index 2 --out carousel --short-slug spyro
py make_calendar.py
py build_short_links.py
```

Queue JSON fields include all previous overrides plus `short_slug` (changes `play-signal.org/<slug>` in the overlay and post kit without touching the registry default), `format`, `layout` (`stack` / `fullbleed` / `split` / `countdown` / `roundup`), and `cardIds` (roundup only — pick 2–3 deal ids in order). Queue JSON saved with a Windows BOM is accepted. Manual `--trailer` without `clip_starts` starts ~8% into the clip (3–12s, clamped so the cut still fits) on `fullbleed`/`split`/`countdown` to skip rating/logo slates, and logs the chosen start; pass `clip_starts: [seconds]` to pin an exact in-point (auto gameplay always sets `clip_starts` itself). Preview safely with `--no-track --out-dir ~/Videos/playsignal/work/preview-<name>`; the kit and `frame-check-<slug>.png` land in that output dir.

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
