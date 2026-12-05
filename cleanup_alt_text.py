#!/usr/bin/env python3
"""Find artwork cover/gallery image alt text that looks like a leftover camera/app
file name (e.g. "IMG_0760", "WhatsApp Image 2026-09-12 at 13.37.43") and report
what it would be replaced with (the artwork title).

This is a narrower, read-first companion to normalize_data.py's `normalize` command
(which already fixes alt text as part of a broader pass over slugs/file names/cache
headers) — use this when you only want to audit/fix alt text, without touching
anything else.

Uses the same looks_like_filename() heuristic as normalize_data.py (see
normalizer/alt_rules.py) and the same init_firebase() / dry-run-by-default /
runs/<timestamp>-<dryrun|apply>/ output convention.

Commands (everything is a DRY RUN unless --apply is passed):
  find-filename-alts  [--apply]
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import sys
from pathlib import Path

import firebase_admin
from dotenv import load_dotenv
from firebase_admin import credentials, firestore

from normalizer.alt_rules import looks_like_filename
from normalizer.file_names import name_of, path_from_url

ROOT = Path(__file__).resolve().parent


def init_firebase():
	load_dotenv(ROOT / '.env')
	sa_path = os.getenv('SERVICE_ACCOUNT_PATH')
	project_id = os.getenv('PROJECT_ID')
	if not sa_path or not project_id:
		sys.exit('SERVICE_ACCOUNT_PATH and PROJECT_ID must be set in .env')
	sa_path = str((ROOT / sa_path).resolve()) if not os.path.isabs(sa_path) else sa_path
	firebase_admin.initialize_app(credentials.Certificate(sa_path), {'projectId': project_id})
	return firestore.client()


def new_run_dir(kind: str) -> Path:
	stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
	d = ROOT / 'runs' / f'alt-cleanup-{stamp}-{kind}'
	d.mkdir(parents=True, exist_ok=True)
	return d


def find_alt_issues(db) -> list[dict]:
	rows = []
	for artwork in db.collection('artworks').stream():
		data = artwork.to_dict()
		title = str(data.get('title') or '').strip()
		if not title:
			continue

		cover = data.get('coverImage') or {}
		alt = str(cover.get('alt') or '')
		file_name = name_of(path_from_url(cover.get('original')) or '') if cover.get('original') else ''
		# Same gate as normalize_data.py's plan_image(): only a real change (alt != title)
		# that also looks like a leftover file name — otherwise an alt that already equals
		# the title false-positives against looks_like_filename() whenever the file itself
		# was named after the slug (the normal case for every image uploaded since 2026-09-27).
		if file_name and alt.strip() != title and looks_like_filename(alt, file_name):
			rows.append({
				'doc_path': f'artworks/{artwork.id}',
				'field': 'coverImage.alt',
				'current_alt': alt,
				'proposed_alt': title,
			})

		for img in artwork.reference.collection('gallery').stream():
			idata = img.to_dict()
			ialt = str(idata.get('alt') or '')
			ifile_name = name_of(path_from_url(idata.get('original')) or '') if idata.get('original') else ''
			if ifile_name and ialt.strip() != title and looks_like_filename(ialt, ifile_name):
				rows.append({
					'doc_path': f'artworks/{artwork.id}/gallery/{img.id}',
					'field': 'alt',
					'current_alt': ialt,
					'proposed_alt': title,
				})
	return rows


def write_report(run_dir: Path, rows: list[dict]) -> None:
	with open(run_dir / 'report.csv', 'w', newline='') as f:
		w = csv.writer(f)
		w.writerow(['doc_path', 'field', 'current_alt', 'proposed_alt'])
		for r in rows:
			w.writerow([r['doc_path'], r['field'], r['current_alt'], r['proposed_alt']])


def cmd_find_filename_alts(args) -> None:
	db = init_firebase()
	run_dir = new_run_dir('apply' if args.apply else 'dryrun')
	rows = find_alt_issues(db)
	write_report(run_dir, rows)

	print(f'Found {len(rows)} filename-like alt text(s).')
	print(f'Report: {run_dir / "report.csv"}')

	if not args.apply:
		print('\nDry run — nothing written. Re-run with --apply to update Firestore.')
		return

	batch = db.batch()
	count = 0
	for r in rows:
		ref = db.document(r['doc_path'])
		batch.update(ref, {r['field']: r['proposed_alt']})
		count += 1
		if count % 400 == 0:
			batch.commit()
			batch = db.batch()
	if count % 400 != 0:
		batch.commit()
	print(f'Updated {count} document field(s).')


def main() -> None:
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	sub = parser.add_subparsers(dest='command', required=True)

	p = sub.add_parser('find-filename-alts', help='report (default) or apply alt-text fixes for filename-like alts')
	p.add_argument('--apply', action='store_true', help='write changes (default: dry run)')
	p.set_defaults(func=cmd_find_filename_alts)

	args = parser.parse_args()
	args.func(args)


if __name__ == '__main__':
	main()
