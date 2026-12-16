# AGENTS.md — Sklopivo Brews (`sklopivo.github.io`)

Quick orientation guide for coding agents working on this repository.

## 1. Project Overview & Hosting

- **What it is**: Static craft-brewing showcase, live fermentation log, recipe viewer, and analytics dashboard for **Sklopivo** (`https://sklopivo.beer/`), powered by the Brewfather v2 API.
- **Hosting**: GitHub Pages serving directly from the `master` branch root (`/`) on custom domain `sklopivo.beer` (via `CNAME`).
- **Stack**: Zero build step — single-file vanilla HTML/CSS/JS (`index.html`), Chart.js 4.4.1 (CDN, deferred), Google Fonts (`Space Grotesk`, `Varela Round`, `JetBrains Mono`), and stdlib Python 3 scripts (`analyze_brewing_data.py` and `generate_seo.py`).
- **Git sync gotcha**: GitHub Actions automatically commits updated `brewing_statistics.json` directly to `origin/master` every Sunday. **Always run `git pull --ff-only origin master` before editing** to avoid merge conflicts.

## 2. File Map

| File | Tracked | Purpose |
| --- | --- | --- |
| `index.html` | Yes | Complete single-page frontend (CSS, HTML, JS). |
| `brewing_statistics.json` | Yes | Generated stats + slimmed per-batch details consumed by `index.html` (~100 KB). |
| `batch_media.json` | Yes | Manual map of `BATCH_ID -> { instagram: [...], images: [...] }` for the modal gallery. |
| `analyze_brewing_data.py` | Yes | Transforms Brewfather batches into `brewing_statistics.json` (including deterministic URL slugs). |
| `generate_seo.py` | Yes | Generates static `brews/<slug>/index.html` recipe pages (with `Recipe` + `BreadcrumbList` JSON-LD), `sitemap.xml`, and syncs homepage JSON-LD + `<noscript>` catalog in `index.html`. |
| `brews/<slug>/index.html` | Yes | Auto-generated standalone, crawlable recipe pages for every Sklopivo batch. |
| `robots.txt`, `sitemap.xml`, `site.webmanifest`, `og-image.png`, `CNAME` | Yes | SEO crawl rules, XML sitemap, PWA manifest, 1200×630 Open Graph preview card, and GitHub Pages custom domain (`sklopivo.beer`). |
| `refresh_stats.sh` | Yes | Fetches Brewfather API v2 batches (`detailed_batches_all.json`) and invokes `analyze_brewing_data.py` + `generate_seo.py`. |
| `.github/workflows/refresh-stats.yml` | Yes | Weekly (Sun 00:00 UTC) + manual GitHub Actions workflow that runs `refresh_stats.sh` and pushes updated stats + SEO files to `master`. |
| `sklopivo_logo.png`, `favicon*`, `apple-touch-icon.png` | Yes | Brand logo and browser/iOS icons. |
| `README.md`, `MEDIA_GUIDE.md` | Yes | Human docs and instructions for adding Instagram/photo media. |
| `.env`, `detailed_batches_all.json` | **No (gitignored)** | Local Brewfather API credentials and raw API dump. **Never commit either.** |

## 3. Page Architecture & Design System (`index.html`)

### Theme Tokens ("Modernized Nuclear")
- Backgrounds/surfaces: `--bg: #08080a`, `--bg-subtle: #0d0e11`, `--surface: #121317`, `--surface-elevated: #181a20`
- Accents: `--primary: #d9ff00` (neon lime), `--secondary: #00ff48` (neon green — used for active `Fermenting` status), `--accent: #00f0ff` (cyan — used for media badges)
- Typography: `--font-display` (`Space Grotesk`), `--font-body` (`Varela Round`), `--font-mono` (`JetBrains Mono` for ABV/IBU/OG/FG/SRM/dates)
- Beer color accents: `srmToRgb(srm)` converts Brewfather SRM values into authentic beer RGB swatches/bars on cards and in the modal.

### Beers-First Section Order
1. **Sticky Top Nav (`.top-nav`) + Compact Hero (`#top`)**: Logo, title/tagline, anchor links (`#latest`, `#archive`, `#analytics`, `#ingredients`), pulsing live `Fermenting` pill (when any batch is fermenting), and a 4-stat headline ribbon.
2. **Latest Brews (`#latest`)**:
   - `#latestSpotlight`: Featured spotlight card for the #1 newest batch (SRM accent bar, status badge, hop pills, ABV/IBU/OG→FG/SRM grid, media badge).
   - `#recentBrewsGrid`: 4-card grid for batches #2–#5.
3. **Searchable Brewing Archive (`#archive`)**:
   - Instant search (`#archiveSearch`) across batch name, recipe name, style, `#batchNo`, hops, and grains.
   - Style dropdown (`#styleFilter`), quick chips (`All`, `Fermenting`, `With Photos/IG`), and `Expand All` / `Collapse All`.
   - Grouped by year descending (`#archiveTimeline`); newest year expanded by default; active search/filters auto-expand matching years.
4. **Brewing Analytics (`#analytics`)**:
   - 8 compact KPI cards (Batches, Volume, Avg ABV, Avg IBU, Avg Color SRM, Avg Efficiency, Unique Styles, Ingredients Used).
   - 2 charts: sorted horizontal **Beer Styles Distribution** (`#stylesChart`) and **Brewing Cadence** (`#cadenceChart`) with a `Yearly` / `Monthly` segmented toggle.
5. **Top Ingredients (`#ingredients`)**:
   - 3 cards (`#grains-list`, `#hops-list`, `#yeasts-list`), top 8 each with proportional neon progress bars.
6. **Batch Detail Modal (`#batchModal`)**:
   - Deep-linked via `#batch/<BATCH_ID>` (preserved across Back/Forward via `hashchange`).
   - Closes on `×`, backdrop click, or `Escape`; includes Share Link copy button.
   - Shows stats + SRM swatch, conditional **Brewer's Notes**, Grains, Hops, Yeasts, conditional **Additions & Adjuncts** (non-water miscs), and conditional **Brew Gallery** (Instagram embeds with direct fallback link + custom images).

## 4. Data Pipeline & Schema Details

### Filtering & Normalization (`analyze_brewing_data.py`)
- **Scope**: Filters to `brewer == 'Sklopivo'` and `status != 'Planning'` so KPIs, charts, and archive counts match 1:1.
- **Brewfather v2 quirks handled**:
  - `recipe.style` can be explicitly `None` (not just missing) — always use `recipe.get('style') or {}` so batches are not dropped.
  - `abv`, `og`, `fg`, `color`, and `efficiency` live on `recipe` (not top-level `batch`), with optional `measuredAbv`/`measuredOg`/`measuredFg` overrides on `batch`.
  - Generic batch names (`"Batch"` or empty) resolve to `recipe.name` via `resolve_display_name()`; when `recipe.name` differs from `batch.name`, the UI displays `recipe.name` as a subtle subtitle.
  - `recipe.miscs` contains water chemistry salts (`type == 'Water Agent'` or `waterAdjustment: true`); these are stripped by `slim_batch()` so only brewing additions (spices, fruit, finings, yeast nutrients) appear in the modal.
- **Slimmed `detailed_batches`**: `slim_batch()` strips unused Brewfather internals (`_rev`, `_timestamp`, `water`, `defaults`, `mash`, etc.), keeping `brewing_statistics.json` ~100 KB instead of ~1.5 MB while remaining idempotent when re-run via `--from-stats`.

### `brewing_statistics.json` Top-Level Keys
- Aggregates: `total_batches`, `styles`, `grains`, `hops`, `yeasts`, `brewers`, `yearly_brews`, `yearly_volume`, `monthly_brews`, `grain_totals`, `hop_totals`, `avg_abv`, `min_abv`, `max_abv`, `avg_ibu`, `min_ibu`, `max_ibu`, `avg_batch_size`, `avg_efficiency`, `avg_color`, `total_volume`, `years_brewing`.
- `batch_timeline[]`: chronologically sorted entries containing `date`, `name`, `raw_name`, `recipe_name`, `style`, `batch_id`, `brew_number`, `brewer`, `status`, `abv`, `og`, `fg`, `ibu`, `color`, `batch_size`, `top_hops`, `has_notes`.
- `detailed_batches{}`: keyed by `_id`, slimmed batch + recipe objects.

### `batch_media.json` Format
- Keys are Brewfather batch `_id` strings (ignoring `_readme` and `_example`).
- Values support `instagram` (URL strings or `{ url, caption }`) and `images` (`{ url, caption, alt }`).
- Loaded optionally with cache-busting (`?v=<timestamp>`); site works fine if empty or absent.

## 5. Common Commands & Verification

```bash
# 1. Always sync latest automated GitHub Actions stats commits first
git pull --ff-only origin master

# 2. Preview site locally (avoid file:// due to fetch() CORS restrictions)
python3 -m http.server 8000
# Open http://localhost:8000/

# 3. Re-run analysis + static SEO generation locally (no API call needed)
python3 analyze_brewing_data.py --from-stats brewing_statistics.json
python3 generate_seo.py

# 4. Full refresh from Brewfather API (requires .env with BREWFATHER_USER_ID & BREWFATHER_API_KEY)
export $(cat .env | xargs) && ./refresh_stats.sh
```

### Quick Verification Checklist
- Check zero browser console errors on `http://localhost:8000/`.
- Verify spotlight + 4 recent cards appear above the fold with SRM colors and `Fermenting` badges.
- Test archive search, style dropdown, `Fermenting` / `With Photos/IG` chips, and `Expand All`.
- Open a batch with media (e.g. `#batch/j93jjSZtQLkPG6x1CvJbhiqTaO6zie`), verify modal stats, Instagram embed + fallback link, Share button hover contrast, and `Escape` key close.
- Check mobile viewport (~375px) for zero horizontal overflow.
