# PlaySignal Social Playbook (bones for 12/17/2026)

Goal: 3 short videos per day, built by `make_video.py`, on every short-form platform that matters for gaming deals.

## Channel matrix

| Platform | Handle / name | Format | Status / next step |
| --- | --- | --- | --- |
| TikTok | @playsignal0 | 9:16 photo carousels + videos | Live. Videos built; posting is still manual / carousel automation posts photos. |
| YouTube Shorts | @PlaySignal (claim handle if free) | 9:16 vertical, <=60s, title ends with `#Shorts` | Create channel/branding via logged-in Google account, upload 3/day using post kits. |
| Instagram Reels | @playsignal0 (match TikTok if free) | 9:16 Reels, cover frame from storecard | Create/convert to professional account, cross-post same video + caption. |
| Snapchat Spotlight / Pinterest | optional | 9:16 Idea Pins / Spotlight | Only after TikTok + Shorts + Reels are stable. |

### Profile copy (all platforms)
- Name: `PlaySignal — Free Games & Deals`
- Bio: `Free game drops, Steam deals & streaming picks, checked daily. 3 posts a day.`
- Link: `https://coda-uma.github.io/playsignal/?utm_source=tiktok` (swap `utm_source` per platform: `youtube`, `instagram`).
- Avatar/banner: reuse `og-image-v2.png` / branded orange-on-dark style.

## Daily slot schedule (America/New_York)
| Slot | Build time | Content preference | Music |
| --- | --- | --- | --- |
| morning | 09:00 ET | Epic free / mystery drop | 8bit Bossa.mp3 |
| midday | 12:00 ET | Steam deal (before 1 PM ET expiries) | montage-music-20130526@200928.ogg |
| evening | 18:30 ET | Streaming pick | Superhero_fullmix_0.ogg |

## Automation already set up
- `PlaySignal video morning` — cron `0 9 * * *` America/New_York — shell action runs `make_video.py --auto --slot morning`.
- `PlaySignal video midday` — cron `0 12 * * *` America/New_York — `--slot midday`.
- `PlaySignal video evening` — cron `30 18 * * *` America/New_York — `--slot evening`.
- Tracker: `~/Videos/playsignal/video-built.json` (prevents duplicate card+date+slot).
- Queue overrides: `~/Videos/playsignal/queue/YYYY-MM-DD-<slot>.json`.

## On-the-fly edits
Edit the queue file for the slot (or pass flags) and rerun with `--force`:

```powershell
py make_video.py --auto --slot midday --force
py make_video.py --id steam-996580 --script "..." --hook "..." --cta "LINK IN COMMENTS" --force
py make_video.py --auto --slot evening --no-music --force
```

Everything is plain JSON/Python/ffmpeg; a rebuild takes ~15-30s. Keep the previous `.mp4.bak` until the new file is verified.

## YouTube upload metadata template
- Title: `<hook / deal>` + ` #Shorts` (under 100 chars, lead with game + discount/free).
- Description:
  ```
  <caption body>
  Full details & live deal cards: <deep link>
  #Shorts #gaming #gamingdeals <platform tags>
  ```
- Visibility: Public. Category: Gaming. Audience: not made for kids.
- Playlist: `Daily Deals` (auto-add each upload).

## Safety / success rules
- Never post expired deadlines: check `expires` against now before publishing; Steam deals ending 1 PM ET must go out before 1 PM ET.
- Never claim a bio link is clickable before 1,000 TikTok followers; use "link in comments" and post the deep-link comment.
- Keep at least 9:16 1080x1920, <=60s, audio normalized around -14 LUFS.
- One card per slot per day; do not repeat the same card id within 36h.
