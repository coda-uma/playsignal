# PlaySignal Social Playbook

Goal: 3 short videos + carousels per day, built by `make_video.py` / `make_carousel.py`, pointing to clean short links on the PlaySignal short domain.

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
