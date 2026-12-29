"""Builds Round Zero's on-phone food database (foods.db) from public sources.

Sources (see README.md for where to download each):
  --off     Open Food Facts full export, products.csv.gz (ODbL: attribution and share-alike apply to the database)
  --branded USDA FoodData Central, Branded Foods CSV zip (public domain)
  --sr      USDA FoodData Central, SR Legacy CSV zip (public domain)
  --fndds   USDA FoodData Central, Survey (FNDDS) CSV zip (public domain)
  --foundation USDA FoodData Central, Foundation Foods CSV zip (public domain)

What goes in:
  1. USDA branded foods (latest record per barcode): the manufacturer's label data.
  2. Open Food Facts products sold in the United States with calories, protein, carbs and fat per 100 g. Where
     both sources have a barcode, the USDA record wins, unless its numbers don't add up and Open Food Facts'
     do. Open Food Facts is added by volunteers and isn't formally verified; USDA's branded records come
     from the label (Dec 2026: the build used to keep Open Food Facts first, and Stephen saw too many bad
     entries).
  3. USDA generic foods with their household portions: Foundation Foods first (USDA: "based on analytically
     derived values"), then SR Legacy (final release April 2018) and FNDDS.
Rows with impossible values (over 900 kcal or over 100 g of a macro per 100 g, or negatives) are left out,
and so are products whose code is longer than 18 digits (GS1 DataBar strings and similar, about 3% of US
products in the Dec 2026 export; they aren't scannable UPC or EAN codes and many have no name).
Duplicates by name are collapsed on the phone, not here, so every barcode stays findable.

Rows that are kept but doubtful carry flags and rank lower (boost minus 3), so a scan still finds the product
and you can fix it on the phone:
  1  its calories and its protein, carbs and fat don't agree: more than 25 kcal and 25% from what they give at
     4, 4 and 9 kcal per gram, where fiber and sugar alcohols may count as little as 0 and alcohol up to 7 kcal
     per gram (21 CFR 101.9(c)(1)(i) lets a US label count soluble fiber at 2 kcal per gram and subtract other
     non-digestible carbohydrate and sugar alcohols, erythritol at 0; FAO gives alcohol 7 kcal per gram)
  2  three or more records of the same product (brand and name), and this one's calories are more than 15%
     from their median
  4  passed check 1 (databases from Dec 29, 2026): the app trusts this instead of its own 4, 4 and 9 check,
     which can't see sugar alcohols or alcohol

Output schema (schema 1), stored compactly to keep the phone's copy small:
  meta(key, value)             build date, source files, row counts, attribution
  food(id, src, ref, name, brand, kcal, protein, carbs, fat, fiber, servings, boost)
      src       0 Open Food Facts, 1 USDA branded, 2 USDA generic
      ref       for 0 and 1 the barcode as a number (leading zeros dropped, so UPC-A and EAN-13 forms
                match); for 2 the FoodData Central id. The app's key is '<off|usda|usda-generic>:<ref>'.
                The app binds refs as text: SQLite turns them into exact integers, where JavaScript
                numbers would lose digits past 15.
      kcal      per 100 g, whole number
      protein, carbs, fat, fiber   tenths of a gram per 100 g
      servings  JSON list of {"label", "grams"}, label servings first
      boost     tenths; search ranking help: generic foods and often-scanned products rank higher, flagged ones lower
      flags     see above (added Dec 2026 within schema 1: apps that don't read it are unaffected)
  fts                          FTS5 index on name and brand (Porter stemming, accents ignored)

usage: python3 -I build.py --off products.csv.gz --branded branded.zip --sr sr.zip --fndds fndds.zip --foundation foundation.zip --out foods.db
"""
import argparse
import csv
import datetime
import gzip
import io
import json
import math
import os
import re
import sqlite3
import sys
import zipfile

SCHEMA = '1'
csv.field_size_limit(10**9)

# USDA nutrient ids: energy (kcal), protein, carbohydrate (by difference), total fat, fiber, sugar alcohols,
# alcohol (ethyl). Foundation Foods often report energy only by Atwater factors (2048 specific, 2047 general),
# fat as NLEA total fat (1085) and carbohydrate by summation (1050): used when the usual id is missing.
NID = {'1008': 'kcal', '1003': 'protein', '1005': 'carbs', '1004': 'fat', '1079': 'fiber', '1086': 'polyols', '1018': 'alcohol',
       '2048': 'kcal_specific', '2047': 'kcal_general', '1085': 'fat_nlea', '1050': 'carbs_sum'}
FALLBACK = {'kcal': ('kcal_specific', 'kcal_general'), 'fat': ('fat_nlea',), 'carbs': ('carbs_sum',)}
SERVING_RE = re.compile(r'(\d+(?:[.,]\d+)?)\s*(g|gr|grams?|ml)\b', re.I)


def num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def tenths(x):
    return None if x is None else int(round(x * 10))


def plausible(kcal, p, c, f):
    if None in (kcal, p, c, f):
        return False
    if kcal < 0 or kcal > 900:
        return False
    return all(0 <= v <= 100 for v in (p, c, f))


FLAG_MISMATCH = 1
FLAG_OUTLIER = 2
FLAG_CHECKED = 4
FLAG_PENALTY = 3.0


def resolve(n):
    """Fills kcal, fat and carbs from the Foundation Foods ids when the usual ones are missing."""
    for key, alts in FALLBACK.items():
        if n.get(key) is None:
            n[key] = next((n[a] for a in alts if n.get(a) is not None), None)
    return n


def macro_range(n):
    """The calories protein, carbs and fat can give, low to high: 4, 4 and 9 kcal per gram, with fiber and sugar
    alcohols (part of a US label's total carbohydrate) counted anywhere from 0 to 4, and alcohol up to 7."""
    base = 4 * n['protein'] + 4 * n['carbs'] + 9 * n['fat']
    nondigestible = min(n['carbs'], (n.get('fiber') or 0) + (n.get('polyols') or 0))
    return base - 4 * nondigestible, base + 7 * (n.get('alcohol') or 0)


def consistent(n):
    """Do the calories add up? Within 25 kcal or 25% of the range above (labels round, and use other factors).
    The app's checkCalories (src/engine/foods.ts) does the same with fiber; it trusts this build's flags."""
    lo, hi = macro_range(n)
    near = min(max(lo, n['kcal']), hi)
    gap = abs(n['kcal'] - near)
    return not (gap > 25 and gap > 0.25 * max(n['kcal'], near))


def norm_key(brand, name):
    """Same product, as the app groups it (sameFoodKey in src/engine/foods.ts)."""
    def norm(x):
        return re.sub(r'[^a-z0-9]+', ' ', x.lower().replace('&', ' and ')).strip()
    return f'{norm(brand)}|{norm(name)}'


def clean_text(s, limit):
    return re.sub(r'\s+', ' ', (s or '')).strip()[:limit]


def norm_code(code):
    """Code digits without leading zeros, up to 18 (fits SQLite's 64-bit integers). Store codes and the
    odd long codes some products carry stay in for search by name; only GTIN-length codes get scanned."""
    code = re.sub(r'\D', '', code or '').lstrip('0')
    return code if 1 <= len(code) <= 18 else None


def fmt_amount(a):
    x = num(a)
    if x is None or x <= 0:
        return ''
    return str(int(x)) if x == int(x) else f'{x:g}'


def serving_from_text(label, qty):
    """A label serving: grams from the export's number, else from '(30 g)' in the text."""
    label = clean_text(label, 40)
    grams = num(qty)
    if not grams or grams <= 0:
        m = SERVING_RE.search(label)
        grams = float(m.group(1).replace(',', '.')) if m else None
    if not label or not grams or grams <= 0 or grams > 2000:
        return []
    return [{'label': label, 'grams': round(grams, 1)}]


class Writer:
    def __init__(self, path):
        if os.path.exists(path):
            os.remove(path)
        self.db = sqlite3.connect(path)
        self.db.executescript(
            '''
            PRAGMA page_size = 4096;
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE food (
              id INTEGER PRIMARY KEY,
              src INTEGER NOT NULL,
              ref INTEGER NOT NULL,
              name TEXT NOT NULL,
              brand TEXT NOT NULL,
              kcal INTEGER NOT NULL,
              protein INTEGER NOT NULL,
              carbs INTEGER NOT NULL,
              fat INTEGER NOT NULL,
              fiber INTEGER,
              servings TEXT NOT NULL,
              boost INTEGER NOT NULL,
              flags INTEGER NOT NULL DEFAULT 0
            );
            '''
        )
        self.batch = []
        self.counts = {}

    SRC = {'off': 0, 'usda': 1, 'usda-generic': 2}

    def add(self, src, ref, name, brand, n, servings, boost):
        flags = FLAG_CHECKED if consistent(n) else FLAG_MISMATCH
        if flags == FLAG_MISMATCH:
            boost -= FLAG_PENALTY
            self.counts['flagged_mismatch'] = self.counts.get('flagged_mismatch', 0) + 1
        self.batch.append((self.SRC[src], int(ref), name, brand, int(round(n['kcal'])), tenths(n['protein']), tenths(n['carbs']), tenths(n['fat']), tenths(n.get('fiber')), json.dumps(servings, separators=(',', ':')), int(round(boost * 10)), flags))
        self.counts[src] = self.counts.get(src, 0) + 1
        if len(self.batch) >= 20000:
            self.flush()

    def flush(self):
        self.db.executemany('INSERT INTO food (src, ref, name, brand, kcal, protein, carbs, fat, fiber, servings, boost, flags) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', self.batch)
        self.db.commit()
        self.batch = []


def add_off(w, path, usda):
    """Open Food Facts products sold in the US, except where USDA's label record for the barcode is the better one.
    Returns the set of barcodes Open Food Facts kept."""
    codes = set()
    skipped = 0
    replaced = 0
    with gzip.open(path, 'rt', encoding='utf-8', errors='replace', newline='') as fh:
        for r in csv.DictReader(fh, delimiter='\t', quoting=csv.QUOTE_NONE):
            if 'en:united-states' not in (r.get('countries_tags') or ''):
                continue
            name = clean_text(r.get('product_name') or r.get('abbreviated_product_name') or r.get('generic_name'), 120)
            code = norm_code(r.get('code'))
            if not name or not code or code in codes:
                continue
            kcal = num(r.get('energy-kcal_100g'))
            if kcal is None:
                kj = num(r.get('energy_100g'))
                kcal = kj / 4.184 if kj is not None else None
            n = {'kcal': kcal, 'protein': num(r.get('proteins_100g')), 'carbs': num(r.get('carbohydrates_100g')), 'fat': num(r.get('fat_100g')), 'fiber': num(r.get('fiber_100g')),
                 # Erythritol is one of the sugar alcohols; some records list it alone. Alcohol is in % by volume,
                 # which overstates grams, so it only widens the check.
                 'polyols': max(num(r.get('polyols_100g')) or 0, num(r.get('erythritol_100g')) or 0) or None, 'alcohol': num(r.get('alcohol_100g'))}
            if not plausible(n['kcal'], n['protein'], n['carbs'], n['fat']):
                skipped += 1
                continue
            label = usda.get(code)
            if label is not None and (consistent(label['n']) or not consistent(n)):
                replaced += 1
                continue
            brand = clean_text((r.get('brands') or '').split(',')[0], 60)
            scans = num(r.get('unique_scans_n')) or 0
            codes.add(code)
            w.add('off', code, name, brand, n, serving_from_text(r.get('serving_size'), r.get('serving_quantity')), min(math.log1p(scans), 6) / 2)
    w.flush()
    w.counts['off_skipped'] = skipped
    w.counts['off_replaced_by_usda'] = replaced
    return codes


def has_file(z, name):
    return any(n.endswith('/' + name) for n in z.namelist())


def zip_rows(z, name):
    prefix = next(n for n in z.namelist() if n.endswith('/'))
    with z.open(prefix + name) as fh:
        yield from csv.DictReader(io.TextIOWrapper(fh, 'utf-8', newline=''))


def load_usda_branded(path):
    """USDA branded foods, latest record per barcode: barcode -> {name, brand, n, servings}. Records with
    impossible values or no name are counted and left out."""
    z = zipfile.ZipFile(path)
    latest = {}
    for r in zip_rows(z, 'branded_food.csv'):
        code = norm_code(r['gtin_upc'])
        if not code:
            continue
        if code not in latest or r['modified_date'] > latest[code]['modified_date']:
            latest[code] = r
    keep = {r['fdc_id']: (code, r) for code, r in latest.items()}
    names = {r['fdc_id']: r['description'] for r in zip_rows(z, 'food.csv') if r['fdc_id'] in keep}
    nut = {}
    for r in zip_rows(z, 'food_nutrient.csv'):
        if r['fdc_id'] in keep and r['nutrient_id'] in NID:
            nut.setdefault(r['fdc_id'], {})[NID[r['nutrient_id']]] = num(r['amount'])
    skipped = 0
    out = {}
    for fid, (code, r) in keep.items():
        n = resolve(nut.get(fid, {}))
        if not plausible(n.get('kcal'), n.get('protein'), n.get('carbs'), n.get('fat')) or not names.get(fid):
            skipped += 1
            continue
        unit = (r['serving_size_unit'] or '').lower()
        grams = num(r['serving_size']) if unit in ('g', 'grm', 'ml', 'mlt') else None
        label = clean_text(r['household_serving_fulltext'], 40)
        if label.lower() in ('', 'amount per serving', 'serving', 'none'):
            label = f'{fmt_amount(grams)} {"ml" if unit in ("ml", "mlt") else "g"}' if grams else ''
        servings = [{'label': label, 'grams': round(grams, 1)}] if label and grams and 0 < grams <= 2000 else []
        brand = clean_text(r['brand_name'] or r['brand_owner'], 60)
        out[code] = {'name': clean_text(names[fid], 120), 'brand': brand, 'n': n, 'servings': servings}
    return out, skipped


def add_usda_branded(w, usda, skipped, off_kept):
    """USDA branded records, except barcodes where Open Food Facts' record was kept instead."""
    for code, f in usda.items():
        if code not in off_kept:
            w.add('usda', code, f['name'], f['brand'], f['n'], f['servings'], 0)
    w.flush()
    w.counts['usda_skipped'] = skipped


def flag_outliers(db):
    """Flags (and ranks lower) a record whose calories are more than 15% from the median of three or more
    records of the same product. With only two, there is no telling which one is wrong."""
    groups = {}
    for fid, name, brand, kcal in db.execute('SELECT id, name, brand, kcal FROM food WHERE src < 2'):
        groups.setdefault(norm_key(brand, name), []).append((fid, kcal))
    ids = []
    for rows in groups.values():
        if len(rows) < 3:
            continue
        ks = sorted(k for _, k in rows)
        mid = len(ks) // 2
        median = ks[mid] if len(ks) % 2 else (ks[mid - 1] + ks[mid]) / 2
        if median > 0:
            ids.extend(fid for fid, k in rows if abs(k - median) > 0.15 * median)
    penalty = int(round(FLAG_PENALTY * 10))
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        marks = ','.join('?' * len(chunk))
        # Ranked lower once, even if already flagged for calories.
        db.execute(f'UPDATE food SET boost = boost - {penalty} WHERE flags & {FLAG_MISMATCH} = 0 AND id IN ({marks})', chunk)
        db.execute(f'UPDATE food SET flags = flags | {FLAG_OUTLIER} WHERE id IN ({marks})', chunk)
    db.commit()
    return len(ids)


def add_usda_generic(w, path, label, boost=1.5, only=None):
    """USDA foods without barcodes. only: the file listing the ids to take (the Foundation Foods zip also holds
    the individual samples and sub-samples behind each food)."""
    z = zipfile.ZipFile(path)
    keep = {r['fdc_id'] for r in zip_rows(z, only)} if only else None
    names = {r['fdc_id']: r['description'] for r in zip_rows(z, 'food.csv') if keep is None or r['fdc_id'] in keep}
    units = {r['id']: r['name'] for r in zip_rows(z, 'measure_unit.csv')}
    # The Oct 2024 FNDDS file lists nutrients by their old numbers (208 for energy) where the others use ids
    # (1008): nutrient.csv gives both. Until Dec 29, 2026 the build matched ids only and FNDDS added no foods.
    by_number = {r['nutrient_nbr']: r['id'] for r in zip_rows(z, 'nutrient.csv') if r.get('nutrient_nbr')} if has_file(z, 'nutrient.csv') else {}
    nut = {}
    for r in zip_rows(z, 'food_nutrient.csv'):
        nid = r['nutrient_id'] if r['nutrient_id'] in NID else by_number.get(r['nutrient_id'])
        if nid in NID:
            nut.setdefault(r['fdc_id'], {})[NID[nid]] = num(r['amount'])
    portions = {}
    for r in zip_rows(z, 'food_portion.csv'):
        grams = num(r['gram_weight'])
        if not grams or grams <= 0 or grams > 2000:
            continue
        desc = (r.get('portion_description') or '').strip()
        if desc and desc.lower() != 'quantity not specified':
            text = desc
        else:
            unit = units.get(r['measure_unit_id'], '')
            unit = '' if unit == 'undetermined' or r['measure_unit_id'] == '9999' else unit
            modifier = (r.get('modifier') or '').strip()
            parts = [fmt_amount(r.get('amount')) or '1', unit, '' if modifier.isdigit() else modifier]
            text = ' '.join(x for x in parts if x)
        text = clean_text(text, 40)
        if text:
            portions.setdefault(r['fdc_id'], []).append((int(num(r.get('seq_num')) or 0), {'label': text, 'grams': round(grams, 1)}))
    skipped = 0
    for fid, name in names.items():
        if fid not in nut:
            continue
        n = resolve(nut[fid])
        if not plausible(n.get('kcal'), n.get('protein'), n.get('carbs'), n.get('fat')):
            skipped += 1
            continue
        ps = [p for _, p in sorted(portions.get(fid, []), key=lambda x: x[0])][:4]
        w.add('usda-generic', fid, clean_text(name, 120), '', n, ps, boost)
        w.counts[label] = w.counts.get(label, 0) + 1
    w.flush()
    w.counts[f'{label}_skipped'] = skipped


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--off', required=True)
    ap.add_argument('--branded', required=True)
    ap.add_argument('--sr', required=True)
    ap.add_argument('--fndds', required=True)
    ap.add_argument('--foundation', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    w = Writer(a.out)
    usda, usda_skipped = load_usda_branded(a.branded)
    kept = add_off(w, a.off, usda)
    print('Open Food Facts US', w.counts.get('off', 0), 'skipped', w.counts.get('off_skipped', 0), 'replaced by USDA', w.counts.get('off_replaced_by_usda', 0), flush=True)
    add_usda_branded(w, usda, usda_skipped, kept)
    print('USDA branded', w.counts.get('usda', 0), flush=True)
    # Lab-analyzed Foundation Foods rank above the same food from SR Legacy or FNDDS.
    add_usda_generic(w, a.foundation, 'foundation', boost=2.0, only='foundation_food.csv')
    add_usda_generic(w, a.sr, 'sr')
    add_usda_generic(w, a.fndds, 'fndds')
    print('USDA generic', w.counts.get('usda-generic', 0), flush=True)
    w.counts['flagged_outlier'] = flag_outliers(w.db)
    print('flagged: numbers don\'t add up', w.counts.get('flagged_mismatch', 0), '; far from other records of the product', w.counts['flagged_outlier'], flush=True)
    meta = {
        'schema': SCHEMA,
        'built': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d'),
        'sources': json.dumps({k: os.path.basename(v) for k, v in (('off', a.off), ('branded', a.branded), ('sr', a.sr), ('fndds', a.fndds), ('foundation', a.foundation))}),
        'counts': json.dumps(w.counts),
        'attribution': 'Open Food Facts (openfoodfacts.org), Open Database License; USDA FoodData Central (fdc.nal.usda.gov), public domain',
    }
    w.db.executemany('INSERT INTO meta (key, value) VALUES (?, ?)', meta.items())
    w.db.executescript(
        '''
        CREATE INDEX food_barcode ON food (ref) WHERE src < 2;
        CREATE VIRTUAL TABLE fts USING fts5 (name, brand, content='food', content_rowid='id', tokenize='porter unicode61 remove_diacritics 2');
        INSERT INTO fts (rowid, name, brand) SELECT id, name, brand FROM food;
        INSERT INTO fts (fts) VALUES ('optimize');
        '''
    )
    w.db.commit()
    w.db.execute('VACUUM')
    total = w.db.execute('SELECT count(*) FROM food').fetchone()[0]
    w.db.close()
    print('total', total, 'bytes', os.path.getsize(a.out))


if __name__ == '__main__':
    sys.exit(main())
