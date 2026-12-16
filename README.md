# Entertainment Hub — Auto-Refreshing GitHub Pages Edition

A static, self-updating version of **Entertainment Hub**. The original visual design, 3D starfield / constellation HUD, radar, ticker, cards, customizer, saved picks, and 30-second pitch modal are preserved in `index.html`. All content now comes from `data.json`, which a GitHub Actions workflow refreshes every 6 hours.

## How it works

```
entertainment-hub-auto/
├── index.html                  # Exact HUD + cards; fetches ./data.json at runtime
├── data.json                   # Content snapshot rendered by index.html
├── update_data.py              # Stdlib-only Python refresh script
├── .github/workflows/refresh.yml  # Runs every 6h, commits data.json
├── .env.example                # Local configuration template
├── .gitignore
├── .nojekyll                   # Serve files as-is on GitHub Pages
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
   cd entertainment-hub-auto
   git init -b main
   git add .
   git commit -m "Initial Entertainment Hub auto project"
   git remote add origin https://github.com/YOUR_USER/entertainment-hub-auto.git
   git push -u origin main
   ```

2. Add the DeepSeek secret: **Settings → Secrets and variables → Actions → New repository secret**
   - Name: `DEEPSEEK_API_KEY`
   - Value: your DeepSeek API key
3. Make sure Actions can write to the repo: **Settings → Actions → General → Workflow permissions → Read and write permissions** (the workflow also declares `contents: write`).
4. Enable Pages: **Settings → Pages → Build and deployment → Deploy from a branch → `main` / `(root)`**.
5. Optionally run **Actions → Refresh Entertainment Hub data → Run workflow** once instead of waiting for the next `0 */6 * * *` UTC schedule.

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

Categories are `free`, `steam`, `streaming`, and `patches`; badge tones are `lime`, `pink`, `amber`, `cyan`, `violet`, and `red`. Streaming TV/movie cards add `imageLayout: "poster"` so the existing poster treatment is used. `data.json` ships with the original snapshot from `entertainment_hub.html`; the first workflow run replaces it with live data. `index.html` falls back to an explanatory empty state if `data.json` cannot be loaded.
