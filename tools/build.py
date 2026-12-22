"""Builds Round Zero's on-phone food database (foods.db) from public sources.

Sources (see README.md for where to download each):
  --off     Open Food Facts full export, products.csv.gz (ODbL: attribution and share-alike apply to the database)
  --branded USDA FoodData Central, Branded Foods CSV zip (public domain)
  --sr      USDA FoodData Central, SR Legacy CSV zip (public domain)
  --fndds   USDA FoodData Central, Survey (FNDDS) CSV zip (public domain)

What goes in:
  1. Open Food Facts products sold in the United States with calories, protein, carbs and fat per 100 g.
  2. USDA branded foods whose barcode Open Food Facts doesn't have (latest record per barcode).
  3. USDA generic foods (SR Legacy and FNDDS) with their household portions.
Rows with impossible values (over 900 kcal or over 100 g of a macro per 100 g, or negatives) are left out,
and so are products whose code is longer than 18 digits (GS1 DataBar strings and similar, about 3% of US
products in the Dec 2026 export; they aren't scannable UPC or EAN codes and many have no name).
Duplicates by name are collapsed on the phone, not here, so every barcode stays findable.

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
      boost     tenths; search ranking help: generic foods and often-scanned products rank higher
  fts                          FTS5 index on name and brand (Porter stemming, accents ignored)

usage: python3 -I build.py --off products.csv.gz --branded branded.zip --sr sr.zip --fndds fndds.zip --out foods.db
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

# USDA nutrient ids: energy (kcal), protein, carbohydrate (by difference), total fat, fiber.
NID = {'1008': 'kcal', '1003': 'protein', '1005': 'carbs', '1004': 'fat', '1079': 'fiber'}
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
              boost INTEGER NOT NULL
            );
            '''
        )
        self.batch = []
        self.counts = {}

    SRC = {'off': 0, 'usda': 1, 'usda-generic': 2}

    def add(self, src, ref, name, brand, n, servings, boost):
        self.batch.append((self.SRC[src], int(ref), name, brand, int(round(n['kcal'])), tenths(n['protein']), tenths(n['carbs']), tenths(n['fat']), tenths(n.get('fiber')), json.dumps(servings, separators=(',', ':')), int(round(boost * 10))))
        self.counts[src] = self.counts.get(src, 0) + 1
        if len(self.batch) >= 20000:
            self.flush()

    def flush(self):
        self.db.executemany('INSERT INTO food (src, ref, name, brand, kcal, protein, carbs, fat, fiber, servings, boost) VALUES (?,?,?,?,?,?,?,?,?,?,?)', self.batch)
        self.db.commit()
        self.batch = []


def add_off(w, path):
    """Open Food Facts products sold in the US. Returns the set of barcodes taken."""
    codes = set()
    skipped = 0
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
            n = {'kcal': kcal, 'protein': num(r.get('proteins_100g')), 'carbs': num(r.get('carbohydrates_100g')), 'fat': num(r.get('fat_100g')), 'fiber': num(r.get('fiber_100g'))}
            if not plausible(n['kcal'], n['protein'], n['carbs'], n['fat']):
                skipped += 1
                continue
            brand = clean_text((r.get('brands') or '').split(',')[0], 60)
            scans = num(r.get('unique_scans_n')) or 0
            codes.add(code)
            w.add('off', code, name, brand, n, serving_from_text(r.get('serving_size'), r.get('serving_quantity')), min(math.log1p(scans), 6) / 2)
    w.flush()
    w.counts['off_skipped'] = skipped
    return codes


def zip_rows(z, name):
    prefix = next(n for n in z.namelist() if n.endswith('/'))
    with z.open(prefix + name) as fh:
        yield from csv.DictReader(io.TextIOWrapper(fh, 'utf-8', newline=''))


def add_usda_branded(w, path, taken):
    z = zipfile.ZipFile(path)
    latest = {}
    for r in zip_rows(z, 'branded_food.csv'):
        code = norm_code(r['gtin_upc'])
        if not code or code in taken:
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
    for fid, (code, r) in keep.items():
        n = nut.get(fid, {})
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
        w.add('usda', code, clean_text(names[fid], 120), brand, n, servings, 0)
    w.flush()
    w.counts['usda_skipped'] = skipped


def add_usda_generic(w, path, label):
    z = zipfile.ZipFile(path)
    names = {r['fdc_id']: r['description'] for r in zip_rows(z, 'food.csv')}
    units = {r['id']: r['name'] for r in zip_rows(z, 'measure_unit.csv')}
    nut = {}
    for r in zip_rows(z, 'food_nutrient.csv'):
        if r['nutrient_id'] in NID:
            nut.setdefault(r['fdc_id'], {})[NID[r['nutrient_id']]] = num(r['amount'])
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
        n = nut.get(fid, {})
        if fid not in nut:
            continue
        if not plausible(n.get('kcal'), n.get('protein'), n.get('carbs'), n.get('fat')):
            skipped += 1
            continue
        ps = [p for _, p in sorted(portions.get(fid, []), key=lambda x: x[0])][:4]
        w.add('usda-generic', fid, clean_text(name, 120), '', n, ps, 1.5)
    w.flush()
    w.counts[f'{label}_skipped'] = skipped


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--off', required=True)
    ap.add_argument('--branded', required=True)
    ap.add_argument('--sr', required=True)
    ap.add_argument('--fndds', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    w = Writer(a.out)
    taken = add_off(w, a.off)
    print('Open Food Facts US', w.counts.get('off', 0), 'skipped', w.counts.get('off_skipped', 0), flush=True)
    add_usda_branded(w, a.branded, taken)
    print('USDA branded not in Open Food Facts', w.counts.get('usda', 0), flush=True)
    add_usda_generic(w, a.sr, 'sr')
    add_usda_generic(w, a.fndds, 'fndds')
    print('USDA generic', w.counts.get('usda-generic', 0), flush=True)
    meta = {
        'schema': SCHEMA,
        'built': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d'),
        'sources': json.dumps({k: os.path.basename(v) for k, v in (('off', a.off), ('branded', a.branded), ('sr', a.sr), ('fndds', a.fndds))}),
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
