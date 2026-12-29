# Round Zero food database

The food database the Round Zero iPhone app downloads, so food search and barcode scans work on the phone
with no connection. This repository holds public food data and the scripts that build it. Nothing in it is
personal: food logs, weights and health data stay on the phone.

## What's in it

About 900,000 foods, rebuilt on the 3rd of each month:

1. USDA branded foods: the manufacturer's label data, latest record per barcode.
2. Open Food Facts products sold in the United States with calories, protein, carbs and fat per 100 g. Where
   both sources have a barcode, USDA's record is kept, unless its calories don't match its protein, carbs and
   fat and Open Food Facts' do.
3. USDA generic foods with their household portions: Foundation Foods first (lab-analyzed), then SR Legacy and FNDDS.

Rows with impossible values (over 900 kcal, over 100 g of a macro per 100 g, or negatives) are left out.

Doubtful rows stay in, so a scan still finds the product, but carry a `flags` value and rank lower in search:
1 when the calories don't match the protein, carbs and fat (more than 25 kcal and 25% apart, at 4, 4 and 9 kcal
per gram), 2 when three or more records of the same product exist and this one's calories are more than 15% from
their median. In the Dec 22, 2026 release that check would have marked about 30,400 rows for calories and
29,400 as far from other records of the same product.
The table layout is described at the top of `tools/build.py`.

## Download

Each release has two files:

| File | What it is |
| --- | --- |
| `foods.db.gz` | The SQLite database, gzip-compressed (about 55 MB; about 133 MB unpacked) |
| `manifest.json` | `schema`, `built` date, `url` of the `.gz`, its size and SHA-256, the unpacked size and the number of foods |

The app reads `https://github.com/sbarrow60/round-zero-food-data/releases/latest/download/manifest.json`,
downloads the `.gz` only when it is newer than the copy on the phone, checks its SHA-256, unpacks it, checks
the database and only then replaces the old one.

## Sources and licenses

| Source | License |
| --- | --- |
| [Open Food Facts](https://world.openfoodfacts.org/data), full CSV export | [Open Database License (ODbL) v1.0](https://opendatacommons.org/licenses/odbl/1-0/); individual contents under the [Database Contents License (DbCL) v1.0](https://opendatacommons.org/licenses/dbcl/1-0/) |
| [USDA FoodData Central](https://fdc.nal.usda.gov/download-datasets): Branded Foods, Foundation Foods, SR Legacy, Survey (FNDDS) | Public domain ("in the public domain and they are not copyrighted", [FoodData Central API Guide](https://fdc.nal.usda.gov/api-guide)) |

Contains data from Open Food Facts, available under the Open Database License. Because the database here is
built from Open Food Facts data, the database in each release is offered under the ODbL v1.0: see
`DATA-LICENSE.md`.

## How it's built

`.github/workflows/build.yml` runs monthly on GitHub's standard runner, and can be started by hand from the
Actions tab:

1. Test the build scripts on tiny made-up sources (`tools/test_build.py`).
2. Download the sources listed in `sources.json`.
3. Build `foods.db` (`tools/build.py`) and pack it with its manifest (`tools/publish.py`).
4. Refuse to publish a database with under 500,000 foods, or more than 10% fewer than the last release
   (`tools/check_release.py`).
5. Publish both files as the latest release, and record the manifest in `latest.json` with a commit. GitHub
   turns off scheduled workflows in a public repository after 60 days without activity; the monthly commit
   keeps the schedule on.

If a month's build fails, nothing is published and the app keeps using the last release.

USDA posts new FoodData Central files about every six months under new names. When it does, update the
`branded`, `fndds` or `foundation` address in `sources.json`.

To build by hand (Python 3.10 or later, about 3 GB of free disk):

```sh
python3 -I tools/test_build.py
python3 -I tools/build.py --off products.csv.gz --branded branded.zip --sr sr.zip --fndds fndds.zip --foundation foundation.zip --out foods.db
python3 -I tools/publish.py foods.db --url https://github.com/sbarrow60/round-zero-food-data/releases/download/<tag>/foods.db.gz --out dist/
```

The scripts here are kept in step with `tools/fooddb/` in the app's own repository.
