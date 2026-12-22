"""Stops a broken build from becoming the database every phone downloads.

Compares a new manifest.json with the current release's, if there is one, and fails when the new database
is suspiciously small: under MIN_ROWS foods, or more than MAX_DROP smaller than the last release (a cut-off
download or a changed source format usually shows up this way). The app also checks each download's SHA-256
and the database itself before using it, so this guards against a bad but intact build.

usage: python3 -I check_release.py new/manifest.json [previous/manifest.json]
"""
import json
import sys

MIN_ROWS = 500_000
MAX_DROP = 0.10


def load(path):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def main():
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    new = load(sys.argv[1])
    for key in ('schema', 'built', 'url', 'gzBytes', 'gzSha256', 'bytes', 'rows'):
        if key not in new:
            raise SystemExit(f'manifest.json has no {key}.')
    if not new['url'].startswith('https://'):
        raise SystemExit('The download address must be https.')
    if new['rows'] < MIN_ROWS:
        raise SystemExit(f"Only {new['rows']:,} foods (at least {MIN_ROWS:,} expected). Not publishing.")
    if len(sys.argv) == 3:
        old = load(sys.argv[2])
        if new['rows'] < old['rows'] * (1 - MAX_DROP):
            raise SystemExit(f"{new['rows']:,} foods, down from {old['rows']:,} in the last release. Not publishing.")
        if new['schema'] != old['schema']:
            print(f"Schema changes from {old['schema']} to {new['schema']}: older app versions will ask for an update.")
        print(f"{new['rows']:,} foods (last release {old['rows']:,}).")
    else:
        print(f"{new['rows']:,} foods (first release).")


if __name__ == '__main__':
    main()
