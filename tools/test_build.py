"""Tests for build.py on tiny made-up sources. Also writes the small database the app's tests search.

usage: python3 -I tools/fooddb/test_build.py            run the tests
       python3 -I tools/fooddb/test_build.py --fixture  also (re)write test/fixtures/foods-mini.db
"""
import csv
import gzip
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, '..', '..', 'test', 'fixtures', 'foods-mini.db')

OFF_COLS = ['code', 'product_name', 'abbreviated_product_name', 'generic_name', 'brands', 'countries_tags', 'serving_size', 'serving_quantity', 'unique_scans_n',
            'energy-kcal_100g', 'energy_100g', 'proteins_100g', 'carbohydrates_100g', 'fat_100g', 'fiber_100g']
OFF_ROWS = [
    # code, name, abbr, generic, brands, countries, serving, qty, scans, kcal, kJ, protein, carbs, fat, fiber
    ['0096619290038', 'Boneless Skinless Chicken Breasts', '', '', 'Kirkland Signature,Costco', 'en:united-states', '4 oz (112 g)', '112', '40', '110', '', '23', '0', '1.5', ''],
    ['0850006801013', 'Huel Black Edition', '', '', 'Huel', 'en:united-states,en:united-kingdom', '2 scoops (90 g)', '', '12', '444', '', '44', '27', '19', '8'],
    ['5000159407236', 'Mars Bar', '', '', 'Mars', 'en:united-kingdom', '1 bar (51 g)', '51', '900', '449', '', '4', '70', '17', '1'],
    ['0040000001234', 'Only kilojoules', '', '', 'Test', 'en:united-states', '', '', '', '', '1000', '10', '20', '5', ''],
    ['0040000009999', 'Impossible', '', '', 'Test', 'en:united-states', '', '', '', '1200', '', '10', '20', '5', ''],
    ['0040000005555', 'No macros', '', '', 'Test', 'en:united-states', '', '', '', '100', '', '', '20', '5', ''],
    ['0012345678905', 'Crème brûlée', '', '', 'Bonne Maman', 'en:united-states', '1 pot (100 g)', '100', '3', '250', '', '4', '24', '15', '0'],
    ['128501447328300349', 'Thick Apricot Spread', '', '', 'Test', 'en:united-states', '', '', '', '240', '', '0.5', '60', '0', ''],
]


def write_off(path):
    with gzip.open(path, 'wt', encoding='utf-8', newline='') as fh:
        fh.write('\t'.join(OFF_COLS) + '\n')
        for r in OFF_ROWS:
            fh.write('\t'.join(r) + '\n')


def csv_text(header, rows):
    buf = io.StringIO()
    w = csv.writer(buf, quoting=csv.QUOTE_ALL)
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


def write_zip(path, folder, files):
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr(folder + '/', '')
        for name, (header, rows) in files.items():
            z.writestr(f'{folder}/{name}', csv_text(header, rows))


def nutrients(rows):
    out = []
    for fid, kcal, p, c, f in rows:
        for nid, v in (('1008', kcal), ('1003', p), ('1005', c), ('1004', f)):
            out.append([str(len(out) + 1), fid, nid, str(v)])
    return out


def write_sources(d):
    off = os.path.join(d, 'off.csv.gz')
    write_off(off)
    branded = os.path.join(d, 'branded.zip')
    write_zip(branded, 'FoodData_Central_branded_food_csv_test', {
        'branded_food.csv': (['fdc_id', 'brand_owner', 'brand_name', 'gtin_upc', 'serving_size', 'serving_size_unit', 'household_serving_fulltext', 'modified_date'], [
            ['1', 'Kirkland', '', '00096619290038', '112', 'g', '4 oz', '2021-01-01'],  # already in Open Food Facts
            ['2', 'Misfits', 'Misfits', '05060000000001', '45', 'g', '1 bar', '2022-01-01'],
            ['3', 'Misfits', 'Misfits', '05060000000001', '45', 'g', '1 bar', '2024-06-01'],  # newer record wins
            ['4', 'Campbell', '', '00051000198808', '240', 'ml', 'Amount per serving', '2020-09-12'],
        ]),
        'food.csv': (['fdc_id', 'description'], [['1', 'CHICKEN'], ['2', 'VEGAN PROTEIN BAR OLD'], ['3', 'VEGAN PROTEIN BAR'], ['4', 'BEEF STOCK']]),
        'food_nutrient.csv': (['id', 'fdc_id', 'nutrient_id', 'amount'], nutrients([('1', 110, 23, 0, 1.5), ('2', 400, 30, 40, 15), ('3', 420, 33, 38, 16), ('4', 4, 0.4, 0.4, 0)])),
    })
    sr = os.path.join(d, 'sr.zip')
    write_zip(sr, 'FoodData_Central_sr_legacy_food_csv_test', {
        'food.csv': (['fdc_id', 'description'], [['10', 'Bananas, raw'], ['11', 'Rice, white, cooked']]),
        'food_nutrient.csv': (['id', 'fdc_id', 'nutrient_id', 'amount'], nutrients([('10', 89, 1.1, 22.8, 0.3), ('11', 130, 2.7, 28.2, 0.3)])),
        'measure_unit.csv': (['id', 'name'], [['1000', 'cup'], ['9999', 'undetermined']]),
        'food_portion.csv': (['id', 'fdc_id', 'seq_num', 'amount', 'measure_unit_id', 'portion_description', 'modifier', 'gram_weight'], [
            ['1', '10', '2', '1', '1000', '', 'sliced', '150'],
            ['2', '10', '1', '1', '9999', '', 'medium (7" to 7-7/8" long)', '118'],
            ['3', '11', '1', '1', '1000', '', '', '158'],
        ]),
    })
    fndds = os.path.join(d, 'fndds.zip')
    write_zip(fndds, 'FoodData_Central_survey_food_csv_test', {
        'food.csv': (['fdc_id', 'description'], [['20', 'Milk, whole']]),
        'food_nutrient.csv': (['id', 'fdc_id', 'nutrient_id', 'amount'], nutrients([('20', 61, 3.2, 4.8, 3.3)])),
        'measure_unit.csv': (['id', 'name'], [['9999', 'undetermined']]),
        'food_portion.csv': (['id', 'fdc_id', 'seq_num', 'amount', 'measure_unit_id', 'portion_description', 'modifier', 'gram_weight'], [
            ['1', '20', '1', '', '9999', '1 cup', '10205', '244'],
            ['2', '20', '2', '', '9999', 'Quantity not specified', '90000', '0'],
        ]),
    })
    return off, branded, sr, fndds


# The same columns the app selects (src/data/foodDb.ts).
COLS = ("""CASE f.src WHEN 0 THEN 'off' WHEN 1 THEN 'usda' ELSE 'usda-generic' END AS src,
  CASE f.src WHEN 0 THEN 'off:' WHEN 1 THEN 'usda:' ELSE 'usda-generic:' END || f.ref AS key,
  CASE WHEN f.src < 2 THEN CAST(f.ref AS TEXT) END AS barcode, f.name, f.brand, f.kcal,
  f.protein / 10.0 AS protein, f.carbs / 10.0 AS carbs, f.fat / 10.0 AS fat, f.fiber / 10.0 AS fiber, f.servings, f.boost""")


def build(d):
    off, branded, sr, fndds = write_sources(d)
    out = os.path.join(d, 'foods.db')
    subprocess.run([sys.executable, '-I', os.path.join(HERE, 'build.py'), '--off', off, '--branded', branded, '--sr', sr, '--fndds', fndds, '--out', out], check=True, capture_output=True)
    return out


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.path = build(cls.tmp)
        cls.db = sqlite3.connect(cls.path)
        cls.db.row_factory = sqlite3.Row

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        shutil.rmtree(cls.tmp)

    def food(self, key):
        return self.db.execute(f'SELECT * FROM (SELECT {COLS} FROM food f) WHERE key = ?', (key,)).fetchone()

    def test_meta(self):
        meta = dict(self.db.execute('SELECT key, value FROM meta').fetchall())
        self.assertEqual(meta['schema'], '1')
        self.assertRegex(meta['built'], r'^\d{4}-\d{2}-\d{2}$')
        self.assertIn('Open Database License', meta['attribution'])

    def test_open_food_facts_us_only_with_plausible_values(self):
        keys = {r['key'] for r in self.db.execute(f'SELECT {COLS} FROM food f WHERE f.src = 0')}
        self.assertEqual(keys, {'off:96619290038', 'off:850006801013', 'off:40000001234', 'off:12345678905', 'off:128501447328300349'})
        # Bound as text, an 18-digit ref matches exactly.
        self.assertEqual(self.db.execute('SELECT name FROM food f WHERE f.src = 0 AND f.ref = ?', ('128501447328300349',)).fetchone()[0], 'Thick Apricot Spread')
        kj = self.food('off:40000001234')
        self.assertEqual(kj['kcal'], 239)  # 1000 kJ / 4.184
        chicken = self.food('off:96619290038')
        self.assertEqual(chicken['brand'], 'Kirkland Signature')
        self.assertEqual(json.loads(chicken['servings']), [{'label': '4 oz (112 g)', 'grams': 112.0}])
        self.assertEqual(json.loads(self.food('off:850006801013')['servings']), [{'label': '2 scoops (90 g)', 'grams': 90.0}])
        self.assertGreater(chicken['boost'], 0)

    def test_usda_branded_fills_gaps_with_latest_record(self):
        self.assertIsNone(self.food('usda:96619290038'))
        bar = self.food('usda:5060000000001')
        self.assertEqual((bar['name'], bar['kcal'], bar['protein'], bar['brand']), ('VEGAN PROTEIN BAR', 420, 33.0, 'Misfits'))
        stock = self.food('usda:51000198808')
        self.assertEqual(json.loads(stock['servings']), [{'label': '240 ml', 'grams': 240.0}])

    def test_generic_foods_with_portions(self):
        banana = self.food('usda-generic:10')
        self.assertEqual(json.loads(banana['servings']), [{'label': '1 medium (7" to 7-7/8" long)', 'grams': 118.0}, {'label': '1 cup sliced', 'grams': 150.0}])
        self.assertEqual(json.loads(self.food('usda-generic:11')['servings']), [{'label': '1 cup', 'grams': 158.0}])
        self.assertEqual(json.loads(self.food('usda-generic:20')['servings']), [{'label': '1 cup', 'grams': 244.0}])
        self.assertIsNone(banana['barcode'])

    def test_search_stems_words_and_ignores_accents(self):
        def search(q):
            return [r['key'] for r in self.db.execute(f'SELECT {COLS} FROM fts JOIN food f ON f.id = fts.rowid WHERE fts MATCH ? ORDER BY bm25(fts, 4.0, 1.0) - f.boost / 10.0', (q,))]
        self.assertEqual(search('"chicken" "breast"*'), ['off:96619290038'])
        self.assertEqual(search('"banana"'), ['usda-generic:10'])
        self.assertEqual(search('"creme" "brulee"*'), ['off:12345678905'])
        self.assertEqual(search('"kirkland"*'), ['off:96619290038'])

    def test_barcode_lookup_uses_the_index(self):
        plan = ' '.join(r[3] for r in self.db.execute('EXPLAIN QUERY PLAN SELECT id FROM food f WHERE f.src < 2 AND f.ref = ?', (96619290038,)))
        self.assertIn('food_barcode', plan)
        self.assertEqual(self.db.execute('SELECT name FROM food f WHERE f.src < 2 AND f.ref = ?', (96619290038,)).fetchone()[0], 'Boneless Skinless Chicken Breasts')


if __name__ == '__main__':
    if '--fixture' in sys.argv:
        sys.argv.remove('--fixture')
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(build(d), FIXTURE)
        print('wrote', os.path.normpath(FIXTURE))
    unittest.main()
