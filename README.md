# PlaySignal — Auto-Refreshing GitHub Pages Edition

A static, self-updating version of **PlaySignal**. The original visual design, 3D starfield / constellation HUD, radar, ticker, cards, customizer, saved picks, and 30-second pitch modal are preserved in `index.html`. All content now comes from `data.json`, which a GitHub Actions workflow refreshes every 6 hours.

## How it works

```
playsignal/
├── index.html                  # Exact HUD + cards; fetches ./data.json at runtime
├── data.json                   # Content snapshot rendered by index.html
├── update_data.py              # Stdlib-only Python refresh script
├── make_calendar.py            # Builds the 7-day posting calendar from data.json
├── CONTENT_CALENDAR.md         # Auto-generated 7-day post plan with hooks + links
├── .github/workflows/refresh.yml  # Runs every 6h, commits data.json + calendar
├── .env.example                # Local configuration template
├── .gitignore
├── .nojekyll                   # Serve files as-is on GitHub Pages
├── robots.txt                  # Allow search engines + point to sitemap
├── sitemap.xml                 # Homepage sitemap
├── og-image.png                # 1200x630 social share card
└── README.md
```

`update_data.py` runs every refresh:

1. **Steam specials** — `store.steampowered.com/api/featuredcategories` + `appdetails` for descriptions and genres.
2. **Epic Games freebies** — Epic's `freeGamesPromotions` feed, including current giveaways and upcoming drops.
3. **Trending TV & movies** — TVmaze's streaming schedule for upcoming TV episodes plus Apple TV's top-movie chart RSS for trending movies. If `OMDB_API_KEY` is set, each movie/TV card is enriched with its IMDb rating and vote count from OMDb (a free API key from omdbapi.com); without a key or on lookup failure, the cards stay as-is.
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
   - Optional: add a repository secret named `OMDB_API_KEY` with a free OMDb API key so movie/TV cards show IMDb ratings.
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
| `OMDB_API_KEY` | _(none)_ | Optional OMDb API key; enriches movie/TV cards with IMDb ratings. Without it, IMDb enrichment is skipped. |
| `AFFILIATE_AMAZON_TAG` | _(none)_ | Optional public Amazon Associates tag. Tags amazon links and adds a "Check on Amazon" offer to game/streaming cards. |
| `AFFILIATE_LINKS_JSON` | _(none)_ | Optional JSON list of extra affiliate offer templates (see below). |
| `SUPPORT_URL` | _(none)_ | Optional public tip-jar link (e.g. Ko-fi). Shows a support button in the site footer and is included in the posting calendar. |
| `SUPPORT_LABEL` | `Support PlaySignal on Ko-fi` | Button text for `SUPPORT_URL`. |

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
`index.html` emits events: `page_view`, `outbound_click`, `affiliate_click`, `support_click`, and `share_click`.
- **Plausible:** add your Plausible script tag; events call `window.plausible(name, { props })` automatically.
- **Google Analytics / GTM:** add your gtag or GTM snippet; events call `window.gtag('event', name, props)` or push to `window.dataLayer`.
- **Custom endpoint:** set `<meta name="eh-analytics-endpoint" content="https://your-collector.example/events">` in `index.html`; events are sent with `navigator.sendBeacon`.
- Without a provider, the last 100 events are kept only in the visitor's browser (`localStorage` key `eh_clicks_v1`).

### Sharing and UTM attribution
- Every card has a share button; the Quick Pitch modal has one too, wired to the current pitch variation.
- Uses the native share sheet when available, otherwise copies `title — hook + deep link` to the clipboard.
- Share links automatically include `utm_source=share&utm_medium=social&utm_campaign=signal_<card-id>`.
- Deep links look like `#signal-<card-id>` and scroll/highlight the matching card on load.
- For bio links, add `?utm_source=tiktok`, `?utm_source=youtube`, or `?utm_source=instagram`; `page_view` events include `utm_*` parameters when analytics is configured.

### 7-day posting calendar
- `make_calendar.py` builds `CONTENT_CALENDAR.md` from `data.json`: two post ideas per day, each with hook/context/payoff/CTA, source link, and a UTM-tagged deep link.
- The refresh workflow regenerates and commits `CONTENT_CALENDAR.md` alongside `data.json` every 6 hours.
- Run it locally anytime with `python make_calendar.py` (or `py make_calendar.py` on Windows).

### SEO and social cards
- `index.html` includes canonical, meta description, Open Graph, Twitter Card, and JSON-LD (`WebSite`) tags.
- `robots.txt`, `sitemap.xml`, and `og-image.png` live at the repo root.
- When you switch to a custom domain, update the absolute URLs in `index.html`, `robots.txt`, and `sitemap.xml`.

## Custom domain setup (GitHub Pages)

1. Buy a domain (or use a subdomain you control).
2. In **Settings → Pages → Custom domain**, enter `your-domain.com` and save. GitHub creates a `CNAME` file in the repo.
3. At your DNS provider add:
   - **Apex/root** `A` records: `185.199.108.153`, `185.199.109.153`, `185.199.110.153`, `185.199.111.153`
   - **`www`** `CNAME` record: `coda-uma.github.io`
   - Optional `AAAA` records: `2606:50c0:8000::153`, `2606:50c0:8001::153`, `2606:50c0:8002::153`, `2606:50c0:8003::153`
4. Wait for DNS to verify in **Settings → Pages**, then enable **Enforce HTTPS**.
5. Replace `https://coda-uma.github.io/playsignal/` in `index.html` (canonical/OG/Twitter/JSON-LD), `robots.txt`, and `sitemap.xml` with your custom domain.
6. Re-run the refresh workflow so the deploy picks up the change; no CNAME file is needed for the default `github.io` URL.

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
