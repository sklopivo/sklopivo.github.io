#!/usr/bin/env python3
"""Match Instagram posts from @sklopivo to Brewfather batches in brewing_statistics.json
and safely update/validate batch_media.json.

Zero external dependencies (Python 3 stdlib only).

Subcommands:
  batches                       List all batches and current media coverage
  match <posts.json>            Score collected Instagram posts against batches
  apply <matches.json>          Merge approved matches into batch_media.json
  validate                      Validate batch_media.json against brewing_statistics.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_STATS_PATH = REPO_ROOT / "brewing_statistics.json"
DEFAULT_MEDIA_PATH = REPO_ROOT / "batch_media.json"

IG_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.)?instagram\.com/(?:[^/]+/)?(p|reel|tv)/([A-Za-z0-9_-]+)",
    re.IGNORECASE,
)

# Bilingual (English + Croatian) synonyms / aliases for beer styles, names, and ingredients.
SYNONYM_GROUPS: list[set[str]] = [
    {"wit", "witbier", "belgian wit", "flaked"},
    {"weizen", "weissbier", "hefeweizen", "psenicno", "psenicni", "wheat"},
    {"pils", "pilsner", "pilsener", "bohemian", "lager", "ceski"},
    {"neipa", "hazy", "new england", "juicy", "mutna"},
    {"apa", "american pale ale", "pale ale"},
    {"ipa", "india pale ale"},
    {"smash", "smadh"},
    {"tripel", "triple", "belgian tripel", "prvenstvo"},
    {"porter", "baltic", "batlic", "baltic porter"},
    {"stout", "ris", "imperial stout", "russian imperial stout", "rasputin", "old rasputin"},
    {"doppelbock", "bock", "bozicni", "bozicno", "christmas", "xmas"},
    {"sour", "kiselo", "kiseli"},
    {"quince", "dunja", "dunje"},
    {"raspberry", "malina", "maline"},
    {"mead", "medovina", "med"},
    {"gemist", "gemist ipa", "spritzer"},
    {"terapija", "therapy", "zmajska", "voss"},
    {"pokorny", "mumbo", "jumbo", "havidiceva"},
    {"c3", "neipa 4"},
]

STOPWORDS = {
    "a", "an", "and", "at", "by", "for", "from", "i", "in", "is", "it", "je",
    "na", "no", "of", "on", "or", "s", "sa", "sklopivo", "small", "style",
    "the", "to", "u", "v0", "v2", "za", "batch", "beer", "pivo", "craft",
    "homebrew", "homebrewing", "brewing", "brew", "edited", "dominik",
    "unknown", "specialty", "fruit", "american", "belgian", "german",
}

# Styles that commonly have long conditioning/aging windows before tasting posts.
LONG_AGING_KEYWORDS = {"stout", "porter", "tripel", "doppelbock", "mead", "sour", "pils", "lager"}


def strip_diacritics(text: str) -> str:
    """Fold Croatian/Latin diacritics (č, ć, š, ž, đ -> c, c, s, z, d) and lowercase."""
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def tokenize(text: str) -> set[str]:
    norm = strip_diacritics(text)
    raw_tokens = re.findall(r"[a-z0-9]+", norm)
    return {t for t in raw_tokens if len(t) >= 2 and t not in STOPWORDS}


def expand_synonyms(text: str) -> set[str]:
    """Return canonical concept tags detected in normalized text."""
    norm = strip_diacritics(text)
    tokens = tokenize(text)
    concepts: set[str] = set()
    for idx, group in enumerate(SYNONYM_GROUPS):
        for term in group:
            if " " in term:
                if term in norm:
                    concepts.add(f"syn:{idx}:{next(iter(sorted(group)))}")
                    break
            elif term in tokens:
                concepts.add(f"syn:{idx}:{next(iter(sorted(group)))}")
                break
    return concepts


def caption_batch_numbers(caption: str) -> list[int]:
    return list(dict.fromkeys(int(value) for value in re.findall(r"#(\d+)\b", caption)))


def canonicalize_ig_url(url: str) -> tuple[str | None, str | None]:
    """Return (canonical_url, shortcode) or (None, None) if not a valid Instagram post/reel URL."""
    match = IG_URL_RE.search(url.strip())
    if not match:
        return None, None
    kind = match.group(1).lower()
    if kind == "tv":
        kind = "reel"
    code = match.group(2)
    return f"https://www.instagram.com/{kind}/{code}/", code


def parse_date_flexible(raw: Any) -> date | None:
    if not raw:
        return None
    if isinstance(raw, (int, float)):
        try:
            return datetime.fromtimestamp(raw, tz=timezone.utc).date()
        except (ValueError, OSError):
            return None
    text = str(raw).strip()
    if not text:
        return None
    # Try ISO 8601 first (e.g. 2026-03-14T18:20:00Z or 2026-03-14)
    iso_match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if iso_match:
        try:
            return date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
        except ValueError:
            return None
    for fmt in (
        "%Y/%m/%d",
        "%d.%m.%Y",
        "%d.%m.%Y.",
        "%B %d, %Y",
        "%b %d, %Y",
        "%d %B %Y",
        "%d %b %Y",
    ):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def existing_shortcodes(media_data: dict[str, Any]) -> dict[str, str]:
    """Map Instagram shortcode -> batch_id for all entries already in batch_media.json."""
    mapping: dict[str, str] = {}
    for key, val in media_data.items():
        if key.startswith("_") or not isinstance(val, dict):
            continue
        for item in val.get("instagram", []) or []:
            url = item if isinstance(item, str) else item.get("url", "")
            _, code = canonicalize_ig_url(url)
            if code:
                mapping[code] = key
    return mapping


def batch_search_profile(batch: dict[str, Any]) -> dict[str, Any]:
    name = batch.get("name") or ""
    recipe_name = batch.get("recipe_name") or ""
    style = batch.get("style") or ""
    hops = batch.get("top_hops") or []
    combined_text = " ".join([name, recipe_name, style])
    hop_tokens = set()
    for hop in hops:
        hop_tokens |= tokenize(str(hop))
    is_long_aging = any(k in strip_diacritics(combined_text) for k in LONG_AGING_KEYWORDS)
    return {
        "batch": batch,
        "date": parse_date_flexible(batch.get("date")),
        "tokens": tokenize(combined_text),
        "concepts": expand_synonyms(combined_text),
        "hop_tokens": hop_tokens,
        "brew_number": batch.get("brew_number"),
        "is_long_aging": is_long_aging,
    }


def score_post_against_batch(post: dict[str, Any], profile: dict[str, Any]) -> tuple[float, list[str]]:
    """Compute a heuristic match score and human-readable reasons."""
    score = 0.0
    reasons: list[str] = []

    post_date = parse_date_flexible(post.get("date") or post.get("timestamp"))
    batch_date: date | None = profile["date"]
    batch = profile["batch"]

    caption = str(post.get("caption") or "")
    alt = str(post.get("alt") or "")
    visual_notes = str(post.get("visual_notes") or "")
    full_text = " ".join(part for part in (caption, alt, visual_notes) if part).strip()
    norm_text = strip_diacritics(full_text)
    post_tokens = tokenize(full_text)
    post_concepts = expand_synonyms(full_text)

    # 1. Explicit batch number reference (e.g. "#52", "batch 52", "tura 52")
    brew_num = profile["brew_number"]
    if brew_num is not None and full_text:
        num_pattern = rf"(?:#|batch\s*|tura\s*|kuhanje\s*){re.escape(str(brew_num))}\b"
        if re.search(num_pattern, norm_text):
            score += 45.0
            reasons.append(f"explicit batch #{brew_num} mention")

    # 2. Direct token overlap (batch/recipe name & style words)
    shared_tokens = sorted(post_tokens & profile["tokens"])
    if shared_tokens:
        token_pts = min(36.0, len(shared_tokens) * 14.0)
        score += token_pts
        reasons.append(f"keywords: {', '.join(shared_tokens[:5])}")

    # 3. Synonym / bilingual concept overlap
    shared_concepts = sorted(post_concepts & profile["concepts"])
    if shared_concepts:
        labels = [c.split(":", 2)[2] for c in shared_concepts]
        concept_pts = min(30.0, len(shared_concepts) * 16.0)
        score += concept_pts
        reasons.append(f"style/theme: {', '.join(labels[:4])}")

    # 4. Hop name matches
    shared_hops = sorted(post_tokens & profile["hop_tokens"])
    if shared_hops:
        score += min(20.0, len(shared_hops) * 10.0)
        reasons.append(f"hops: {', '.join(shared_hops[:4])}")

    # 5. Date proximity (post_date - batch_date)
    if post_date and batch_date:
        delta_days = (post_date - batch_date).days
        if -2 <= delta_days <= 2:
            score += 34.0
            reasons.append(f"brew-day window ({delta_days:+d}d)")
        elif 3 <= delta_days <= 21:
            score += 28.0
            reasons.append(f"fermentation/bottling window (+{delta_days}d)")
        elif 22 <= delta_days <= 50:
            score += 20.0
            reasons.append(f"tasting window (+{delta_days}d)")
        elif 51 <= delta_days <= 95:
            pts = 14.0 if profile["is_long_aging"] else 8.0
            score += pts
            reasons.append(f"late tasting/aging (+{delta_days}d)")
        elif 96 <= delta_days <= 180:
            pts = 6.0 if profile["is_long_aging"] else 0.0
            score += pts
            if pts > 0:
                reasons.append(f"long-aged style (+{delta_days}d)")
            else:
                reasons.append(f"distant date (+{delta_days}d)")
        elif delta_days > 180:
            score -= 10.0
            reasons.append(f"very old batch (+{delta_days}d)")
        elif -7 <= delta_days < -2:
            score -= 5.0
            reasons.append(f"shortly before brew ({delta_days}d)")
        else:
            score -= 30.0
            reasons.append(f"posted before brew ({delta_days}d)")

    # Small bonus if SRM / color words align with visual notes or caption
    srm = batch.get("color")
    if isinstance(srm, (int, float)) and norm_text:
        dark_words = {"dark", "black", "crno", "tamno", "stout", "porter", "doppelbock"}
        light_words = {"pale", "golden", "yellow", "svijetlo", "zlatno", "straw", "hazy"}
        if srm >= 20 and (post_tokens & dark_words):
            score += 6.0
            reasons.append(f"dark color matches SRM {srm:.1f}")
        elif srm <= 7 and (post_tokens & light_words):
            score += 4.0
            reasons.append(f"light color matches SRM {srm:.1f}")

    return round(score, 1), reasons


def classify_confidence(top_score: float, second_score: float) -> str:
    margin = top_score - second_score
    if top_score >= 52 and margin >= 10:
        return "HIGH"
    if top_score >= 30:
        return "MEDIUM"
    return "LOW"


def cmd_batches(args: argparse.Namespace) -> int:
    stats = load_json(Path(args.stats))
    media = load_json(Path(args.media)) if Path(args.media).exists() else {}
    timeline = stats.get("batch_timeline", [])

    print(f"Total batches: {len(timeline)}")
    print(f"{'Date':<11} {'#':<4} {'IG':<3} {'SRM':<5} {'Batch ID':<32} {'Name / Recipe (Style)'}")
    print("-" * 115)
    for b in reversed(timeline):
        bid = b["batch_id"]
        ig_count = len((media.get(bid) or {}).get("instagram") or [])
        srm = f"{b['color']:.1f}" if isinstance(b.get("color"), (int, float)) else "-"
        num = f"#{b['brew_number']}" if b.get("brew_number") is not None else "-"
        label = b["name"]
        if b.get("recipe_name") and b["recipe_name"] != b["name"]:
            label += f" / {b['recipe_name']}"
        label += f" ({b.get('style', 'Unknown')})"
        print(f"{b['date']:<11} {num:<4} {ig_count:<3} {srm:<5} {bid:<32} {label}")
    return 0


def cmd_match(args: argparse.Namespace) -> int:
    stats = load_json(Path(args.stats))
    media = load_json(Path(args.media)) if Path(args.media).exists() else {}
    raw_posts = load_json(Path(args.posts))
    if isinstance(raw_posts, dict) and "posts" in raw_posts:
        raw_posts = raw_posts["posts"]
    if not isinstance(raw_posts, list):
        print("Error: posts JSON must be a list of post objects (or {\"posts\": [...]}).", file=sys.stderr)
        return 1

    linked = existing_shortcodes(media)
    profiles = [batch_search_profile(b) for b in stats.get("batch_timeline", [])]

    proposals: list[dict[str, Any]] = []
    skipped = 0
    invalid = 0

    for idx, post in enumerate(raw_posts, start=1):
        if isinstance(post, str):
            post = {"url": post}
        canon_url, code = canonicalize_ig_url(str(post.get("url") or ""))
        if not canon_url or not code:
            invalid += 1
            continue
        if code in linked and not args.include_existing:
            skipped += 1
            continue

        explicit_numbers = caption_batch_numbers(str(post.get("caption") or ""))
        explicit_profiles = [prof for prof in profiles if prof["brew_number"] in explicit_numbers]
        if explicit_profiles:
            scored = [
                (100.0, [f"explicit caption batch #{prof['brew_number']}"], prof["batch"])
                for prof in explicit_profiles
            ]
        else:
            scored = []
            for prof in profiles:
                sc, reasons = score_post_against_batch(post, prof)
                scored.append((sc, reasons, prof["batch"]))
        scored.sort(key=lambda x: (x[0], x[2]["date"]), reverse=True)

        top_candidates = [
            {
                "batch_id": b["batch_id"],
                "brew_number": b.get("brew_number"),
                "date": b["date"],
                "name": b["name"],
                "recipe_name": b.get("recipe_name"),
                "style": b.get("style"),
                "srm": b.get("color"),
                "score": sc,
                "reasons": reasons,
            }
            for sc, reasons, b in scored[:3]
        ]

        top_score = top_candidates[0]["score"] if top_candidates else 0.0
        second_score = top_candidates[1]["score"] if len(top_candidates) > 1 else 0.0
        confidence = classify_confidence(top_score, second_score)

        proposals.append(
            {
                "index": idx,
                "url": canon_url,
                "shortcode": code,
                "post_date": str(parse_date_flexible(post.get("date") or post.get("timestamp")) or ""),
                "caption": (post.get("caption") or "").strip(),
                "visual_notes": (post.get("visual_notes") or "").strip(),
                "confidence": confidence,
                "already_linked_batch_id": linked.get(code),
                "best_batch_id": top_candidates[0]["batch_id"] if top_candidates and top_score > 0 else None,
                "candidates": top_candidates,
            }
        )

    print(
        f"Processed {len(raw_posts)} posts: {len(proposals)} to review, "
        f"{skipped} already linked, {invalid} invalid URLs.\n"
    )

    for bucket in ("HIGH", "MEDIUM", "LOW"):
        items = [p for p in proposals if p["confidence"] == bucket]
        if not items:
            continue
        print(f"=== {bucket} CONFIDENCE ({len(items)}) ===")
        for p in items:
            cap_preview = p["caption"].replace("\n", " ")[:90]
            print(f"\n[{p['post_date'] or 'no-date'}] {p['url']}")
            if cap_preview:
                print(f"  Caption: {cap_preview}")
            if p["visual_notes"]:
                print(f"  Visual:  {p['visual_notes'][:90]}")
            for rank, c in enumerate(p["candidates"], start=1):
                reasons = "; ".join(c["reasons"]) if c["reasons"] else "no strong signals"
                print(
                    f"  {rank}. score={c['score']:5.1f} | #{c['brew_number']} {c['date']} "
                    f"{c['name']} ({c['style']}) [{c['batch_id']}] -> {reasons}"
                )
        print()

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as f:
            json.dump(proposals, f, indent=2, ensure_ascii=False)
            f.write("\n")
        print(f"Saved proposals to {out_path}")

    return 0


def existing_batch_shortcodes(media_data: dict[str, Any]) -> set[tuple[str, str]]:
    """Return set of (batch_id, shortcode) pairs already in batch_media.json."""
    pairs: set[tuple[str, str]] = set()
    for key, val in media_data.items():
        if key.startswith("_") or not isinstance(val, dict):
            continue
        for item in val.get("instagram", []) or []:
            url = item if isinstance(item, str) else item.get("url", "")
            _, code = canonicalize_ig_url(url)
            if code:
                pairs.add((key, code))
    return pairs


def cmd_apply(args: argparse.Namespace) -> int:
    stats = load_json(Path(args.stats))
    valid_batch_ids = {b["batch_id"] for b in stats.get("batch_timeline", [])}

    media_path = Path(args.media)
    media = load_json(media_path) if media_path.exists() else {}
    existing_pairs = existing_batch_shortcodes(media)

    incoming = load_json(Path(args.matches))
    if isinstance(incoming, dict) and "matches" in incoming:
        incoming = incoming["matches"]
    if not isinstance(incoming, list):
        print("Error: matches JSON must be a list of {batch_id, url, caption?} objects.", file=sys.stderr)
        return 1

    added = 0
    skipped_dup = 0
    errors = 0

    for entry in incoming:
        batch_id = entry.get("batch_id") or entry.get("best_batch_id")
        raw_url = entry.get("url", "")
        caption = (entry.get("caption") or "").strip()

        if not batch_id or batch_id not in valid_batch_ids:
            print(f"Error: unknown batch_id '{batch_id}' for {raw_url}", file=sys.stderr)
            errors += 1
            continue

        canon_url, code = canonicalize_ig_url(raw_url)
        if not canon_url or not code:
            print(f"Error: invalid Instagram URL '{raw_url}'", file=sys.stderr)
            errors += 1
            continue

        if (batch_id, code) in existing_pairs:
            skipped_dup += 1
            continue

        batch_entry = media.setdefault(batch_id, {})
        ig_list = batch_entry.setdefault("instagram", [])
        item: dict[str, str] = {"url": canon_url}
        if caption:
            item["caption"] = caption
        ig_list.append(item)
        existing_pairs.add((batch_id, code))
        added += 1
        print(f"+ {batch_id} <- {canon_url}" + (f" ({caption})" if caption else ""))

    if errors:
        print(f"\nAborted: {errors} error(s) found; {media_path} was NOT modified.", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"\nDry run complete: would add {added} post(s), skip {skipped_dup} duplicate(s).")
        return 0

    with media_path.open("w", encoding="utf-8") as f:
        json.dump(media, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print(f"\nUpdated {media_path}: added {added} post(s), skipped {skipped_dup} duplicate(s).")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    stats = load_json(Path(args.stats))
    valid_batch_ids = {b["batch_id"] for b in stats.get("batch_timeline", [])}
    media_path = Path(args.media)

    try:
        media = load_json(media_path)
    except json.JSONDecodeError as exc:
        print(f"FAIL: {media_path} is not valid JSON: {exc}", file=sys.stderr)
        return 1

    errors: list[str] = []
    warnings: list[str] = []
    seen_codes: dict[str, str] = {}
    batches_with_media = 0
    total_ig = 0

    for key, val in media.items():
        if key.startswith("_"):
            continue
        if key not in valid_batch_ids:
            errors.append(f"Unknown batch ID '{key}' (not in brewing_statistics.json)")
        if not isinstance(val, dict):
            errors.append(f"Entry '{key}' must be a JSON object")
            continue

        ig_items = val.get("instagram") or []
        img_items = val.get("images") or []
        if ig_items or img_items:
            batches_with_media += 1

        if not isinstance(ig_items, list):
            errors.append(f"Entry '{key}'.instagram must be a list")
            continue

        for item in ig_items:
            url = item if isinstance(item, str) else item.get("url", "")
            canon_url, code = canonicalize_ig_url(url)
            if not canon_url or not code:
                errors.append(f"Invalid Instagram URL in '{key}': {url!r}")
                continue
            if url != canon_url:
                warnings.append(f"Non-canonical URL in '{key}': {url} (prefer {canon_url})")
            if code in seen_codes:
                warnings.append(
                    f"Duplicate Instagram shortcode {code} in '{key}' and '{seen_codes[code]}'"
                )
            else:
                seen_codes[code] = key
            total_ig += 1

    for w in warnings:
        print(f"WARN: {w}")
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)

    print(
        f"Validation {'PASSED' if not errors else 'FAILED'}: "
        f"{batches_with_media}/{len(valid_batch_ids)} batches have media, "
        f"{total_ig} Instagram post(s) linked, {len(warnings)} warning(s), {len(errors)} error(s)."
    )
    return 1 if errors else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Match Instagram posts to Brewfather batches.")
    parser.add_argument("--stats", default=str(DEFAULT_STATS_PATH), help="Path to brewing_statistics.json")
    parser.add_argument("--media", default=str(DEFAULT_MEDIA_PATH), help="Path to batch_media.json")
    sub = parser.add_subparsers(dest="command", required=True)

    p_batches = sub.add_parser("batches", help="List batches and current Instagram media counts")
    p_batches.set_defaults(func=cmd_batches)

    p_match = sub.add_parser("match", help="Score collected Instagram posts against batches")
    p_match.add_argument("posts", help="Path to JSON file containing scraped Instagram posts")
    p_match.add_argument("--out", help="Optional path to write full proposals JSON")
    p_match.add_argument("--include-existing", action="store_true", help="Include posts already in batch_media.json")
    p_match.set_defaults(func=cmd_match)

    p_apply = sub.add_parser("apply", help="Apply approved matches to batch_media.json")
    p_apply.add_argument("matches", help="Path to JSON file of approved [{batch_id, url, caption?}]")
    p_apply.add_argument("--dry-run", action="store_true", help="Preview changes without modifying batch_media.json")
    p_apply.set_defaults(func=cmd_apply)

    p_val = sub.add_parser("validate", help="Validate batch_media.json against brewing_statistics.json")
    p_val.set_defaults(func=cmd_validate)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
