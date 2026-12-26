---
name: match-instagram-media
description: >-
  Use this skill when the user wants to read posts or reels from the @sklopivo
  Instagram profile via the browser, match them to Brewfather beer batches in
  brewing_statistics.json, and add live Instagram embeds to batch_media.json.
---

# Match Instagram Media (`@sklopivo` -> `batch_media.json`)

Collects posts from `https://www.instagram.com/sklopivo` in a logged-in browser
session, matches each post to a Brewfather batch in `brewing_statistics.json`,
asks the user to review proposed mappings, and writes canonical live Instagram
embed URLs into `batch_media.json`.

Helper script: [match_instagram_posts.py](./scripts/match_instagram_posts.py)

## Prerequisites

- **Browser access**: Use an Opera DevTools MCP server such as `opera-devtools`
  when available. If Opera is unavailable, use the Kimi Browser Extension for
  Chrome (`kimi-webbridge`) with the user's existing Instagram login. If neither
  browser tool is active, ask the user to connect one (or paste post
  URLs/captions manually).
- **Login & anti-bot rules**: Never attempt to bypass Instagram login walls,
  rate limits, or CAPTCHAs. If Instagram prompts for sign-in, pause and ask the
  user to log in directly in the visible browser window before resuming.
- **Git sync**: Before modifying `batch_media.json`, ensure `master` is synced
  (`git pull --ff-only origin master`) per `AGENTS.md`.

## Step-by-Step Procedure

### 1. Inspect Current Batches & Coverage

Run the helper script to see all batches, brew dates, SRM colors, and which
batches already have Instagram posts linked:

```bash
python3 .agents/skills/match-instagram-media/scripts/match_instagram_posts.py batches
```

Also note the Instagram shortcodes already present in `batch_media.json` so you
can stop scrolling once you reach posts you have already synced (unless the user
requested a full historical backfill).

### 2. Collect Posts from `https://www.instagram.com/sklopivo`

Using the browser tool:

1. Open `https://www.instagram.com/sklopivo/` (and check the **Reels** tab if
   reels are not shown on the main grid).
2. Scroll through the grid to collect post/reel links (`/p/<CODE>/` and
   `/reel/<CODE>/`).
3. For each unlinked post (starting from newest, or within the date range the
   user requested), open the post modal/page and capture:
   - `url`: canonical `https://www.instagram.com/p/<CODE>/` or `/reel/<CODE>/`
   - `date`: publish date from the `<time datetime="...">` element (ISO `YYYY-MM-DD`)
   - `caption`: post caption text (including hashtags)
   - `alt`: image alt text if present
   - `visual_notes`: short visual description when the caption is sparse or
     ambiguous (e.g., `"dark stout in tulip glass"`, `"hazy golden pour"`,
     `"brew day mash tun"`, `"label says Božićni Doppelbock"`, `"quince fruit"`)
4. Save the collected array to a temporary file inside the conversation scratch
   directory (never inside the git working tree), e.g.
   `<scratch>/ig_posts.json`:

```json
[
  {
    "url": "https://www.instagram.com/p/EXAMPLE123/",
    "date": "2026-11-20",
    "caption": "Quince sour in the fermenter! #sklopivo #homebrew",
    "alt": "",
    "visual_notes": "amber-gold beer with chopped quince"
  }
]
```

### 3. Score & Rank Candidate Batch Matches

Run the matcher against `brewing_statistics.json`:

```bash
python3 .agents/skills/match-instagram-media/scripts/match_instagram_posts.py match \
  /path/to/scratch/ig_posts.json \
  --out /path/to/scratch/ig_proposals.json
```

The script automatically:
- Skips posts whose Instagram shortcode is already in `batch_media.json`.
- Checks the post caption for `#<number>` first. When it matches a batch's
  `brew_number`, selects that batch immediately; all other analysis is a
  fallback for posts without a valid caption batch number.
- For fallback matching, normalizes Croatian/English diacritics
  (`č/ć/š/ž/đ`) and style/ingredient synonyms (`dunja`/`quince`,
  `Božićni`/`Christmas`, `malina`/`raspberry`, `pšenično`/`Weizen`,
  `RIS`/`Rasputin`, etc.).
- Scores fallback candidates by name/recipe/style/hop overlap and brew date
  proximity (brew day, fermentation/bottling, tasting, and longer aging
  windows for stouts, porters, tripels, doppelbocks, meads, and sours).

### 4. Visually Disambiguate Uncertain Posts

For any post marked `MEDIUM` or `LOW` confidence:
- Look closely at the post image(s) in the browser (including carousel slides).
- Compare visible beer color against candidate batch **SRM** values (e.g., SRM
  3–6 = pale/straw/golden; SRM 7–15 = amber/copper; SRM 20+ = brown/black).
- Check for bottle/can labels, brew-day vs. pouring stage, or non-beer posts
  (events, merch, memes, festivals — mark those as **Skip**).
- If helpful, enrich `visual_notes` in `ig_posts.json` and re-run `match`.

### 5. Ask the User to Review Before Writing

Always present a concise review table grouped into:
1. **High Confidence** — ready to add
2. **Needs Confirmation** — include top 2 candidate batches and why it's uncertain
3. **Skip / Non-beer** — posts that don't correspond to a specific batch

Include for each row: post date, clickable Instagram URL, short caption/visual
summary, proposed batch (`#num Name — Brew Date`), and optional gallery caption.

Wait for the user's approval/edits before modifying `batch_media.json`.

### 6. Apply Approved Matches & Validate

1. Write the user-approved mappings to `<scratch>/ig_approved.json`:

```json
[
  {
    "batch_id": "prHssPtHnHuChRHvJ8AH0OwGjBiCPM",
    "url": "https://www.instagram.com/p/EXAMPLE123/",
    "caption": "Optional short caption for the gallery footer"
  }
]
```

   *(Omit `"caption"` if you prefer the default `"Instagram post"` footer, matching
   existing entries in `batch_media.json`.)*

2. Preview changes first with `--dry-run`, then apply:

```bash
python3 .agents/skills/match-instagram-media/scripts/match_instagram_posts.py apply \
  /path/to/scratch/ig_approved.json --dry-run

python3 .agents/skills/match-instagram-media/scripts/match_instagram_posts.py apply \
  /path/to/scratch/ig_approved.json
```

3. Validate `batch_media.json`:

```bash
python3 .agents/skills/match-instagram-media/scripts/match_instagram_posts.py validate
```

   Confirm `Validation PASSED` with `0 error(s)`.

4. Optional local visual check: serve the site (`python3 -m http.server 8000`)
   and open `http://localhost:8000/#batch/<BATCH_ID>` to verify the Instagram
   embed iframe, media badge on the card, and `With Photos/IG` filter chip.
