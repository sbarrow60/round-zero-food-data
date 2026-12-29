"""Checks a downloaded USDA FoodData Central zip holds the files the build reads.

USDA's download server sometimes answers with a smaller zip that is missing most of its files (Dec 29, 2026:
the Foundation Foods zip came back at 1.1 MB without food.csv, one try in three). curl sees a good download,
so the workflow runs this after each one and downloads again when it fails.

usage: python3 -I check_source.py <key> <file>    exit 0 when the file is usable, 1 when not
"""
import sys
import zipfile

NEEDS = {
    'branded': ('branded_food.csv', 'food.csv', 'food_nutrient.csv'),
    'sr': ('food.csv', 'food_nutrient.csv', 'food_portion.csv', 'measure_unit.csv'),
    'fndds': ('food.csv', 'food_nutrient.csv', 'food_portion.csv', 'measure_unit.csv', 'nutrient.csv'),
    'foundation': ('foundation_food.csv', 'food.csv', 'food_nutrient.csv', 'food_portion.csv', 'measure_unit.csv', 'nutrient.csv'),
}


def missing(key, path):
    """The files the build needs that the zip lacks (all of them if it isn't a readable zip)."""
    needs = NEEDS.get(key, ())
    if not needs:
        return []
    try:
        names = {n.rsplit('/', 1)[-1] for n in zipfile.ZipFile(path).namelist()}
    except (OSError, zipfile.BadZipFile):
        return list(needs)
    return [n for n in needs if n not in names]


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    if sys.argv[1] not in NEEDS:
        print(f'No check for {sys.argv[1]}')
        return 0
    gone = missing(sys.argv[1], sys.argv[2])
    if gone:
        print(f'{sys.argv[2]} is missing {", ".join(gone)}')
        return 1
    print(f'{sys.argv[2]} has what the build needs')
    return 0


if __name__ == '__main__':
    sys.exit(main())
