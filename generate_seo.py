#!/usr/bin/env python3
"""
Static SEO Generator for Sklopivo Brews (https://sklopivo.beer)

Reads brewing_statistics.json, batch_media.json, and CNAME to generate:
1. Static, crawlable recipe pages at brews/<slug>/index.html with per-beer
   meta tags, Open Graph/Twitter cards, and Schema.org Recipe + BreadcrumbList JSON-LD.
2. Root sitemap.xml listing the homepage and every /brews/<slug>/ recipe page.
3. Synced JSON-LD (@graph) and <noscript> recipe directory inside index.html
   between explicit HTML comment markers.

Uses Python standard library only (zero extra dependencies for GitHub Actions).
"""

import argparse
import html
import json
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

DEFAULT_DOMAIN = "sklopivo.beer"
INSTAGRAM_URL = "https://www.instagram.com/sklopivo/"

JSONLD_START = "<!-- SEO:JSONLD:START -->"
JSONLD_END = "<!-- SEO:JSONLD:END -->"
NOSCRIPT_START = "<!-- SEO:NOSCRIPT:START -->"
NOSCRIPT_END = "<!-- SEO:NOSCRIPT:END -->"


def read_site_origin(repo_root: Path) -> str:
    """Resolve canonical HTTPS site origin from CNAME or default domain."""
    cname_path = repo_root / "CNAME"
    domain = DEFAULT_DOMAIN
    if cname_path.exists():
        for line in cname_path.read_text(encoding="utf-8").splitlines():
            cleaned = line.strip().lower()
            if cleaned:
                domain = cleaned.removeprefix("https://").removeprefix("http://").strip("/")
                break
    return f"https://{domain}"


def slugify(value: str) -> str:
    """Convert text (including Croatian diacritics) into a clean URL slug."""
    text = (value or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return slug or "brew"


def escape_html(value: Any) -> str:
    """Escape text safely for HTML content and attributes."""
    return html.escape("" if value is None else str(value), quote=True)


def safe_json_ld(payload: Dict[str, Any]) -> str:
    """Serialize JSON-LD safely for embedding inside a <script> tag."""
    return json.dumps(payload, indent=2, ensure_ascii=False).replace("</", "<\\/")


def srm_to_rgb(srm: Optional[float]) -> str:
    """Convert Brewfather SRM color value to authentic beer RGB."""
    if not srm or srm <= 0:
        return "rgb(255, 224, 130)"
    ranges = [
        (2, "rgb(255, 230, 153)"),
        (4, "rgb(255, 216, 120)"),
        (6, "rgb(255, 200, 80)"),
        (8, "rgb(255, 184, 50)"),
        (10, "rgb(250, 170, 40)"),
        (13, "rgb(245, 150, 30)"),
        (17, "rgb(225, 125, 20)"),
        (20, "rgb(200, 100, 20)"),
        (24, "rgb(160, 80, 20)"),
        (29, "rgb(130, 60, 20)"),
        (35, "rgb(100, 50, 20)"),
        (40, "rgb(70, 40, 20)"),
    ]
    for max_val, rgb in ranges:
        if srm <= max_val:
            return rgb
    return "rgb(40, 30, 20)"


def format_date_readable(iso_date: str) -> str:
    """Format YYYY-MM-DD as 'Dec 12, 2026'."""
    if not iso_date:
        return "Unknown date"
    try:
        dt = datetime.strptime(iso_date, "%Y-%m-%d")
        return dt.strftime("%b %-d, %Y")
    except ValueError:
        return iso_date


def format_number(value: Optional[float], decimals: int = 1) -> str:
    if value is None:
        return "N/A"
    return f"{float(value):.{decimals}f}"


def resolve_display_name(raw_name: str, recipe_name: str) -> str:
    clean_raw = (raw_name or "").strip()
    clean_recipe = (recipe_name or "").strip()
    if not clean_raw or clean_raw.lower() == "batch":
        return clean_recipe or "Unknown Batch"
    return clean_raw


def load_batches(stats: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build normalized list of batches sorted newest-first with deterministic slugs."""
    detailed = stats.get("detailed_batches") or {}
    timeline = [
        b for b in (stats.get("batch_timeline") or [])
        if b.get("brewer") == "Sklopivo" and b.get("status") != "Planning"
    ]
    # Sort chronologically first for deterministic collision disambiguation
    timeline.sort(key=lambda x: (x.get("date") or "", x.get("brew_number") or 0))

    seen: Dict[str, str] = {}
    records: List[Dict[str, Any]] = []
    for entry in timeline:
        batch_id = entry.get("batch_id") or ""
        detail = detailed.get(batch_id) or {}
        recipe = detail.get("recipe") or {}
        style_obj = recipe.get("style") or {}

        recipe_name = (entry.get("recipe_name") or recipe.get("name") or "").strip()
        display_name = detail.get("displayName") or resolve_display_name(entry.get("name") or "", recipe_name)
        brew_no = entry.get("brew_number") or detail.get("batchNo") or 0
        style_name = entry.get("style") or style_obj.get("name") or "Craft Beer"

        slug = entry.get("slug") or detail.get("slug")
        if not slug:
            name_slug = slugify(display_name or recipe_name)
            base_slug = f"{brew_no}-{name_slug}" if brew_no else name_slug
            slug = base_slug
            if slug in seen and seen[slug] != batch_id:
                suffix = re.sub(r"[^a-z0-9]", "", batch_id.lower())[:6] or "dup"
                slug = f"{base_slug}-{suffix}"
        seen[slug] = batch_id

        abv = detail.get("measuredAbv")
        if abv is None:
            abv = entry.get("abv") if entry.get("abv") else recipe.get("abv")
        og = detail.get("measuredOg")
        if og is None:
            og = entry.get("og") if entry.get("og") else recipe.get("og")
        fg = detail.get("measuredFg")
        if fg is None:
            fg = entry.get("fg") if entry.get("fg") else recipe.get("fg")
        ibu = entry.get("ibu") if entry.get("ibu") is not None else recipe.get("ibu")
        color = entry.get("color") or recipe.get("color") or recipe.get("estimatedColor") or 0
        batch_size = entry.get("batch_size") or recipe.get("batchSize") or 0
        efficiency = detail.get("efficiency") if detail.get("efficiency") is not None else recipe.get("efficiency")
        boil_time = recipe.get("boilTime") or (recipe.get("equipment") or {}).get("boilTime")

        records.append({
            "batch_id": batch_id,
            "slug": slug,
            "date": entry.get("date") or "",
            "brew_number": brew_no,
            "display_name": display_name,
            "recipe_name": recipe_name,
            "show_recipe_sub": bool(recipe_name and recipe_name.lower() != display_name.lower()),
            "style": style_name,
            "status": detail.get("status") or entry.get("status") or "Completed",
            "abv": abv,
            "ibu": ibu,
            "og": og,
            "fg": fg,
            "color": color,
            "batch_size": batch_size,
            "efficiency": efficiency,
            "boil_time": boil_time,
            "top_hops": entry.get("top_hops") or [],
            "notes": (recipe.get("notes") or "").strip(),
            "fermentables": recipe.get("fermentables") or [],
            "hops": recipe.get("hops") or [],
            "yeasts": recipe.get("yeasts") or [],
            "miscs": [
                m for m in (recipe.get("miscs") or [])
                if m and m.get("type") != "Water Agent" and not m.get("waterAdjustment")
            ],
        })

    # Newest first for site display and sitemap ordering
    records.sort(key=lambda x: (x["date"], x["brew_number"]), reverse=True)
    return records


def trim_clean(text: str, max_len: int) -> str:
    """Trim text cleanly on a word boundary so it never cuts mid-word."""
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= max_len:
        return cleaned
    clipped = cleaned[: max_len - 1]
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0]
    clipped = clipped.rstrip(" ,.;:&-/—")
    return clipped + "…"


def build_meta_description(batch: Dict[str, Any]) -> str:
    """Compose a clean <=155-char SEO meta description for Google search snippets."""
    title_part = f"Sklopivo #{batch['brew_number']} {batch['display_name']}"
    if batch["show_recipe_sub"]:
        with_sub = f"{title_part} ({batch['recipe_name']})"
        if len(with_sub) <= 68:
            title_part = with_sub
    style = batch["style"] if batch["style"] != "Unknown" else "Craft Beer"
    specs = []
    if batch["abv"]:
        specs.append(f"{float(batch['abv']):.1f}% ABV")
    if batch["ibu"] is not None and float(batch["ibu"]) > 0:
        specs.append(f"{round(float(batch['ibu']))} IBU")
    if batch["color"]:
        specs.append(f"{float(batch['color']):.1f} SRM")
    spec_str = ", ".join(specs)

    desc = f"{title_part} — {style} brewed {format_date_readable(batch['date'])} in Zagreb."
    if spec_str and len(f"{desc} {spec_str}.") <= 155:
        desc = f"{desc} {spec_str}."
    if batch["top_hops"]:
        hops_str = ", ".join(batch["top_hops"][:3])
        if len(f"{desc} Hops: {hops_str}.") <= 155:
            desc = f"{desc} Hops: {hops_str}."
    for extra in ("Full grain bill, hop schedule & yeast recipe.", "Full grain bill & recipe."):
        if len(f"{desc} {extra}") <= 155:
            desc = f"{desc} {extra}"
            break
    return trim_clean(desc, 155)


def build_og_description(batch: Dict[str, Any]) -> str:
    """Compose a crisp <=120-char social preview description (avoids mobile truncation)."""
    style = batch["style"] if batch["style"] != "Unknown" else "Craft Beer"
    base = f"Sklopivo #{batch['brew_number']} {batch['display_name']} — {style}"

    full_specs = []
    short_specs = []
    if batch["abv"]:
        full_specs.append(f"{float(batch['abv']):.1f}% ABV")
        short_specs.append(f"{float(batch['abv']):.1f}% ABV")
    if batch["ibu"] is not None and float(batch["ibu"]) > 0:
        full_specs.append(f"{round(float(batch['ibu']))} IBU")
        short_specs.append(f"{round(float(batch['ibu']))} IBU")
    if batch["color"]:
        full_specs.append(f"{float(batch['color']):.1f} SRM")

    date_str = format_date_readable(batch["date"])
    desc = f"{base} brewed {date_str}."
    if len(desc) > 120:
        desc = f"{base}."

    if full_specs and len(f"{desc} {', '.join(full_specs)}.") <= 120:
        desc = f"{desc} {', '.join(full_specs)}."
    elif short_specs and len(f"{desc} {', '.join(short_specs)}.") <= 120:
        desc = f"{desc} {', '.join(short_specs)}."

    if batch["top_hops"]:
        hops_two = ", ".join(batch["top_hops"][:2])
        hops_one = batch["top_hops"][0]
        if len(f"{desc} Hops: {hops_two}.") <= 120:
            desc = f"{desc} Hops: {hops_two}."
        elif len(f"{desc} {hops_one} hops.") <= 120:
            desc = f"{desc} {hops_one} hops."

    return trim_clean(desc, 120)


def build_recipe_ingredients(batch: Dict[str, Any]) -> List[str]:
    """Build clean human-readable ingredient strings for Schema.org Recipe."""
    items: List[str] = []
    ferms = batch["fermentables"]
    total_kg = sum(float(f.get("amount") or 0) for f in ferms)
    for f in ferms:
        amt = float(f.get("amount") or 0)
        amt_str = f"{amt * 1000:.0f} g" if 0 < amt < 0.1 else f"{amt:.2f} kg"
        pct = f" ({amt / total_kg * 100:.1f}%)" if total_kg > 0 else ""
        items.append(f"{amt_str} {f.get('name', 'Malt')}{pct}")

    for h in batch["hops"]:
        amt = float(h.get("amount") or 0)
        use = h.get("use") or "Addition"
        time_val = h.get("time")
        time_str = ""
        if time_val:
            is_day = (h.get("timeUnit") or "").lower() in ("day", "days") or use.lower() == "dry hop"
            unit = ("day" if time_val == 1 else "days") if is_day else "min"
            time_str = f" @ {time_val} {unit}"
        items.append(f"{amt:.1f} g {h.get('name', 'Hop')} ({use}{time_str})")

    for y in batch["yeasts"]:
        prefix = " ".join(p for p in (y.get("laboratory"), y.get("productId")) if p)
        label = f"{prefix} — {y.get('name', 'Yeast')}" if prefix else y.get("name", "Yeast")
        items.append(f"Yeast: {label}")

    for m in batch["miscs"]:
        amt = m.get("amount")
        amt_str = ""
        if amt is not None:
            num = float(amt)
            amt_str = f"{int(num) if num.is_integer() else f'{num:.1f}'} {m.get('unit') or ''}".strip() + " "
        use = " · ".join(p for p in (m.get("type"), m.get("use")) if p)
        suffix = f" ({use})" if use else ""
        items.append(f"{amt_str}{m.get('name', 'Addition')}{suffix}")

    return items


def status_badge_html(status: str) -> str:
    norm = (status or "Completed").lower()
    if norm in ("fermenting", "conditioning"):
        return f'<span class="badge badge-fermenting"><span class="pulse-dot"></span>{escape_html(status)}</span>'
    if norm == "archived":
        return f'<span class="badge badge-archived">{escape_html(status)}</span>'
    return f'<span class="badge badge-completed">{escape_html(status or "Completed")}</span>'


def render_recipe_page(
    batch: Dict[str, Any],
    media: Optional[Dict[str, Any]],
    prev_batch: Optional[Dict[str, Any]],
    next_batch: Optional[Dict[str, Any]],
    related_batches: List[Dict[str, Any]],
    site_origin: str,
) -> str:
    """Render a complete standalone static HTML recipe page for a batch."""
    slug = batch["slug"]
    canonical_url = f"{site_origin}/brews/{slug}/"
    og_image_url = f"{site_origin}/og-image.png"
    style_display = batch["style"] if batch["style"] != "Unknown" else "Craft Beer"
    page_title = f"{batch['display_name']} (#{batch['brew_number']}) — {style_display} Recipe | Sklopivo Brews"
    meta_desc = build_meta_description(batch)
    og_desc = build_og_description(batch)
    beer_rgb = srm_to_rgb(batch["color"])
    brew_date_readable = format_date_readable(batch["date"])

    # Structured Data (@graph: BreadcrumbList + Recipe)
    keywords = [
        batch["display_name"],
        style_display,
        "Sklopivo",
        "craft beer recipe",
        "homebrew recipe",
        "Zagreb homebrew",
        "kućno pivarstvo",
    ]
    if batch["show_recipe_sub"]:
        keywords.append(batch["recipe_name"])
    keywords.extend(batch["top_hops"][:4])
    # Deduplicate preserving order
    dedup_keywords = list(dict.fromkeys(k for k in keywords if k))

    recipe_ld: Dict[str, Any] = {
        "@type": "Recipe",
        "@id": f"{canonical_url}#recipe",
        "name": f"{batch['display_name']} (Sklopivo #{batch['brew_number']})",
        "description": meta_desc,
        "url": canonical_url,
        "image": [og_image_url],
        "author": {
            "@type": "Organization",
            "name": "Sklopivo",
            "url": f"{site_origin}/",
            "sameAs": [INSTAGRAM_URL],
        },
        "datePublished": batch["date"],
        "recipeCategory": style_display,
        "recipeCuisine": "Croatian Craft Homebrew",
        "keywords": ", ".join(dedup_keywords),
        "recipeIngredient": build_recipe_ingredients(batch),
    }
    if batch["batch_size"]:
        size_val = float(batch["batch_size"])
        recipe_ld["recipeYield"] = f"{int(size_val) if size_val.is_integer() else f'{size_val:.1f}'} L"
    if batch["boil_time"]:
        recipe_ld["cookTime"] = f"PT{int(round(float(batch['boil_time'])))}M"

    breadcrumb_ld = {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": 1,
                "name": "Sklopivo Brews",
                "item": f"{site_origin}/",
            },
            {
                "@type": "ListItem",
                "position": 2,
                "name": "Brewing Archive",
                "item": f"{site_origin}/#archive",
            },
            {
                "@type": "ListItem",
                "position": 3,
                "name": f"#{batch['brew_number']} {batch['display_name']}",
                "item": canonical_url,
            },
        ],
    }

    graph_ld = {
        "@context": "https://schema.org",
        "@graph": [breadcrumb_ld, recipe_ld],
    }

    # Stats cards
    stat_items: List[Tuple[str, str, bool]] = [
        ("Batch Size", f"{float(batch['batch_size']):g} L" if batch["batch_size"] else "N/A", False),
        ("ABV", f"{float(batch['abv']):.1f}%" if batch["abv"] else "N/A", False),
        ("IBU", f"{float(batch['ibu']):.1f}" if batch["ibu"] is not None else "N/A", False),
        ("Color", f"{float(batch['color']):.1f} SRM" if batch["color"] else "N/A", bool(batch["color"])),
        ("OG", f"{float(batch['og']):.3f}" if batch["og"] else "N/A", False),
        ("FG", f"{float(batch['fg']):.3f}" if batch["fg"] else "N/A", False),
        ("Efficiency", f"{float(batch['efficiency']):.1f}%" if batch["efficiency"] is not None else "N/A", False),
        ("Boil Time", f"{int(round(float(batch['boil_time'])))} min" if batch["boil_time"] else "N/A", False),
    ]
    stats_html = "\n".join(
        f"""                <div class="stat-box">
                    <div class="stat-label">{escape_html(label)}</div>
                    <div class="stat-val"><span>{escape_html(val)}</span>{'<span class="srm-swatch" style="background:' + beer_rgb + ';"></span>' if has_swatch else ''}</div>
                </div>"""
        for label, val, has_swatch in stat_items
    )

    # Notes section
    notes_html = ""
    if batch["notes"]:
        notes_html = f"""
        <section class="card-section">
            <h2 class="section-heading">Brewer's Notes</h2>
            <p class="notes-body">{escape_html(batch['notes'])}</p>
        </section>"""

    # Grains
    ferms = batch["fermentables"]
    total_kg = sum(float(f.get("amount") or 0) for f in ferms)
    if ferms:
        grain_rows = []
        for f in ferms:
            amt = float(f.get("amount") or 0)
            amt_disp = f"{amt * 1000:.0f} g" if 0 < amt < 0.1 else f"{amt:.2f} kg"
            pct = f"{(amt / total_kg * 100):.1f}%" if total_kg > 0 else "0.0%"
            grain_rows.append(
                f'                <li><span class="item-name">{escape_html(f.get("name", "Unknown"))}</span>'
                f'<span class="item-amount">{escape_html(amt_disp)} ({pct})</span></li>'
            )
        grains_list_html = "\n".join(grain_rows)
    else:
        grains_list_html = '                <li><span class="item-name">No grain data available</span></li>'

    # Hops
    hops = batch["hops"]
    if hops:
        hop_rows = []
        for h in hops:
            amt = float(h.get("amount") or 0)
            timing = h.get("use") or "Addition"
            time_str = ""
            if h.get("time"):
                tval = h["time"]
                is_day = (h.get("timeUnit") or "").lower() in ("day", "days") or timing.lower() == "dry hop"
                unit = ("day" if tval == 1 else "days") if is_day else "min"
                time_str = f" @ {tval} {unit}"
            hop_rows.append(
                f'                <li><span class="item-name">{escape_html(h.get("name", "Unknown"))}'
                f'<span class="item-meta">&middot; {escape_html(timing + time_str)}</span></span>'
                f'<span class="item-amount">{amt:.1f} g</span></li>'
            )
        hops_list_html = "\n".join(hop_rows)
    else:
        hops_list_html = '                <li><span class="item-name">No hop data available</span></li>'

    # Yeasts
    yeasts = batch["yeasts"]
    if yeasts:
        yeast_rows = []
        for y in yeasts:
            prefix = " ".join(p for p in (y.get("laboratory"), y.get("productId")) if p)
            label = f"{prefix} — {y.get('name', 'Unknown')}" if prefix else y.get("name", "Unknown")
            att = f"{y['attenuation']}% att." if y.get("attenuation") else ""
            yeast_rows.append(
                f'                <li><span class="item-name">{escape_html(label)}</span>'
                f'<span class="item-amount">{escape_html(att)}</span></li>'
            )
        yeasts_list_html = "\n".join(yeast_rows)
    else:
        yeasts_list_html = '                <li><span class="item-name">No yeast data available</span></li>'

    # Additions & Adjuncts
    miscs_html = ""
    if batch["miscs"]:
        misc_rows = []
        for m in batch["miscs"]:
            amt_str = ""
            if m.get("amount") is not None:
                num = float(m["amount"])
                amt_str = f"{int(num) if num.is_integer() else f'{num:.1f}'} {m.get('unit') or ''}".strip()
            use_parts = " · ".join(p for p in (m.get("type"), m.get("use")) if p)
            meta_span = f'<span class="item-meta">&middot; {escape_html(use_parts)}</span>' if use_parts else ""
            misc_rows.append(
                f'                <li><span class="item-name">{escape_html(m.get("name", "Unknown"))}{meta_span}</span>'
                f'<span class="item-amount">{escape_html(amt_str)}</span></li>'
            )
        miscs_html = f"""
        <section class="card-section">
            <h2 class="section-heading">Additions &amp; Adjuncts</h2>
            <ul class="recipe-list">
{chr(10).join(misc_rows)}
            </ul>
        </section>"""

    # Media Gallery
    media_html = ""
    if media:
        ig_posts = media.get("instagram") or []
        images = media.get("images") or []
        if ig_posts or images:
            media_cards = []
            for idx, post in enumerate(ig_posts, start=1):
                post_url = post if isinstance(post, str) else post.get("url", "")
                if not post_url:
                    continue
                caption = post.get("caption", "") if isinstance(post, dict) else ""
                embed_url = post_url.rstrip("/") + "/embed/"
                media_cards.append(f"""                <div class="media-item">
                    <iframe class="instagram-embed" src="{escape_html(embed_url)}" loading="lazy" scrolling="auto" title="{escape_html(batch['display_name'])} Instagram post {idx}"></iframe>
                    <div class="media-footer">
                        <span class="media-caption">{escape_html(caption) if caption else 'Instagram post'}</span>
                        <a class="instagram-link" href="{escape_html(post_url)}" target="_blank" rel="noopener noreferrer">Open on Instagram &#8599;</a>
                    </div>
                </div>""")
            for img in images:
                img_url = img.get("url", "")
                if not img_url:
                    continue
                resolved_img = img_url if img_url.startswith(("http://", "https://", "/")) else f"../../{img_url}"
                alt = img.get("alt") or f"{batch['display_name']} brew photo"
                cap_html = f'<div class="media-footer"><span class="media-caption">{escape_html(img["caption"])}</span></div>' if img.get("caption") else ""
                media_cards.append(f"""                <div class="media-item">
                    <img src="{escape_html(resolved_img)}" alt="{escape_html(alt)}" class="media-image" loading="lazy">
                    {cap_html}
                </div>""")
            if media_cards:
                media_html = f"""
        <section class="card-section">
            <h2 class="section-heading">Brew Gallery</h2>
            <div class="media-grid">
{chr(10).join(media_cards)}
            </div>
        </section>"""

    # Prev / Next navigation
    nav_links = []
    if prev_batch:
        nav_links.append(
            f'<a class="pager-card" href="../{escape_html(prev_batch["slug"])}/">'
            f'<span class="pager-dir">&larr; Previous Brew</span>'
            f'<span class="pager-name">#{escape_html(prev_batch["brew_number"])} {escape_html(prev_batch["display_name"])}</span>'
            f'<span class="pager-meta">{escape_html(format_date_readable(prev_batch["date"]))}</span>'
            f'</a>'
        )
    else:
        nav_links.append('<div></div>')

    if next_batch:
        nav_links.append(
            f'<a class="pager-card pager-next" href="../{escape_html(next_batch["slug"])}/">'
            f'<span class="pager-dir">Next Brew &rarr;</span>'
            f'<span class="pager-name">#{escape_html(next_batch["brew_number"])} {escape_html(next_batch["display_name"])}</span>'
            f'<span class="pager-meta">{escape_html(format_date_readable(next_batch["date"]))}</span>'
            f'</a>'
        )
    else:
        nav_links.append('<div></div>')

    # Related brews of same style
    related_html = ""
    if related_batches:
        rel_cards = []
        for rb in related_batches:
            rb_color = srm_to_rgb(rb["color"])
            abv_str = f"{float(rb['abv']):.1f}% ABV" if rb["abv"] else ""
            ibu_str = f"{round(float(rb['ibu']))} IBU" if rb["ibu"] else ""
            meta_str = " · ".join(p for p in (format_date_readable(rb["date"]), abv_str, ibu_str) if p)
            rel_cards.append(
                f'                <a class="related-card" href="../{escape_html(rb["slug"])}/" style="--beer-color:{rb_color};">'
                f'<span class="related-num">#{escape_html(rb["brew_number"])}</span>'
                f'<span class="related-title">{escape_html(rb["display_name"])}</span>'
                f'<span class="related-meta">{escape_html(meta_str)}</span>'
                f'</a>'
            )
        related_html = f"""
        <section class="card-section">
            <h2 class="section-heading">More {escape_html(style_display)} Brews by Sklopivo</h2>
            <div class="related-grid">
{chr(10).join(rel_cards)}
            </div>
        </section>"""

    recipe_sub_html = (
        f'<p class="recipe-sub">Recipe: {escape_html(batch["recipe_name"])}</p>'
        if batch["show_recipe_sub"] else ""
    )

    hop_pills_html = "".join(
        f'<span class="hop-pill">{escape_html(h)}</span>'
        for h in batch["top_hops"][:4]
    )

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="nordic">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{escape_html(page_title)}</title>
    <meta name="description" content="{escape_html(meta_desc)}">
    <meta name="robots" content="index, follow, max-image-preview:large">
    <meta name="theme-color" content="#070c0a">
    <script>
        (function () {{
            var p = new URLSearchParams(window.location.search).get('theme');
            if (p === 'nuclear' || p === 'nordic') {{
                document.documentElement.setAttribute('data-theme', p);
                var m = document.querySelector('meta[name="theme-color"]');
                if (m) m.setAttribute('content', p === 'nuclear' ? '#08080a' : '#070c0a');
            }}
        }})();
    </script>
    <link rel="canonical" href="{escape_html(canonical_url)}">

    <!-- Open Graph -->
    <meta property="og:type" content="article">
    <meta property="og:site_name" content="Sklopivo Brews">
    <meta property="og:locale" content="en_US">
    <meta property="og:title" content="{escape_html(page_title)}">
    <meta property="og:description" content="{escape_html(og_desc)}">
    <meta property="og:url" content="{escape_html(canonical_url)}">
    <meta property="og:image" content="{escape_html(og_image_url)}">
    <meta property="og:image:width" content="1200">
    <meta property="og:image:height" content="630">
    <meta property="og:image:alt" content="Sklopivo Brews — {escape_html(batch['display_name'])} craft beer recipe">
    <meta property="article:published_time" content="{escape_html(batch['date'])}">

    <!-- Twitter Card -->
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="{escape_html(page_title)}">
    <meta name="twitter:description" content="{escape_html(og_desc)}">
    <meta name="twitter:image" content="{escape_html(og_image_url)}">
    <meta name="twitter:image:alt" content="Sklopivo Brews — {escape_html(batch['display_name'])} craft beer recipe">

    <!-- Favicons & Manifest -->
    <link rel="icon" type="image/x-icon" href="../../favicon.ico">
    <link rel="icon" type="image/png" sizes="16x16" href="../../favicon-16x16.png">
    <link rel="icon" type="image/png" sizes="32x32" href="../../favicon-32x32.png">
    <link rel="icon" type="image/png" sizes="192x192" href="../../favicon-192x192.png">
    <link rel="icon" type="image/png" sizes="512x512" href="../../favicon-512x512.png">
    <link rel="apple-touch-icon" href="../../apple-touch-icon.png">
    <link rel="manifest" href="../../site.webmanifest">

    <!-- Fonts (async preload to avoid render-blocking FCP) -->
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link rel="preload" as="style" href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700&family=Space+Grotesk:wght@500;600;700&family=Varela+Round&display=swap" onload="this.onload=null;this.rel='stylesheet'">
    <noscript><link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700&family=Space+Grotesk:wght@500;600;700&family=Varela+Round&display=swap" rel="stylesheet"></noscript>

    <!-- Structured Data -->
    <script type="application/ld+json">
{safe_json_ld(graph_ld)}
    </script>

    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        /* Original theme ("Modernized Nuclear") preserved on :root — switch anytime via data-theme="nuclear" or ?theme=nuclear */
        :root {{
            --bg: #08080a;
            --nav-bg: rgba(8, 8, 10, 0.88);
            --surface: #121317;
            --surface-elevated: #181a20;
            --border: rgba(217, 255, 0, 0.14);
            --border-subtle: rgba(255, 255, 255, 0.08);
            --border-strong: rgba(217, 255, 0, 0.48);
            --primary: #d9ff00;
            --primary-soft: rgba(217, 255, 0, 0.12);
            --primary-border: rgba(217, 255, 0, 0.35);
            --secondary: #00ff48;
            --secondary-soft: rgba(0, 255, 72, 0.12);
            --secondary-border: rgba(0, 255, 72, 0.4);
            --text-primary: #eef0f4;
            --text-secondary: #a7adb8;
            --text-muted: #8b92a1;
            --beer-color: {beer_rgb};
            --font-display: 'Space Grotesk', 'Varela Round', -apple-system, BlinkMacSystemFont, sans-serif;
            --font-body: 'Varela Round', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            --font-mono: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace;
        }}
        :root[data-theme="nordic"] {{
            --bg: #070c0a;
            --nav-bg: rgba(7, 12, 10, 0.88);
            --surface: #0f1a16;
            --surface-elevated: #14231e;
            --border: rgba(230, 195, 92, 0.22);
            --border-subtle: rgba(230, 195, 92, 0.11);
            --border-strong: rgba(230, 195, 92, 0.56);
            --primary: #e6c35c;
            --primary-soft: rgba(230, 195, 92, 0.12);
            --primary-border: rgba(230, 195, 92, 0.38);
            --secondary: #4ade80;
            --secondary-soft: rgba(74, 222, 128, 0.12);
            --secondary-border: rgba(74, 222, 128, 0.38);
            --text-primary: #f4f2eb;
            --text-secondary: #adbab3;
            --text-muted: #84968e;
        }}
        :root[data-theme="nordic"] body {{
            background-image:
                radial-gradient(ellipse 65% 45% at 50% -10%, rgba(34, 84, 61, 0.22) 0%, transparent 70%),
                radial-gradient(ellipse 40% 30% at 85% 5%, rgba(230, 195, 92, 0.08) 0%, transparent 65%);
            background-attachment: fixed;
        }}
        body {{
            font-family: var(--font-body);
            background: var(--bg);
            color: var(--text-primary);
            line-height: 1.55;
            overflow-x: hidden;
            -webkit-font-smoothing: antialiased;
        }}
        a {{ color: inherit; }}
        :focus-visible {{ outline: 2px solid var(--primary); outline-offset: 2px; }}

        .top-nav {{
            position: sticky;
            top: 0;
            z-index: 100;
            background: var(--nav-bg);
            backdrop-filter: blur(14px);
            -webkit-backdrop-filter: blur(14px);
            border-bottom: 1px solid var(--border);
        }}
        .top-nav-inner {{
            max-width: 980px;
            margin: 0 auto;
            padding: 0.7rem 1.25rem;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 1rem;
        }}
        .nav-brand {{
            display: inline-flex;
            align-items: center;
            gap: 0.65rem;
            text-decoration: none;
            font-family: var(--font-display);
            font-weight: 700;
            font-size: 1.05rem;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            color: var(--primary);
        }}
        .nav-brand img {{
            width: 32px;
            height: 32px;
            border-radius: 6px;
            border: 1px solid var(--primary-border);
        }}
        .nav-actions {{
            display: flex;
            align-items: center;
            gap: 0.6rem;
            flex-wrap: wrap;
        }}
        .nav-btn {{
            text-decoration: none;
            font-size: 0.84rem;
            padding: 0.42rem 0.85rem;
            border-radius: 999px;
            border: 1px solid var(--border-subtle);
            background: var(--surface);
            color: var(--text-secondary);
            transition: border-color 0.2s, color 0.2s, background 0.2s;
        }}
        .nav-btn:hover {{
            border-color: var(--border-strong);
            color: var(--primary);
        }}
        .nav-btn-primary {{
            border-color: var(--primary-border);
            color: var(--primary);
            background: var(--primary-soft);
        }}
        .nav-btn-primary:hover {{
            background: var(--primary);
            color: var(--bg);
        }}

        .page-wrap {{
            max-width: 980px;
            margin: 0 auto;
            padding: 1.5rem 1.25rem 3.5rem;
        }}
        .breadcrumbs {{
            display: flex;
            align-items: center;
            flex-wrap: wrap;
            gap: 0.45rem;
            font-size: 0.82rem;
            color: var(--text-muted);
            margin-bottom: 1.25rem;
        }}
        .breadcrumbs a {{
            text-decoration: none;
            color: var(--text-secondary);
        }}
        .breadcrumbs a:hover {{ color: var(--primary); }}

        .recipe-hero {{
            position: relative;
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 14px;
            padding: 1.6rem 1.6rem 1.45rem;
            overflow: hidden;
            margin-bottom: 1.4rem;
        }}
        .recipe-hero::before {{
            content: '';
            position: absolute;
            top: 0;
            left: 0;
            right: 0;
            height: 5px;
            background: var(--beer-color);
        }}
        .meta-row {{
            display: flex;
            align-items: center;
            flex-wrap: wrap;
            gap: 0.6rem;
            margin-bottom: 0.75rem;
        }}
        .badge {{
            display: inline-flex;
            align-items: center;
            gap: 0.4rem;
            padding: 0.22rem 0.62rem;
            border-radius: 999px;
            font-family: var(--font-mono);
            font-size: 0.72rem;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.04em;
        }}
        .badge-fermenting {{
            background: var(--secondary-soft);
            border: 1px solid var(--secondary-border);
            color: var(--secondary);
        }}
        .badge-completed {{
            background: var(--primary-soft);
            border: 1px solid var(--primary-border);
            color: var(--primary);
        }}
        .badge-archived {{
            background: rgba(255, 255, 255, 0.06);
            border: 1px solid var(--border-subtle);
            color: var(--text-secondary);
        }}
        .pulse-dot {{
            width: 7px;
            height: 7px;
            border-radius: 50%;
            background: var(--secondary);
            box-shadow: 0 0 8px var(--secondary);
        }}
        .batch-num {{
            font-family: var(--font-mono);
            font-size: 0.84rem;
            font-weight: 700;
            color: var(--primary);
        }}
        .batch-date {{
            font-family: var(--font-mono);
            font-size: 0.82rem;
            color: var(--text-secondary);
        }}
        h1.beer-title {{
            font-family: var(--font-display);
            font-size: clamp(1.75rem, 4vw, 2.5rem);
            font-weight: 700;
            line-height: 1.15;
            letter-spacing: -0.02em;
            color: var(--text-primary);
            margin-bottom: 0.35rem;
        }}
        .recipe-sub {{
            font-size: 0.96rem;
            color: var(--text-secondary);
            margin-bottom: 0.55rem;
        }}
        .tag-row {{
            display: flex;
            flex-wrap: wrap;
            gap: 0.45rem;
            margin-top: 0.8rem;
        }}
        .style-pill {{
            padding: 0.25rem 0.68rem;
            border-radius: 999px;
            background: rgba(255, 255, 255, 0.07);
            border: 1px solid rgba(255, 255, 255, 0.14);
            font-size: 0.8rem;
            color: var(--text-primary);
        }}
        .hop-pill {{
            padding: 0.25rem 0.65rem;
            border-radius: 999px;
            background: var(--surface-elevated);
            border: 1px solid var(--border-subtle);
            font-family: var(--font-mono);
            font-size: 0.74rem;
            color: var(--text-secondary);
        }}

        .card-section {{
            background: var(--surface);
            border: 1px solid var(--border-subtle);
            border-radius: 12px;
            padding: 1.3rem 1.4rem;
            margin-bottom: 1.15rem;
        }}
        .section-heading {{
            font-family: var(--font-display);
            font-size: 1.05rem;
            font-weight: 600;
            color: var(--primary);
            letter-spacing: 0.02em;
            margin-bottom: 0.95rem;
        }}
        .stats-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
            gap: 0.75rem;
        }}
        .stat-box {{
            background: var(--surface-elevated);
            border: 1px solid var(--border-subtle);
            border-radius: 10px;
            padding: 0.78rem 0.9rem;
        }}
        .stat-label {{
            font-size: 0.72rem;
            text-transform: uppercase;
            letter-spacing: 0.06em;
            color: var(--text-muted);
            margin-bottom: 0.25rem;
        }}
        .stat-val {{
            font-family: var(--font-mono);
            font-size: 1.08rem;
            font-weight: 700;
            color: var(--text-primary);
            display: flex;
            align-items: center;
            gap: 0.45rem;
        }}
        .srm-swatch {{
            display: inline-block;
            width: 16px;
            height: 16px;
            border-radius: 50%;
            border: 1px solid rgba(255, 255, 255, 0.25);
            flex-shrink: 0;
        }}
        .notes-body {{
            white-space: pre-wrap;
            color: var(--text-secondary);
            font-size: 0.95rem;
            line-height: 1.65;
        }}
        .recipe-list {{
            list-style: none;
            display: flex;
            flex-direction: column;
            gap: 0.55rem;
        }}
        .recipe-list li {{
            display: flex;
            justify-content: space-between;
            align-items: baseline;
            gap: 1rem;
            padding: 0.62rem 0.85rem;
            border-radius: 8px;
            background: var(--surface-elevated);
            border: 1px solid var(--border-subtle);
            font-size: 0.92rem;
        }}
        .item-name {{ color: var(--text-primary); min-width: 0; word-break: break-word; }}
        .item-meta {{ color: var(--text-muted); font-size: 0.82rem; margin-left: 0.4rem; }}
        .item-amount {{
            font-family: var(--font-mono);
            font-size: 0.85rem;
            color: var(--primary);
            white-space: nowrap;
            flex-shrink: 0;
        }}

        .media-grid {{
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 1rem;
        }}
        .media-item {{
            background: var(--surface-elevated);
            border: 1px solid var(--border-subtle);
            border-radius: 10px;
            overflow: hidden;
        }}
        .instagram-embed {{
            width: 100%;
            min-height: 440px;
            border: 0;
            display: block;
            background: #fff;
        }}
        .media-image {{
            width: 100%;
            height: auto;
            display: block;
        }}
        .media-footer {{
            padding: 0.7rem 0.9rem;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 0.75rem;
            font-size: 0.82rem;
        }}
        .media-caption {{ color: var(--text-secondary); }}
        .instagram-link {{
            color: var(--primary);
            text-decoration: none;
            font-family: var(--font-mono);
            font-size: 0.78rem;
            white-space: nowrap;
        }}
        .instagram-link:hover {{ text-decoration: underline; }}

        .pager-grid {{
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 0.85rem;
            margin: 1.5rem 0 1.25rem;
        }}
        .pager-card {{
            display: flex;
            flex-direction: column;
            gap: 0.2rem;
            text-decoration: none;
            padding: 0.95rem 1.1rem;
            background: var(--surface);
            border: 1px solid var(--border-subtle);
            border-radius: 10px;
            transition: border-color 0.2s, transform 0.2s;
        }}
        .pager-card:hover {{
            border-color: var(--border-strong);
            transform: translateY(-1px);
        }}
        .pager-next {{ text-align: right; }}
        .pager-dir {{
            font-family: var(--font-mono);
            font-size: 0.74rem;
            color: var(--primary);
            text-transform: uppercase;
            letter-spacing: 0.05em;
        }}
        .pager-name {{
            font-family: var(--font-display);
            font-weight: 600;
            font-size: 0.98rem;
            color: var(--text-primary);
        }}
        .pager-meta {{
            font-family: var(--font-mono);
            font-size: 0.76rem;
            color: var(--text-muted);
        }}

        .related-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
            gap: 0.75rem;
        }}
        .related-card {{
            position: relative;
            display: flex;
            flex-direction: column;
            gap: 0.25rem;
            text-decoration: none;
            padding: 0.9rem 1rem;
            background: var(--surface-elevated);
            border: 1px solid var(--border-subtle);
            border-left: 3px solid var(--beer-color, var(--primary));
            border-radius: 10px;
            transition: border-color 0.2s;
        }}
        .related-card:hover {{ border-color: var(--border-strong); }}
        .related-num {{
            font-family: var(--font-mono);
            font-size: 0.75rem;
            color: var(--primary);
        }}
        .related-title {{
            font-family: var(--font-display);
            font-weight: 600;
            font-size: 0.96rem;
            color: var(--text-primary);
        }}
        .related-meta {{
            font-family: var(--font-mono);
            font-size: 0.74rem;
            color: var(--text-muted);
        }}

        footer {{
            border-top: 1px solid var(--border-subtle);
            padding: 1.75rem 1.25rem 2.5rem;
            text-align: center;
            color: var(--text-muted);
            font-size: 0.84rem;
        }}
        footer a {{
            color: var(--primary);
            text-decoration: underline;
            text-underline-offset: 3px;
        }}
        footer a:hover {{ color: var(--text-primary); }}

        @media (max-width: 640px) {{
            .recipe-hero {{ padding: 1.25rem 1.1rem; }}
            .card-section {{ padding: 1.05rem; }}
            .media-grid {{ grid-template-columns: 1fr; }}
            .pager-grid {{ grid-template-columns: 1fr; }}
            .pager-next {{ text-align: left; }}
            .recipe-list li {{ flex-direction: column; gap: 0.25rem; }}
        }}
    </style>
</head>
<body>
    <nav class="top-nav" aria-label="Primary">
        <div class="top-nav-inner">
            <a href="../../" class="nav-brand">
                <img src="../../sklopivo_logo.png" alt="Sklopivo Logo" width="32" height="32">
                <span>Sklopivo</span>
            </a>
            <div class="nav-actions">
                <a href="../../#archive" class="nav-btn">All Brews</a>
                <a href="../../#batch/{escape_html(batch['batch_id'])}" class="nav-btn nav-btn-primary">Open in Dashboard</a>
            </div>
        </div>
    </nav>

    <main class="page-wrap">
        <nav class="breadcrumbs" aria-label="Breadcrumb">
            <a href="../../">Home</a>
            <span aria-hidden="true">/</span>
            <a href="../../#archive">Brewing Archive</a>
            <span aria-hidden="true">/</span>
            <span aria-current="page">#{escape_html(batch['brew_number'])} {escape_html(batch['display_name'])}</span>
        </nav>

        <article>
            <header class="recipe-hero">
                <div class="meta-row">
                    {status_badge_html(batch['status'])}
                    <span class="batch-num">#{escape_html(batch['brew_number'])}</span>
                    <time class="batch-date" datetime="{escape_html(batch['date'])}">Brewed {escape_html(brew_date_readable)}</time>
                </div>
                <h1 class="beer-title">{escape_html(batch['display_name'])}</h1>
                {recipe_sub_html}
                <div class="tag-row">
                    <span class="style-pill">{escape_html(style_display)}</span>
                    {hop_pills_html}
                </div>
            </header>

            <section class="card-section">
                <h2 class="section-heading">Batch Statistics</h2>
                <div class="stats-grid">
{stats_html}
                </div>
            </section>
{notes_html}
            <section class="card-section">
                <h2 class="section-heading">Grains &amp; Fermentables</h2>
                <ul class="recipe-list">
{grains_list_html}
                </ul>
            </section>

            <section class="card-section">
                <h2 class="section-heading">Hops</h2>
                <ul class="recipe-list">
{hops_list_html}
                </ul>
            </section>

            <section class="card-section">
                <h2 class="section-heading">Yeasts</h2>
                <ul class="recipe-list">
{yeasts_list_html}
                </ul>
            </section>
{miscs_html}
{media_html}
        </article>

        <nav class="pager-grid" aria-label="Adjacent brews">
            {nav_links[0]}
            {nav_links[1]}
        </nav>
{related_html}
    </main>

    <footer>
        <p>Crafted by <a href="../../">Sklopivo Brews</a> (Zagreb, Croatia) &middot; Follow <a href="{INSTAGRAM_URL}" target="_blank" rel="me noopener noreferrer">@sklopivo on Instagram</a></p>
    </footer>
</body>
</html>
"""


def write_sitemap(repo_root: Path, batches: List[Dict[str, Any]], site_origin: str) -> Path:
    """Write XML sitemap for homepage and all static /brews/<slug>/ pages."""
    latest_date = batches[0]["date"] if batches and batches[0]["date"] else datetime.utcnow().strftime("%Y-%m-%d")
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        "  <url>",
        f"    <loc>{xml_escape(site_origin + '/')}</loc>",
        f"    <lastmod>{xml_escape(latest_date)}</lastmod>",
        "    <changefreq>weekly</changefreq>",
        "    <priority>1.0</priority>",
        "  </url>",
    ]
    for b in batches:
        loc = f"{site_origin}/brews/{b['slug']}/"
        lastmod = b["date"] or latest_date
        lines.extend([
            "  <url>",
            f"    <loc>{xml_escape(loc)}</loc>",
            f"    <lastmod>{xml_escape(lastmod)}</lastmod>",
            "    <changefreq>monthly</changefreq>",
            "    <priority>0.8</priority>",
            "  </url>",
        ])
    lines.append("</urlset>")
    sitemap_path = repo_root / "sitemap.xml"
    sitemap_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sitemap_path


def build_homepage_jsonld_block(stats: Dict[str, Any], batches: List[Dict[str, Any]], site_origin: str) -> str:
    """Build the <script type='application/ld+json'> @graph for index.html."""
    total_batches = len(batches)
    total_vol = round(float(stats.get("total_volume") or 0))
    org_id = f"{site_origin}/#organization"
    website_id = f"{site_origin}/#website"

    latest_items = [
        {
            "@type": "ListItem",
            "position": idx,
            "name": f"#{b['brew_number']} {b['display_name']} ({b['style'] if b['style'] != 'Unknown' else 'Craft Beer'})",
            "url": f"{site_origin}/brews/{b['slug']}/",
        }
        for idx, b in enumerate(batches[:12], start=1)
    ]

    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Organization",
                "@id": org_id,
                "name": "Sklopivo",
                "alternateName": "Sklopivo Brews",
                "url": f"{site_origin}/",
                "logo": {
                    "@type": "ImageObject",
                    "url": f"{site_origin}/favicon-512x512.png",
                    "width": 512,
                    "height": 512,
                },
                "sameAs": [INSTAGRAM_URL],
                "address": {
                    "@type": "PostalAddress",
                    "addressLocality": "Zagreb",
                    "addressCountry": "HR",
                },
            },
            {
                "@type": "WebSite",
                "@id": website_id,
                "name": "Sklopivo Brews",
                "url": f"{site_origin}/",
                "description": (
                    f"Sklopivo craft homebrewing log from Zagreb, Croatia — {total_batches} small-batch beer recipes "
                    f"({total_vol} L brewed), live fermentations, and Brewfather analytics."
                ),
                "inLanguage": ["en", "hr"],
                "publisher": {"@id": org_id},
            },
            {
                "@type": "ItemList",
                "@id": f"{site_origin}/#latest-brews",
                "name": "Sklopivo Latest Craft Beer Recipes",
                "numberOfItems": len(latest_items),
                "itemListElement": latest_items,
            },
        ],
    }
    return f'    <script type="application/ld+json">\n{safe_json_ld(graph)}\n    </script>'


def build_homepage_noscript_block(stats: Dict[str, Any], batches: List[Dict[str, Any]]) -> str:
    """Build a semantic <noscript> recipe catalog so zero-JS crawlers discover all /brews/ pages."""
    total_batches = len(batches)
    total_vol = round(float(stats.get("total_volume") or 0))
    unique_styles = len(stats.get("styles") or {})

    items = []
    for b in batches:
        style = b["style"] if b["style"] != "Unknown" else "Craft Beer"
        abv = f"{float(b['abv']):.1f}% ABV" if b["abv"] else ""
        ibu = f"{round(float(b['ibu']))} IBU" if b["ibu"] else ""
        meta = " · ".join(p for p in (style, abv, ibu, b["date"]) if p)
        items.append(
            f'                    <li><a href="brews/{escape_html(b["slug"])}/">'
            f'#{escape_html(b["brew_number"])} {escape_html(b["display_name"])}</a>'
            f' — {escape_html(meta)}</li>'
        )

    return f"""        <noscript>
            <section class="section" aria-label="Complete Sklopivo Beer Recipe Directory">
                <h2 class="section-title">Sklopivo Beer Recipes ({total_batches} Batches &middot; {total_vol} L &middot; {unique_styles} Styles)</h2>
                <p style="color:#a7adb8;margin:0.5rem 0 1rem;">JavaScript is disabled. Browse all small-batch craft beer recipes brewed by Sklopivo in Zagreb, Croatia:</p>
                <ul style="list-style:none;display:grid;gap:0.45rem;padding:0;">
{chr(10).join(items)}
                </ul>
            </section>
        </noscript>"""


def replace_marker_block(text: str, start_marker: str, end_marker: str, replacement: str) -> str:
    """Replace content between explicit HTML comment markers idempotently."""
    pattern = re.compile(
        re.escape(start_marker) + r".*?" + re.escape(end_marker),
        flags=re.DOTALL,
    )
    if not pattern.search(text):
        raise ValueError(f"Markers {start_marker} ... {end_marker} not found in index.html")
    block = f"{start_marker}\n{replacement}\n    {end_marker}" if start_marker == JSONLD_START else f"{start_marker}\n{replacement}\n        {end_marker}"
    return pattern.sub(lambda _: block, text, count=1)


def sync_homepage(repo_root: Path, stats: Dict[str, Any], batches: List[Dict[str, Any]], site_origin: str) -> None:
    """Update JSON-LD and <noscript> catalog blocks in index.html."""
    index_path = repo_root / "index.html"
    content = index_path.read_text(encoding="utf-8")
    updated = replace_marker_block(
        content,
        JSONLD_START,
        JSONLD_END,
        build_homepage_jsonld_block(stats, batches, site_origin),
    )
    updated = replace_marker_block(
        updated,
        NOSCRIPT_START,
        NOSCRIPT_END,
        build_homepage_noscript_block(stats, batches),
    )
    if updated != content:
        index_path.write_text(updated, encoding="utf-8")


def generate_all(repo_root: Path) -> None:
    stats_path = repo_root / "brewing_statistics.json"
    media_path = repo_root / "batch_media.json"

    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    media_raw: Dict[str, Any] = {}
    if media_path.exists():
        media_raw = json.loads(media_path.read_text(encoding="utf-8"))
    media_map = {k: v for k, v in media_raw.items() if not k.startswith("_")}

    site_origin = read_site_origin(repo_root)
    batches = load_batches(stats)

    brews_dir = repo_root / "brews"
    brews_dir.mkdir(exist_ok=True)
    active_slugs = {b["slug"] for b in batches}

    # Remove stale batch folders if any batch was removed/renamed
    for child in brews_dir.iterdir():
        if child.is_dir() and child.name not in active_slugs:
            shutil.rmtree(child)

    # Index by style for related brews
    by_style: Dict[str, List[Dict[str, Any]]] = {}
    for b in batches:
        by_style.setdefault(b["style"], []).append(b)

    # Batches are newest-first, so index+1 is previous chronologically, index-1 is next
    for idx, batch in enumerate(batches):
        prev_batch = batches[idx + 1] if idx + 1 < len(batches) else None
        next_batch = batches[idx - 1] if idx > 0 else None
        related = [
            rb for rb in by_style.get(batch["style"], [])
            if rb["batch_id"] != batch["batch_id"]
        ][:3]
        page_html = render_recipe_page(
            batch=batch,
            media=media_map.get(batch["batch_id"]),
            prev_batch=prev_batch,
            next_batch=next_batch,
            related_batches=related,
            site_origin=site_origin,
        )
        slug_dir = brews_dir / batch["slug"]
        slug_dir.mkdir(parents=True, exist_ok=True)
        out_file = slug_dir / "index.html"
        if not out_file.exists() or out_file.read_text(encoding="utf-8") != page_html:
            out_file.write_text(page_html, encoding="utf-8")

    sitemap_path = write_sitemap(repo_root, batches, site_origin)
    sync_homepage(repo_root, stats, batches, site_origin)

    print(f"✅ SEO generation complete for {site_origin}")
    print(f"   - Static recipe pages: {len(batches)} in brews/<slug>/index.html")
    print(f"   - Sitemap: {sitemap_path.name} ({len(batches) + 1} URLs)")
    print("   - Synced JSON-LD & <noscript> catalog in index.html")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate static SEO recipe pages, sitemap, and homepage JSON-LD.")
    parser.add_argument(
        "--root",
        default=".",
        help="Repository root directory (default: current working directory)",
    )
    args = parser.parse_args()
    generate_all(Path(args.root).resolve())


if __name__ == "__main__":
    main()
