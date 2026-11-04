"""Replay original-first / pad16-fallback policy on saved OCR results.

No inference, database writes, or services. References are used for evaluation
only. This tests an experimental policy, not an installed worker integration.
"""
import argparse
import base64
from collections import Counter
import hashlib
import html
import importlib.util
import json
from pathlib import Path
import sys

spec = importlib.util.spec_from_file_location('plate_parser', Path(__file__).resolve().parents[1] / 'backend/vehicles/plate_parser.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def select(original, padded):
    first = module.parse_plate_lines(original)
    # Do not hide conflicts or overwrite an already format-matching reading.
    if first['status'] != 'no_supported_candidate':
        return 'original', first
    fallback = module.parse_plate_lines(padded)
    if fallback['status'] in ('candidate', 'ambiguous'):
        return 'pad16', fallback
    return 'original', first


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--results', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    rows = json.loads(args.results.read_text())
    pairs = {}
    for row in rows:
        if row['variant'] in ('original', 'pad16') and 'lines' in row:
            pairs.setdefault(row['id'], {})[row['variant']] = row
    report, counts = [], Counter()
    for item in json.loads((args.input / 'manifest.json').read_text()):
        pair = pairs.get(item['id'], {})
        if set(pair) != {'original', 'pad16'}:
            raise ValueError('Incomplete pair: ' + item['id'])
        data = (args.input / (item['id'] + '.jpg')).read_bytes()
        if hashlib.sha256(data).hexdigest() != item['sha256']:
            raise ValueError('Changed source image: ' + item['id'])
        original, padded = pair['original'], pair['pad16']
        source, selected = select(original['lines'], padded['lines'])
        baseline = module.parse_plate_lines(original['lines'])
        label = item.get('operator_reference')
        reference = ''.join(c for c in (label or '').upper() if c.isalnum()) or None
        group = original.get('kind', 'camera')
        counts[group + '_images'] += 1
        counts[group + '_baseline_candidates'] += bool(baseline['plate'])
        counts[group + '_combined_candidates'] += bool(selected['plate'])
        counts[group + '_fallback_attempts'] += baseline['status'] == 'no_supported_candidate'
        if reference:
            counts['operator_reference_images'] += 1
            counts['baseline_exact_reference_matches'] += baseline['plate'] == reference
            counts['combined_exact_reference_matches'] += selected['plate'] == reference
        report.append({'id': item['id'], 'kind': group, 'source_kind': item.get('source_kind'),
                       'original_text': original['text'], 'padded_text': padded['text'],
                       'selected_source': source, 'selected': selected,
                       'baseline_plate': baseline['plate'], 'operator_reference': reference})
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'results.json').write_text(json.dumps(report, indent=2))
    (args.output / 'summary.json').write_text(json.dumps(dict(counts), indent=2))
    escape = lambda value: html.escape(str(value or '—'))
    cells = []
    for row in report:
        data = (args.input / (row['id'] + '.jpg')).read_bytes()
        cells.append('<tr><td><img src="data:image/jpeg;base64,' + base64.b64encode(data).decode() + '"><br>' + escape(row['id']) + '</td>' + ''.join('<td>' + escape(value) + '</td>' for value in [row['original_text'], row['padded_text'], row['selected']['plate'], row['selected_source'], row['operator_reference']]) + '</tr>')
    (args.output / 'report.html').write_text('''<!doctype html><meta charset="utf-8"><title>Padding + parsing offline replay</title>
<style>body{background:#111c28;color:#e0ebef;font:16px system-ui;padding:28px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #425366;padding:12px;text-align:left}img{max-width:240px;max-height:150px}pre{white-space:pre-wrap}</style>
<h1>Padding + parsing offline replay</h1><p>Saved OCR outputs; no fresh inference or deployment. Original crop first; try 16-pixel padding only when the parser finds no supported candidate. A matching format is not proof of a correct plate. No automatic confirmation. Source image hashes verified.</p>
<p>Operator references cover only a small subset. Other results are unverified. Repeated sightings may show the same vehicle. No tracking or camera-quality improvement is tested here.</p><pre>''' + escape(json.dumps(dict(counts), indent=2)) + '</pre><table><tr><th>Original evidence</th><th>Original OCR</th><th>Padded OCR</th><th>Selected candidate</th><th>Source</th><th>Operator reference</th></tr>' + ''.join(cells) + '</table>')
    print(json.dumps(dict(counts), indent=2))


if __name__ == '__main__':
    main()
