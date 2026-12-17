# PlaySignal — Auto-Refreshing GitHub Pages Edition

A static, self-updating version of **PlaySignal**. The original visual design, 3D starfield / constellation HUD, radar, ticker, cards, customizer, saved picks, and 30-second pitch modal are preserved in `index.html`. All content now comes from `data.json`, which a GitHub Actions workflow refreshes every 6 hours.

## How it works

```
playsignal/
├── index.html                  # Exact HUD + cards; fetches ./data.json at runtime
├── data.json                   # Content snapshot rendered by index.html
├── update_data.py              # Stdlib-only Python refresh script
├── make_calendar.py            # Builds the 7-day posting calendar from data.json
├── CONTENT_CALENDAR.md         # Auto-generated 7-day post plan with hooks + short links
├── playsignal_links.py         # Shared short-domain config + slug registry helpers
├── build_short_links.py        # Generates /<slug> landing pages, category hubs, redirects, sitemap
├── links.json                  # Stable slug registry (card id -> short path, active/ended)
├── index.html                  # HUD + cards + mobile-first deal spotlight
├── /<slug>/                    # Generated deal landing pages (e.g. spyro/, ted/, mystery/)
├── /steam/ /free/ /streaming/ /patches/  # Generated category hubs (/epic aliases /free)
├── /tiktok/ /youtube/ /instagram/ /bio/  # Platform entry redirects (UTMs on redirect)
├── /privacy/ /contact/ /disclosure/      # Trust pages
├── .github/workflows/refresh.yml  # Runs every 6h, commits data.json, calendar, short links
├── .env.example                # Local configuration template
├── .gitignore
├── .nojekyll                   # Serve files as-is on GitHub Pages
├── robots.txt                  # Allow search engines + point to sitemap
├── sitemap.xml                 # Homepage sitemap
├── og-image-v2.png             # 1200x630 social share card (current og:image)
├── og-image.png                # previous share card, kept for old links
└── README.md
```

`update_data.py` runs every refresh:

1. **Steam specials** — `store.steampowered.com/api/featuredcategories` + `appdetails` for descriptions and genres.
2. **Epic Games freebies** — Epic's `freeGamesPromotions` feed, including current giveaways and upcoming drops.
3. **Trending TV & movies** — TVmaze's streaming schedule for upcoming TV episodes plus Apple TV's top-movie chart RSS for trending movies.
4. **Patch notes** — Steam News for a short list of live-service games, so the Fresh Patch Notes tab stays populated.
5. **DeepSeek (`deepseek-flash`)** — one JSON-mode call writes each card's `eyebrow`, punchy `why` summary, and a four-beat 30-second Short/TikTok script (`hook`, `context`, `payoff`, `cta`) plus two alternative hooks and CTAs, with a word budget of 68–84 words per take. It also writes the 8-line ticker.
6. **Writes `data.json`** atomically. If DeepSeek is unavailable or `DEEPSEEK_API_KEY` is missing, the script still refreshes using a built-in local fallback writer. If every live source fails, the old `data.json` is left untouched.

## Deploy to GitHub Pages

1. Create a repository with the contents of this folder at its root (or push this folder as the repo root):

   ```bash
   cd playsignal
   git init -b main
   git add .
   git commit -m "Initial PlaySignal project"
   git remote add origin https://github.com/YOUR_USER/playsignal.git
   git push -u origin main
   ```

2. Add the DeepSeek secret: **Settings → Secrets and variables → Actions → New repository secret**
   - Name: `DEEPSEEK_API_KEY`
   - Value: your DeepSeek API key
3. Make sure Actions can write to the repo: **Settings → Actions → General → Workflow permissions → Read and write permissions** (the workflow also declares `contents: write`).
4. Enable Pages: **Settings → Pages → Build and deployment → Deploy from a branch → `main` / `(root)`**.
5. Optionally run **Actions → Refresh PlaySignal data → Run workflow** once instead of waiting for the next `0 */6 * * *` UTC schedule.

The Pages site loads `index.html` and fetches `data.json` from the same origin. Each workflow commit to `data.json` automatically triggers a new Pages build.

## Local usage

`index.html` fetches `data.json`, so serve the folder over HTTP rather than opening the file directly:

```bash
python -m http.server 8000
# then visit http://localhost:8000/
```

Refresh the data locally:

```bash
# Windows PowerShell
$env:DEEPSEEK_API_KEY = "sk-..."; python update_data.py

# macOS / Linux
DEEPSEEK_API_KEY=sk-... python update_data.py

# Skip DeepSeek and use the local fallback copy
python update_data.py --no-ai
```

You can also copy `.env.example` to `.env` and fill in `DEEPSEEK_API_KEY`; the script loads `.env` automatically, and real environment variables take precedence. Nothing is uploaded except the candidate data sent to DeepSeek.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | _(none)_ | Required for DeepSeek-written summaries and hooks; fallback copy is used without it. |
| `DEEPSEEK_MODEL` | `deepseek-flash` | DeepSeek model name. |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | DeepSeek-compatible API base URL. |
| `DEEPSEEK_THINKING` | `disabled` | `disabled` or `enabled`. |
| `DEEPSEEK_TIMEOUT` | `150` | DeepSeek request timeout in seconds. |
| `MAX_EPIC` | `3` | Maximum Epic cards. |
| `MAX_STEAM` | `6` | Maximum Steam specials. |
| `MAX_STREAMING` | `6` | Maximum TV/movie cards (keeps up to 3 movies). |
| `MAX_PATCHES` | `5` | Maximum patch-note cards. |
| `STREAMING_DAYS` | `7` | TVmaze look-ahead window in days. |
| `AFFILIATE_AMAZON_TAG` | _(none)_ | Optional public Amazon Associates tag. Tags amazon links and adds a "Check on Amazon" offer to game/streaming cards. |
| `AFFILIATE_LINKS_JSON` | _(none)_ | Optional JSON list of extra affiliate offer templates (see below). |
| `SUPPORT_URL` | _(none)_ | Optional public tip-jar link (e.g. Ko-fi). Shows a support button in the site footer and is included in the posting calendar. |
| `SUPPORT_LABEL` | `Support PlaySignal on Ko-fi` | Button text for `SUPPORT_URL`. |
| `PLAYSIGNAL_BASE_URL` | `https://play-signal.org` | **Single switch for the public short domain.** Used for overlays, captions, post kits, calendar, landing pages, canonical/OG URLs, sitemap and robots. Set it as a repo Variable (and locally) to change domains. |
| `PLAYSIGNAL_SITE_URL` | same as base | Optional main hub URL if the hub lives on a different host than the short domain. |
| `PLAYSIGNAL_TIKTOK_BIO_ACTIVE` | `0` | Set to `1` only after TikTok website-in-bio is visibly clickable; switches the note in generated post kits to the live bio link. |
| `PLAYSIGNAL_GOATCOUNTER` | _(none)_ | Optional GoatCounter site code (e.g. `playsignal`) for cookieless aggregate analytics. When set, the hub and short-link pages load GoatCounter and send click events as GoatCounter events. |

## Monetization, analytics, and disclosure

The site is ready for affiliate links, click tracking, and sharing without a backend.

### Affiliate offers (public repo Variables, never secrets)
Add these under **Settings → Secrets and variables → Actions → Variables** (public IDs are fine here):
- `AFFILIATE_AMAZON_TAG` — your Amazon Associates tag, e.g. `yourtag-20`.
- `AFFILIATE_LINKS_JSON` — a JSON list of extra offer buttons. Placeholders: `{query}` (URL-encoded card title), `{title}`, `{category}`, `{id}`, `{url}`.

```json
[
  {
    "label": "Check this deal",
    "url": "https://example.com/search?q={query}&ref=YOUR_AFFILIATE_ID",
    "categories": ["steam", "free", "streaming"]
  }
]
```

- Each card can carry up to 3 extra offers. Offer links render with `rel="sponsored noopener noreferrer"` and an **Affiliate** tag.
- If an existing card link is an Amazon URL, `AFFILIATE_AMAZON_TAG` appends `tag=...` and marks the primary link as sponsored.
- The footer always displays an affiliate disclosure. Update `AFFILIATE_DISCLOSURE` in `update_data.py` if you need different wording.
- Affiliate offers are refreshed by the workflow every 6 hours; no code changes are needed after setting the variables.

### Support / tip link (Ko-fi)
Add these under **Settings → Secrets and variables → Actions → Variables**:
- `SUPPORT_URL` — e.g. `https://ko-fi.com/yourhandle`.
- `SUPPORT_LABEL` — optional button text, defaults to `Support PlaySignal on Ko-fi`.

The link is stored in `data.json` under `support`, rendered as a footer button (hidden until configured), tracked as a `support_click` event, and listed at the bottom of `CONTENT_CALENDAR.md` with a reminder to pin it in comments.

### Click tracking (optional analytics provider)
Both the hub (`index.html`) and generated short-link pages emit the same lightweight events: `page_view`, `internal_click`, `outbound_click`, `affiliate_click`, and `support_click`, with props such as `card_id`, `category`, `label`, `target`, and any UTM parameters.
- **GoatCounter (easiest, no backend, cookieless):** create a free GoatCounter site (e.g. `playsignal` → `https://playsignal.goatcounter.com`), then add the repo Variable `PLAYSIGNAL_GOATCOUNTER=playsignal`. `build_short_links.py` injects the GoatCounter script into generated pages and sets `<meta name="playsignal-goatcounter">` in `index.html`; clicks show up as GoatCounter events under `/ev/<event>/<page>/<card-or-label>`. Leave the variable unset to turn it off.
- **Plausible:** add your Plausible script tag; events call `window.plausible(name, { props })` automatically.
- **Google Analytics / GTM:** add your gtag or GTM snippet; events call `window.gtag('event', name, props)` or push to `window.dataLayer`.
- **Custom endpoint:** set `<meta name="eh-analytics-endpoint" content="https://your-collector.example/events">` in `index.html`; events are sent with `navigator.sendBeacon`.
- Outbound store links (except Amazon) get `utm_source=playsignal`, `utm_medium=hub` (or `short_link`), `utm_campaign=<category or slug>`, and `utm_content=<card id>` on click.
- Without a provider, the last 100 events are kept only in the visitor's browser (`localStorage` key `eh_clicks_v1`). The privacy page documents the optional analytics.

### Feeds for answer engines and deal verdicts
- `feed.json` — compact machine-readable list of current deals (official URL, short URL, price, discount, review summary, verdict, deadline/expiry, updatedAt). Linked from `index.html` via `<link rel="alternate" type="application/json">`.
- `llms.txt` — plain-text guide for AI answer engines: what PlaySignal is, refresh cadence, feed/sitemap URLs, hub pages, and active deal pages with verdicts.
- Steam cards get a **Deal check** verdict built only from real data (discount % + Steam store-page English review summary, e.g. "Great deal: 90% off a Very Positive game") plus a `Reviews` fact row. `update_data.py` fetches the review summary from each game's Steam store page and fails soft (falls back to a discount-only verdict) when unavailable.
- The hub also injects a JSON-LD `ItemList` of current deals at runtime; generated deal pages carry static `WebPage` JSON-LD plus the verdict.

### Short links, sharing, and attribution
- Public links use the short domain configured by `PLAYSIGNAL_BASE_URL` (default `https://play-signal.org`), e.g. `play-signal.org/spyro`, `play-signal.org/ted`, `play-signal.org/mystery`, or category hubs like `play-signal.org/steam`.
- `build_short_links.py` reads `data.json`, assigns stable slugs via `links.json` + `playsignal_links.py`, and writes:
  - `/<slug>/index.html` — per-deal landing page with its own title/OG/Twitter metadata, PlaySignal branding, one-line "what this is", the deal card, and a large official-store CTA at the top on mobile (no popups, no redirect chains).
  - `/steam/`, `/free/` (`/epic/` alias), `/streaming/`, `/patches/` — category hub pages.
  - `/tiktok/`, `/youtube/`, `/instagram/`, `/bio/` — one-hop entry redirects to the hub with UTM parameters (channel tracking stays on the redirect path).
  - `/privacy/`, `/contact/`, `/disclosure/` — trust pages linked from the hub footer and every landing page.
- Tracking runs on the short-link page: `page_view`, `outbound_click`, and `internal_click` events go to Plausible/gtag/dataLayer/`<meta name="eh-analytics-endpoint">` when configured and are otherwise kept in localStorage (`eh_clicks_v1`). Outbound store links get UTM tags on click (Amazon links are left untouched to protect affiliate tags).
- `make_video.py`, `make_carousel.py`, `make_calendar.py`, and `daily_video.py` import `playsignal_links.py`, so overlays, post kits, captions, and the calendar always show the readable short link (`play-signal.org/spyro`) while UTMs stay on the redirect/page. Override a slug per build with `--short-slug` or `"short_slug"` in the queue JSON.
- `make_video.py` write-ups include platform-ready sections: TikTok pinned comment + overlay, YouTube Shorts description line 1 + pinned comment, Instagram bio link + Story link sticker instructions.
- The main hub's deep-link view (`#signal-<card-id>`) now reorders the mobile layout so the card title and big "Claim on Epic" / "Open on Steam" button are visible at the top of the screen immediately.

### 7-day posting calendar
- `make_calendar.py` builds `CONTENT_CALENDAR.md` from `data.json`: two post ideas per day, each with hook/context/payoff/CTA, source link, short link, and platform link placement notes.
- The refresh workflow regenerates and commits `CONTENT_CALENDAR.md` + `links.json` + generated short-link pages alongside `data.json` every 6 hours.
- Run it locally anytime with `python make_calendar.py` (or `py make_calendar.py` on Windows), then `python build_short_links.py --check`.

### SEO and social cards
- `index.html` includes canonical, meta description, Open Graph, Twitter Card, and JSON-LD (`WebSite`) tags; `build_short_links.py` syncs those site URLs, `robots.txt`, and `sitemap.xml` to `PLAYSIGNAL_BASE_URL`.
- Each deal/category page carries its own canonical, title, description, OG/Twitter tags, and JSON-LD.
- `og-image-v2.png` (1200x630) is the default share image (`og-image.png` is kept so old fallback links keep working), served over HTTPS.

## Short-domain setup (GitHub Pages custom domain)

1. Buy/point the domain chosen for PlaySignal (default config: `play-signal.org`).
2. At the DNS provider add:
   - **Apex/root** `A` records: `185.199.108.153`, `185.199.109.153`, `185.199.110.153`, `185.199.111.153`
   - **`www`** `CNAME` record: `coda-uma.github.io`
   - Optional `AAAA` records: `2606:50c0:8000::153`, `2606:50c0:8001::153`, `2606:50c0:8002::153`, `2606:50c0:8003::153`
3. Wait for DNS to verify, then in **Settings → Pages → Custom domain** enter the domain and enable **Enforce HTTPS**.
4. Set `PLAYSIGNAL_BASE_URL` (local env and GitHub Actions repo Variable) to your domain, then run:
   ```bash
   python build_short_links.py --write-cname
   ```
   This writes `CNAME`, syncs `index.html` meta, `robots.txt`, `sitemap.xml`, and rebuilds every short-link page. Only commit `CNAME` once DNS is live — otherwise GitHub Pages redirects the old `github.io` URL to the unconfigured domain.
5. No `_redirects` file is needed: static `/<slug>/` pages work on GitHub Pages and Cloudflare Pages alike. If hosting later moves to Cloudflare Pages, add the domain there and keep the same generated folder.

## data.json shape

```json
{
  "updatedAt": "2026-12-16T12:30:00Z",
  "ticker": [{ "tag": "STEAM", "tone": "steam", "text": "…" }],
  "signals": [
    {
      "id": "steam-3768760",
      "category": "steam",
      "title": "007 First Light",
      "source": "Steam",
      "eyebrow": "Flash deal · ends today",
      "deadline": "Ends today · 1 PM ET",
      "badge": "−50%",
      "badgeTone": "pink",
      "image": "https://…",
      "imageLayout": "poster",
      "imageAlt": "…",
      "why": "…",
      "facts": [["Price", "$39.99 · was $79.99"], ["Discount", "50% off"], ["Ends", "…"]],
      "link": "https://…",
      "linkLabel": "Open on Steam",
      "verdict": "Great deal: 90% off a Very Positive game",
      "reviews": { "desc": "Very Positive", "score": 8, "total": 9402, "positivePct": 91, "scope": "English reviews" },
      "score": 97,
      "date": "2026-12-16T12:00:00Z",
      "expires": "2026-12-16T18:00:00Z",
      "tags": "…",
      "pitch": {
        "hook": "…",
        "context": "…",
        "payoff": "…",
        "cta": "…",
        "altHooks": ["…", "…"],
        "altCtas": ["…", "…"]
      }
    }
  ]
}
```

Categories are `free`, `steam`, `streaming`, and `patches`; badge tones are `lime`, `pink`, `amber`, `cyan`, `violet`, and `red`. Streaming TV/movie cards add `imageLayout: "poster"` so the existing poster treatment is used. `data.json` ships with the original snapshot; the first workflow run replaces it with live data. `index.html` falls back to an explanatory empty state if `data.json` cannot be loaded.
