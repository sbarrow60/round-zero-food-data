"""Packs a built foods.db for download: foods.db.gz plus manifest.json describing it.

The app reads manifest.json (src/engine/foodSearch.ts parseManifest), downloads the .gz from `url`,
checks its SHA-256, unpacks it and checks the database before swapping it in.

usage: python3 -I publish.py foods.db --url https://.../foods.db.gz --out dist/
"""
import argparse
import gzip
import hashlib
import json
import os
import shutil
import sqlite3


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('db')
    ap.add_argument('--url', required=True, help='where foods.db.gz will be downloaded from (https)')
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    if not a.url.startswith('https://'):
        raise SystemExit('The download URL must be https.')
    con = sqlite3.connect(f'file:{a.db}?mode=ro', uri=True)
    meta = dict(con.execute('SELECT key, value FROM meta').fetchall())
    rows = con.execute('SELECT count(*) FROM food').fetchone()[0]
    if con.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
        raise SystemExit('The database failed its integrity check.')
    con.close()
    os.makedirs(a.out, exist_ok=True)
    gz_path = os.path.join(a.out, 'foods.db.gz')
    with open(a.db, 'rb') as src, gzip.GzipFile(gz_path, 'wb', compresslevel=9, mtime=0) as dst:
        shutil.copyfileobj(src, dst, 1 << 20)
    sha = hashlib.sha256()
    with open(gz_path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            sha.update(chunk)
    manifest = {
        'schema': meta['schema'],
        'built': meta['built'],
        'url': a.url,
        'gzBytes': os.path.getsize(gz_path),
        'gzSha256': sha.hexdigest(),
        'bytes': os.path.getsize(a.db),
        'rows': rows,
    }
    with open(os.path.join(a.out, 'manifest.json'), 'w') as fh:
        json.dump(manifest, fh, indent=2)
    print(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
