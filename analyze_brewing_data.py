#!/usr/bin/env python3
"""
Comprehensive Brewfather Batch Analysis Script
Analyzes Sklopivo brewing batches and generates brewing_statistics.json
"""

import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional


def load_batch_data(filename: str) -> List[Dict[str, Any]]:
    """Load raw batch list from Brewfather detailed batches JSON file."""
    with open(filename, 'r', encoding='utf-8') as f:
        return json.load(f)


def load_batches_from_stats(filename: str) -> List[Dict[str, Any]]:
    """Load batches from an existing brewing_statistics.json file."""
    with open(filename, 'r', encoding='utf-8') as f:
        data = json.load(f)
    detailed = data.get('detailed_batches', {})
    return list(detailed.values())


def resolve_display_name(batch: Dict[str, Any], recipe: Dict[str, Any]) -> str:
    """Resolve generic 'Batch' names to the recipe name when available."""
    raw_name = (batch.get('name') or '').strip()
    recipe_name = (recipe.get('name') or '').strip()
    if not raw_name or raw_name.lower() == 'batch':
        return recipe_name or 'Unknown Batch'
    return raw_name


def slugify(value: str) -> str:
    """Convert text (including Croatian diacritics) into a clean URL slug."""
    text = (value or '').replace('đ', 'd').replace('Đ', 'D')
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    slug = re.sub(r'[^a-zA-Z0-9]+', '-', text.lower()).strip('-')
    return slug or 'brew'


def assign_unique_slugs(
    timeline: List[Dict[str, Any]],
    detailed_batches: Dict[str, Dict[str, Any]],
) -> None:
    """Assign deterministic, collision-free URL slugs to timeline and detailed batches."""
    seen: Dict[str, str] = {}
    for entry in timeline:
        batch_id = entry.get('batch_id', '')
        brew_no = entry.get('brew_number', 0)
        name_slug = slugify(entry.get('name') or entry.get('recipe_name') or 'brew')
        base_slug = f"{brew_no}-{name_slug}" if brew_no else name_slug
        slug = base_slug
        if slug in seen and seen[slug] != batch_id:
            suffix = re.sub(r'[^a-z0-9]', '', batch_id.lower())[:6] or 'dup'
            slug = f"{base_slug}-{suffix}"
        seen[slug] = batch_id
        entry['slug'] = slug
        if batch_id in detailed_batches:
            detailed_batches[batch_id]['slug'] = slug


def first_valid_number(*values: Any, allow_zero: bool = False) -> Optional[float]:
    """Return the first numeric value that is not None (and > 0 unless allow_zero)."""
    for val in values:
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            if allow_zero or val > 0:
                return float(val)
    return None


def slim_batch(batch: Dict[str, Any]) -> Dict[str, Any]:
    """Strip unused Brewfather metadata while preserving all UI-needed fields."""
    recipe = batch.get('recipe') or {}
    style = recipe.get('style') or {}
    equipment = recipe.get('equipment') or {}
    boil_time = recipe.get('boilTime') or equipment.get('boilTime')

    fermentables = [
        {
            'name': f.get('name', 'Unknown'),
            'amount': f.get('amount', 0),
            'type': f.get('type', ''),
        }
        for f in (recipe.get('fermentables') or [])
    ]

    hops = [
        {
            'name': h.get('name', 'Unknown'),
            'amount': h.get('amount', 0),
            'use': h.get('use', ''),
            'time': h.get('time'),
            'timeUnit': h.get('timeUnit', 'min'),
        }
        for h in (recipe.get('hops') or [])
    ]

    yeasts = [
        {
            'name': y.get('name', 'Unknown'),
            'laboratory': y.get('laboratory', ''),
            'productId': y.get('productId', ''),
            'attenuation': y.get('attenuation'),
        }
        for y in (recipe.get('yeasts') or [])
    ]

    # Exclude water chemistry salts; keep spices, fruit, finings, nutrients, etc.
    miscs = [
        {
            'name': m.get('name', 'Unknown'),
            'type': m.get('type', 'Other'),
            'amount': m.get('amount'),
            'unit': m.get('unit', ''),
            'use': m.get('use', ''),
            'time': m.get('time'),
            'timeIsDays': bool(m.get('timeIsDays', False)),
        }
        for m in (recipe.get('miscs') or [])
        if m.get('type') != 'Water Agent' and not m.get('waterAdjustment')
    ]

    notes = (recipe.get('notes') or '').strip()

    slim_recipe: Dict[str, Any] = {
        'name': (recipe.get('name') or '').strip(),
        'style': {
            'name': style.get('name') or 'Unknown',
            **({'category': style['category']} if style.get('category') else {}),
        },
        'abv': recipe.get('abv'),
        'ibu': recipe.get('ibu'),
        'og': recipe.get('og'),
        'fg': recipe.get('fg'),
        'color': recipe.get('color') if recipe.get('color') is not None else recipe.get('estimatedColor'),
        'efficiency': recipe.get('efficiency'),
        'batchSize': recipe.get('batchSize'),
        'boilTime': boil_time,
        'equipment': {'boilTime': boil_time} if boil_time is not None else {},
        'fermentables': fermentables,
        'hops': hops,
        'yeasts': yeasts,
        'miscs': miscs,
    }
    if notes:
        slim_recipe['notes'] = notes

    slimmed: Dict[str, Any] = {
        '_id': batch.get('_id', ''),
        'name': batch.get('name', 'Unknown'),
        'displayName': resolve_display_name(batch, recipe),
        'batchNo': batch.get('batchNo', 0),
        'status': batch.get('status', 'Unknown'),
        'brewer': batch.get('brewer', 'Unknown'),
        'brewDate': batch.get('brewDate'),
        'recipe': slim_recipe,
    }

    for measured_key in ('measuredAbv', 'measuredOg', 'measuredFg', 'efficiency'):
        if batch.get(measured_key) is not None:
            slimmed[measured_key] = batch[measured_key]

    return slimmed


def analyze_batches(
    batches: List[Dict[str, Any]],
    brewer_filter: Optional[str] = 'Sklopivo',
    exclude_planning: bool = True,
) -> Dict[str, Any]:
    """Comprehensive analysis of brewing batches."""
    filtered_batches: List[Dict[str, Any]] = []
    for batch in batches:
        brewer = batch.get('brewer', 'Unknown')
        status = batch.get('status', 'Unknown')
        if brewer_filter and brewer != brewer_filter:
            continue
        if exclude_planning and status == 'Planning':
            continue
        filtered_batches.append(batch)

    stats: Dict[str, Any] = {
        'total_batches': len(filtered_batches),
        'styles': Counter(),
        'grains': Counter(),
        'hops': Counter(),
        'yeasts': Counter(),
        'abv_distribution': [],
        'ibu_distribution': [],
        'og_distribution': [],
        'fg_distribution': [],
        'batch_timeline': [],
        'brewers': Counter(),
        'batch_sizes': [],
        'boil_times': [],
        'fermentation_temps': [],
        'grain_totals': defaultdict(float),
        'hop_totals': defaultdict(float),
        'yearly_brews': Counter(),
        'yearly_volume': defaultdict(float),
        'monthly_brews': Counter(),
        'color_srm': [],
        'efficiency': [],
        'filtered_batches': filtered_batches,
    }

    for batch in filtered_batches:
        try:
            recipe = batch.get('recipe') or {}
            style = recipe.get('style') or {}
            style_name = style.get('name') or 'Unknown'

            raw_name = (batch.get('name') or '').strip()
            recipe_name = (recipe.get('name') or '').strip()
            display_name = resolve_display_name(batch, recipe)
            brewer = batch.get('brewer', 'Unknown')
            status = batch.get('status', 'Unknown')
            brew_date = batch.get('brewDate')

            stats['brewers'][brewer] += 1

            abv = first_valid_number(batch.get('measuredAbv'), batch.get('abv'), recipe.get('abv'))
            ibu = first_valid_number(recipe.get('ibu'), allow_zero=True)
            og = first_valid_number(batch.get('measuredOg'), batch.get('og'), recipe.get('og'))
            fg = first_valid_number(batch.get('measuredFg'), batch.get('fg'), recipe.get('fg'))
            color = first_valid_number(recipe.get('color'), recipe.get('estimatedColor'))
            efficiency = first_valid_number(batch.get('efficiency'), recipe.get('efficiency'))
            batch_size = first_valid_number(recipe.get('batchSize'))

            if abv is not None:
                stats['abv_distribution'].append(abv)
            if ibu is not None:
                stats['ibu_distribution'].append(ibu)
            if og is not None:
                stats['og_distribution'].append(og)
            if fg is not None:
                stats['fg_distribution'].append(fg)
            if color is not None:
                stats['color_srm'].append(color)
            if efficiency is not None:
                stats['efficiency'].append(efficiency)
            if batch_size is not None:
                stats['batch_sizes'].append(batch_size)

            # Style
            if style_name and style_name != 'Unknown':
                stats['styles'][style_name] += 1

            # Boil time
            equipment = recipe.get('equipment') or {}
            boil_time = recipe.get('boilTime') or equipment.get('boilTime')
            if boil_time:
                stats['boil_times'].append(boil_time)

            # Grains/Fermentables
            for ferm in (recipe.get('fermentables') or []):
                name = ferm.get('name', 'Unknown')
                amount = ferm.get('amount') or 0
                stats['grains'][name] += 1
                stats['grain_totals'][name] += amount

            # Hops (track unique hop varieties per batch for card previews)
            hop_names_seen: List[str] = []
            for hop in (recipe.get('hops') or []):
                name = hop.get('name', 'Unknown')
                amount = hop.get('amount') or 0
                stats['hops'][name] += 1
                stats['hop_totals'][name] += amount
                if name not in hop_names_seen:
                    hop_names_seen.append(name)

            # Yeasts
            for yeast in (recipe.get('yeasts') or []):
                name = yeast.get('name', 'Unknown')
                lab = yeast.get('laboratory', '')
                product_id = yeast.get('productId', '')
                yeast_full = f"{lab} {product_id} - {name}".strip() if lab else name
                stats['yeasts'][yeast_full] += 1

            # Fermentation temperature
            fermentation = recipe.get('fermentation') or {}
            steps = fermentation.get('steps') or []
            if steps:
                primary_temp = steps[0].get('stepTemp')
                if primary_temp:
                    stats['fermentation_temps'].append(primary_temp)

            # Timeline analysis
            if brew_date:
                dt = datetime.fromtimestamp(brew_date / 1000)
                year_str = str(dt.year)
                stats['yearly_brews'][year_str] += 1
                if batch_size is not None:
                    stats['yearly_volume'][year_str] += batch_size
                stats['monthly_brews'][dt.strftime('%Y-%m')] += 1

                stats['batch_timeline'].append({
                    'date': dt.strftime('%Y-%m-%d'),
                    'name': display_name,
                    'raw_name': raw_name,
                    'recipe_name': recipe_name,
                    'style': style_name,
                    'batch_id': batch.get('_id', ''),
                    'brew_number': batch.get('batchNo', 0),
                    'brewer': brewer,
                    'status': status,
                    'abv': round(abv, 2) if abv is not None else 0,
                    'og': round(og, 4) if og is not None else 0,
                    'fg': round(fg, 4) if fg is not None else 0,
                    'ibu': round(ibu, 1) if ibu is not None else 0,
                    'color': round(color, 1) if color is not None else 0,
                    'batch_size': round(batch_size, 1) if batch_size is not None else 0,
                    'top_hops': hop_names_seen[:4],
                    'has_notes': bool((recipe.get('notes') or '').strip()),
                })

        except Exception as e:
            print(f"Error processing batch {batch.get('name', 'Unknown')}: {e}")
            continue

    # Sort timeline chronologically by date, then brew number
    stats['batch_timeline'].sort(key=lambda x: (x['date'], x.get('brew_number', 0)))

    # Calculate averages
    if stats['abv_distribution']:
        stats['avg_abv'] = round(sum(stats['abv_distribution']) / len(stats['abv_distribution']), 2)
        stats['min_abv'] = round(min(stats['abv_distribution']), 2)
        stats['max_abv'] = round(max(stats['abv_distribution']), 2)

    if stats['ibu_distribution']:
        stats['avg_ibu'] = round(sum(stats['ibu_distribution']) / len(stats['ibu_distribution']), 1)
        stats['min_ibu'] = round(min(stats['ibu_distribution']), 1)
        stats['max_ibu'] = round(max(stats['ibu_distribution']), 1)

    if stats['batch_sizes']:
        stats['avg_batch_size'] = round(sum(stats['batch_sizes']) / len(stats['batch_sizes']), 1)
        stats['total_volume'] = round(sum(stats['batch_sizes']), 1)
    else:
        stats['total_volume'] = 0

    if stats['efficiency']:
        stats['avg_efficiency'] = round(sum(stats['efficiency']) / len(stats['efficiency']), 1)

    if stats['color_srm']:
        stats['avg_color'] = round(sum(stats['color_srm']) / len(stats['color_srm']), 1)

    # Calculate years brewing (from first to last brew)
    if len(stats['batch_timeline']) >= 2:
        first_brew = datetime.strptime(stats['batch_timeline'][0]['date'], '%Y-%m-%d')
        last_brew = datetime.strptime(stats['batch_timeline'][-1]['date'], '%Y-%m-%d')
        stats['years_brewing'] = round((last_brew - first_brew).days / 365.25, 2)
    else:
        stats['years_brewing'] = 0

    return stats


def main():
    """Main execution."""
    parser = argparse.ArgumentParser(description='Analyze Brewfather batch data for Sklopivo Brews.')
    parser.add_argument(
        '--input',
        default='detailed_batches_all.json',
        help='Raw Brewfather batches JSON file (default: detailed_batches_all.json)',
    )
    parser.add_argument(
        '--from-stats',
        dest='from_stats',
        default=None,
        help='Re-analyze batches directly from an existing brewing_statistics.json file',
    )
    parser.add_argument(
        '--output',
        default='brewing_statistics.json',
        help='Output statistics JSON file (default: brewing_statistics.json)',
    )
    args = parser.parse_args()

    if args.from_stats:
        print(f"Loading batch data from existing stats: {args.from_stats}...")
        batches = load_batches_from_stats(args.from_stats)
    else:
        print(f"Loading batch data from {args.input}...")
        batches = load_batch_data(args.input)

    print(f"Analyzing {len(batches)} raw batches (filtering to Sklopivo non-planning)...")
    stats = analyze_batches(batches)

    detailed_batches_dict = {
        batch['_id']: slim_batch(batch)
        for batch in stats['filtered_batches']
        if batch.get('_id')
    }
    assign_unique_slugs(stats['batch_timeline'], detailed_batches_dict)

    stats_json = {
        'total_batches': stats['total_batches'],
        'styles': dict(stats['styles'].most_common()),
        'grains': dict(stats['grains'].most_common()),
        'hops': dict(stats['hops'].most_common()),
        'yeasts': dict(stats['yeasts'].most_common()),
        'brewers': dict(stats['brewers']),
        'yearly_brews': dict(sorted(stats['yearly_brews'].items())),
        'yearly_volume': {k: round(v, 1) for k, v in sorted(stats['yearly_volume'].items())},
        'monthly_brews': dict(sorted(stats['monthly_brews'].items())),
        'batch_timeline': stats['batch_timeline'],
        'grain_totals': {k: round(v, 3) for k, v in stats['grain_totals'].items()},
        'hop_totals': {k: round(v, 1) for k, v in stats['hop_totals'].items()},
        'avg_abv': stats.get('avg_abv', 0),
        'min_abv': stats.get('min_abv', 0),
        'max_abv': stats.get('max_abv', 0),
        'avg_ibu': stats.get('avg_ibu', 0),
        'min_ibu': stats.get('min_ibu', 0),
        'max_ibu': stats.get('max_ibu', 0),
        'avg_batch_size': stats.get('avg_batch_size', 0),
        'avg_efficiency': stats.get('avg_efficiency', 0),
        'avg_color': stats.get('avg_color', 0),
        'total_volume': stats.get('total_volume', 0),
        'years_brewing': stats.get('years_brewing', 0),
        'detailed_batches': detailed_batches_dict,
    }

    with open(args.output, 'w', encoding='utf-8') as f:
        json.dump(stats_json, f, indent=2, ensure_ascii=False)

    print("✅ Analysis complete!")
    print(f"   - JSON data: {args.output}")
    print("\n📊 Summary:")
    print(f"   Total Sklopivo batches: {stats['total_batches']}")
    print(f"   Timeline entries: {len(stats['batch_timeline'])}")
    print(f"   Unique styles: {len(stats['styles'])}")
    print(f"   Different grains used: {len(stats['grains'])}")
    print(f"   Different hops used: {len(stats['hops'])}")
    print(f"   Average ABV: {stats.get('avg_abv', 0):.2f}%")
    print(f"   Average IBU: {stats.get('avg_ibu', 0):.1f}")
    print(f"   Average Color: {stats.get('avg_color', 0):.1f} SRM")
    print(f"   Average Efficiency: {stats.get('avg_efficiency', 0):.1f}%")


if __name__ == "__main__":
    main()
