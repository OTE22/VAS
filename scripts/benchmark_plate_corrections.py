"""Offline review-only parser experiment; not imported by production workers."""
import argparse
import base64
import html
import json
import re
import unicodedata
from pathlib import Path


def normalize(text):
    return ''.join(str(unicodedata.decimal(c)) if c.isdecimal() else c
                   for c in unicodedata.normalize('NFKC', text).upper())


def suggest(lines):
    raw = '\n'.join(str(line.get('text', '')) for line in lines)
    normalized = normalize(raw).strip()
    compact = re.sub(r'\s+', '', normalized)
    result = dict(raw_text=raw, normalized_text=normalized, suggestion=None,
                  status='unfamiliar_format', requires_confirmation=True)
    if not compact:
        result['status'] = 'no_text'
        return result
    # A numeric plate must never be reinterpreted as a prefix correction.
    # Do not merge separate numeric OCR lines into a numeric identity.
    nonempty = [normalize(line.get('text', '')).strip() for line in lines
                if str(line.get('text', '')).strip()]
    if len(nonempty) == 1 and re.fullmatch(r'[0-9]{6}', compact):
        result.update(suggestion=compact, status='normalized_candidate')
    elif re.fullmatch(r'[A-Z][0-9]{3,7}', compact) and (
            (len(nonempty) == 1 and re.fullmatch(r'[A-Z]\s*[0-9]{3,7}', normalized)) or (len(nonempty) == 2 and
            re.fullmatch(r'[A-Z]', nonempty[0]) and
            re.fullmatch(r'[0-9]{3,7}', nonempty[1]))):
        result.update(suggestion=compact, status='normalized_candidate')
    # Only an explicitly separated leading 6 is eligible, with six following
    # digits. An unseparated numeric reading provides no prefix evidence.
    elif re.fullmatch(r'6\s+[0-9]{6}', normalized):
        result.update(suggestion='G' + compact[1:], status='possible_prefix_correction')
    return result


def key(text):
    return re.sub(r'\s+', '', normalize(text))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', type=Path, required=True)
    ap.add_argument('--output', type=Path, required=True)
    args = ap.parse_args()
    source = json.loads((args.input / 'results.json').read_text())
    assert len(source) == 56 and len({r['id'] for r in source}) == 56
    rows = []
    for r in source:
        parsed = suggest(r['lines'])  # Never pass references into the parser.
        reference = r['reference']
        rows.append({**r, 'parsing': parsed, 'suggestion_exact':
                     key(parsed['suggestion']) == key(reference)
                     if parsed['suggestion'] is not None and reference is not None else None})
    camera = [r for r in rows if r['kind'] == 'saved_camera' and r['reference'] is not None]
    summary = {'samples': len(rows), 'labeled_camera_samples': len(camera),
               'raw_camera_exact': sum(r['exact'] is True for r in camera),
               'suggested_camera_exact': sum(r['suggestion_exact'] is True for r in camera),
               'suggestions': sum(r['parsing']['suggestion'] is not None for r in rows),
               'corrections': sum(r['parsing']['status'] == 'possible_prefix_correction' for r in rows),
               'note': 'Replay of saved EasyOCR outputs, no new inference. All suggestions require review. Rules designed after inspecting this dataset: diagnostic, not held-out accuracy validation. No production changes.'}
    args.output.mkdir(parents=True, exist_ok=True)
    for name, value in [('results', rows), ('summary', summary)]:
        (args.output / (name + '.json')).write_text(json.dumps(value, ensure_ascii=False, indent=2))
    esc = lambda x: html.escape(str(x if x is not None else '—'))
    cards = []
    for r in rows:
        image = base64.b64encode((args.input / (r['id'] + '.png')).read_bytes()).decode()
        p = r['parsing']
        cards.append('<article><img src="data:image/png;base64,' + image + '"><h3>' + esc(r['id']) + '</h3><p>' + esc(r['kind']) + '</p>' + ''.join('<p><b>' + label + '</b><br><span dir="auto">' + esc(value) + '</span></p>' for label, value in [('Raw EasyOCR', r['text']), ('Suggestion — confirm manually', p['suggestion']), ('Status', p['status']), ('Reference', r['reference']), ('Suggestion matches reference', r['suggestion_exact'])]) + '</article>')
    (args.output / 'report.html').write_text('<!doctype html><meta charset="utf-8"><title>56-image parser review</title><style>body{background:#101923;color:#edf3ff;font:16px system-ui;padding:24px}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:20px}article{background:#1a2b3b;padding:20px;border-radius:12px;overflow-wrap:anywhere}img{width:100%;height:150px;object-fit:contain}span{white-space:pre-wrap}pre{white-space:pre-wrap}</style><h1>56-image OCR parser review</h1><pre>' + esc(json.dumps(summary, indent=2)) + '</pre><main>' + ''.join(cards) + '</main>')
    print(json.dumps(summary, indent=2))
    for r in rows:
        if r['parsing']['suggestion']:
            print(r['id'], repr(r['text']), '=>', r['parsing']['suggestion'], r['suggestion_exact'])


if __name__ == '__main__':
    main()
