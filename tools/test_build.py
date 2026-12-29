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
            'energy-kcal_100g', 'energy_100g', 'proteins_100g', 'carbohydrates_100g', 'fat_100g', 'fiber_100g', 'polyols_100g', 'erythritol_100g', 'alcohol_100g']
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
    # In both sources: USDA's label record wins (Dec 2026).
    ['0070000000017', 'Plain Greek Yogurt', '', '', 'Fage', 'en:united-states', '1 cup (227 g)', '227', '5', '130', '', '23', '9', '0.4', ''],
    # Calories that don't match the macros: kept, flagged, ranked lower.
    ['0040000007777', 'Granola Mismatch', '', '', 'Test', 'en:united-states', '', '', '', '100', '', '20', '20', '5', ''],
    # Three records of one product; the third is far off the others.
    ['0040000008881', 'Peanut Bar', '', '', 'Acme', 'en:united-states', '', '', '', '400', '', '20', '40', '18', ''],
    ['0040000008882', 'Peanut Bar', '', '', 'Acme', 'en:united-states', '', '', '', '410', '', '20', '42', '18', ''],
    ['0040000008883', 'Peanut Bar', '', '', 'Acme', 'en:united-states', '', '', '', '200', '', '10', '20', '9', ''],
    # Add up only once fiber, sugar alcohols or alcohol count (Dec 29): no longer flagged.
    ['0040000006661', 'Carb Balance Tortilla', '', '', 'Test', 'en:united-states', '1 tortilla (45 g)', '45', '', '190', '', '10', '50', '7', '30'],
    ['0040000006662', 'Birthday Cake Protein Bar', '', '', 'Test', 'en:united-states', '1 bar (60 g)', '60', '', '330', '', '33', '45', '15', '', '', '30', ''],
    ['0040000006663', 'Hazy IPA', '', '', 'Test', 'en:united-states', '1 can (355 ml)', '355', '', '60', '', '0.5', '5', '0', '', '', '', '6.5'],
]


def write_off(path):
    with gzip.open(path, 'wt', encoding='utf-8', newline='') as fh:
        fh.write('\t'.join(OFF_COLS) + '\n')
        for r in OFF_ROWS:
            fh.write('\t'.join(r + [''] * (len(OFF_COLS) - len(r))) + '\n')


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
            ['1', 'Kirkland', '', '00096619290038', '112', 'g', '4 oz', '2021-01-01'],  # in Open Food Facts too, but its numbers don't add up
            ['5', 'Fage', 'Fage', '00070000000017', '170', 'g', '1 container', '2025-03-01'],  # in Open Food Facts too, and wins
            ['2', 'Misfits', 'Misfits', '05060000000001', '45', 'g', '1 bar', '2022-01-01'],
            ['3', 'Misfits', 'Misfits', '05060000000001', '45', 'g', '1 bar', '2024-06-01'],  # newer record wins
            ['4', 'Campbell', '', '00051000198808', '240', 'ml', 'Amount per serving', '2020-09-12'],
        ]),
        'food.csv': (['fdc_id', 'description'], [['1', 'CHICKEN'], ['2', 'VEGAN PROTEIN BAR OLD'], ['3', 'VEGAN PROTEIN BAR'], ['4', 'BEEF STOCK'], ['5', 'TOTAL 0% PLAIN GREEK YOGURT']]),
        'food_nutrient.csv': (['id', 'fdc_id', 'nutrient_id', 'amount'], nutrients([('1', 110, 2.3, 0, 1.5), ('2', 400, 30, 40, 15), ('3', 420, 33, 38, 16), ('4', 4, 0.4, 0.4, 0), ('5', 54, 10.3, 3.6, 0)])),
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
        # As in the Oct 2024 file: nutrients by number (208 energy, 203 protein, 205 carbohydrate, 204 fat).
        'nutrient.csv': (['id', 'name', 'unit_name', 'nutrient_nbr', 'rank'], [['1008', 'Energy', 'KCAL', '208', '300'], ['1003', 'Protein', 'G', '203', '600'], ['1005', 'Carbohydrate, by difference', 'G', '205', '1110'], ['1004', 'Total lipid (fat)', 'G', '204', '800']]),
        'food_nutrient.csv': (['id', 'fdc_id', 'nutrient_id', 'amount'], [['1', '20', '208', '61'], ['2', '20', '203', '3.2'], ['3', '20', '205', '4.8'], ['4', '20', '204', '3.3']]),
        'measure_unit.csv': (['id', 'name'], [['9999', 'undetermined']]),
        'food_portion.csv': (['id', 'fdc_id', 'seq_num', 'amount', 'measure_unit_id', 'portion_description', 'modifier', 'gram_weight'], [
            ['1', '20', '1', '', '9999', '1 cup', '10205', '244'],
            ['2', '20', '2', '', '9999', 'Quantity not specified', '90000', '0'],
        ]),
    })
    foundation = os.path.join(d, 'foundation.zip')
    write_zip(foundation, 'FoodData_Central_foundation_food_csv_test', {
        # 30 is a Foundation Food; 31 is one of its samples and must stay out.
        'foundation_food.csv': (['fdc_id', 'NDB_number', 'footnote'], [['30', '5062', '']]),
        'food.csv': (['fdc_id', 'description'], [['30', 'Chicken, breast, boneless, skinless, raw'], ['31', 'Chicken, breast, sample 7']]),
        # Energy only by specific Atwater factors (2048) and fat as NLEA total fat (1085), as many Foundation Foods have.
        'food_nutrient.csv': (['id', 'fdc_id', 'nutrient_id', 'amount'], [
            ['1', '30', '2048', '106'], ['2', '30', '1003', '22.5'], ['3', '30', '1085', '1.9'], ['4', '30', '1005', '0'],
            ['5', '31', '1008', '110'], ['6', '31', '1003', '23'], ['7', '31', '1004', '2'], ['8', '31', '1005', '0'],
        ]),
        'measure_unit.csv': (['id', 'name'], [['9999', 'undetermined']]),
        'food_portion.csv': (['id', 'fdc_id', 'seq_num', 'amount', 'measure_unit_id', 'portion_description', 'modifier', 'gram_weight'], [
            ['1', '30', '1', '1', '9999', '1 breast', '', '174'],
        ]),
    })
    return off, branded, sr, fndds, foundation


# The same columns the app selects (src/data/foodDb.ts).
COLS = ("""CASE f.src WHEN 0 THEN 'off' WHEN 1 THEN 'usda' ELSE 'usda-generic' END AS src,
  CASE f.src WHEN 0 THEN 'off:' WHEN 1 THEN 'usda:' ELSE 'usda-generic:' END || f.ref AS key,
  CASE WHEN f.src < 2 THEN CAST(f.ref AS TEXT) END AS barcode, f.name, f.brand, f.kcal,
  f.protein / 10.0 AS protein, f.carbs / 10.0 AS carbs, f.fat / 10.0 AS fat, f.fiber / 10.0 AS fiber, f.servings, f.boost, f.flags""")


def build(d):
    off, branded, sr, fndds, foundation = write_sources(d)
    out = os.path.join(d, 'foods.db')
    subprocess.run([sys.executable, '-I', os.path.join(HERE, 'build.py'), '--off', off, '--branded', branded, '--sr', sr, '--fndds', fndds, '--foundation', foundation, '--out', out], check=True, capture_output=True)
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
        self.assertEqual(keys, {'off:96619290038', 'off:850006801013', 'off:40000001234', 'off:12345678905', 'off:128501447328300349', 'off:40000007777', 'off:40000008881', 'off:40000008882', 'off:40000008883',
                                'off:40000006661', 'off:40000006662', 'off:40000006663'})
        # Bound as text, an 18-digit ref matches exactly.
        self.assertEqual(self.db.execute('SELECT name FROM food f WHERE f.src = 0 AND f.ref = ?', ('128501447328300349',)).fetchone()[0], 'Thick Apricot Spread')
        kj = self.food('off:40000001234')
        self.assertEqual(kj['kcal'], 239)  # 1000 kJ / 4.184
        chicken = self.food('off:96619290038')
        self.assertEqual(chicken['brand'], 'Kirkland Signature')
        self.assertEqual(json.loads(chicken['servings']), [{'label': '4 oz (112 g)', 'grams': 112.0}])
        self.assertEqual(json.loads(self.food('off:850006801013')['servings']), [{'label': '2 scoops (90 g)', 'grams': 90.0}])
        self.assertGreater(chicken['boost'], 0)

    def test_usda_label_record_wins_a_shared_barcode_unless_its_numbers_dont_add_up(self):
        # Fage is in both: the USDA label record is kept, the volunteer one left out.
        self.assertIsNone(self.food('off:70000000017'))
        yogurt = self.food('usda:70000000017')
        self.assertEqual((yogurt['name'], yogurt['kcal'], yogurt['flags']), ('TOTAL 0% PLAIN GREEK YOGURT', 54, 4))
        # Kirkland's USDA record says 110 kcal from 2.3 g protein: Open Food Facts' consistent record is kept instead.
        self.assertIsNone(self.food('usda:96619290038'))
        self.assertEqual(self.food('off:96619290038')['flags'], 4)
        meta = json.loads(dict(self.db.execute('SELECT key, value FROM meta').fetchall())['counts'])
        self.assertEqual(meta['off_replaced_by_usda'], 1)

    def test_doubtful_records_are_kept_flagged_and_ranked_lower(self):
        mismatch = self.food('off:40000007777')
        self.assertEqual(mismatch['flags'], 1)  # 100 kcal against 205 from its macros
        self.assertLess(mismatch['boost'], 0)
        self.assertEqual(self.food('off:40000001234')['flags'], 1)  # 239 kcal from kJ against 165 from its macros
        bars = {k: self.food(k) for k in ('off:40000008881', 'off:40000008882', 'off:40000008883')}
        self.assertEqual([b['flags'] for b in bars.values()], [4, 4, 6])
        self.assertLess(bars['off:40000008883']['boost'], bars['off:40000008881']['boost'])
        found = [r['key'] for r in self.db.execute(f'SELECT {COLS} FROM fts JOIN food f ON f.id = fts.rowid WHERE fts MATCH ? ORDER BY bm25(fts, 4.0, 1.0) - f.boost / 10.0', ('"peanut" "bar"*',))]
        self.assertEqual(found[-1], 'off:40000008883')
        self.assertEqual(self.food('usda-generic:10')['flags'], 4)

    def test_fiber_sugar_alcohols_and_alcohol_count_in_the_check(self):
        # Each failed the plain 4, 4 and 9 check (Dec 22 build) and adds up once these count.
        for key in ('off:40000006661', 'off:40000006662', 'off:40000006663'):
            food = self.food(key)
            self.assertEqual(food['flags'], 4, key)
            self.assertGreater(food['boost'], -1, key)
        # Fiber lowers what the macros can give, it doesn't excuse calories far below that.
        self.assertEqual(self.food('off:40000007777')['flags'], 1)

    def test_foundation_foods_only_the_foods_and_ranked_first(self):
        chicken = self.food('usda-generic:30')
        self.assertEqual((chicken['name'], chicken['kcal'], chicken['protein'], chicken['fat'], chicken['flags']), ('Chicken, breast, boneless, skinless, raw', 106, 22.5, 1.9, 4))
        self.assertEqual(json.loads(chicken['servings']), [{'label': '1 breast', 'grams': 174.0}])
        self.assertIsNone(self.food('usda-generic:31'))
        self.assertGreater(chicken['boost'], self.food('usda-generic:10')['boost'])
        meta = json.loads(dict(self.db.execute('SELECT key, value FROM meta').fetchall())['counts'])
        self.assertEqual(meta['foundation'], 1)

    def test_usda_branded_fills_gaps_with_latest_record(self):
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
        self.assertEqual(search('"chicken" "breast"*'), ['usda-generic:30', 'off:96619290038'])  # lab-analyzed first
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
