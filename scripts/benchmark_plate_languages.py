"""Isolated ar+en experiment. No network, database or production worker access.

Runs the existing full OCR path twice (including text detection); timings are
not an optimized shared-detector implementation or a production load test.
Unfamiliar readings and disagreements remain review evidence, never confirmed.
"""
import argparse
import base64
import hashlib
import html
import importlib.util
import json
import statistics
import sys
import time
import unicodedata
from pathlib import Path


def key(text):
    text = unicodedata.normalize('NFKC', text).upper()
    return ''.join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text if not c.isspace())


def combine(outputs, parse):
    # No confidence competition or character substitution across recognizers.
    readings = {}
    for profile, output in outputs.items():
        text = '\n'.join(line['text'] for line in output['lines']).strip()
        if text:
            readings.setdefault(key(text), []).append(profile)
    if not readings:
        return {'status': 'no_text', 'suggestion': None, 'review_required': True}
    if len(readings) > 1:
        return {'status': 'conflicting_readings', 'suggestion': None, 'review_required': True}
    profile = next(iter(readings.values()))[0]
    parsed = parse(outputs[profile]['lines'], 'LB')
    return {'status': 'candidate_needs_review' if parsed['plate'] else 'unfamiliar_format_needs_review',
            'suggestion': parsed['plate'], 'review_required': True}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--input', type=Path, required=True)
    ap.add_argument('--output', type=Path, required=True)
    ap.add_argument('--parser', type=Path, required=True)
    args = ap.parse_args()
    spec = importlib.util.spec_from_file_location('parser', args.parser)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    from worker import OCRRuntime
    from PIL import Image, ImageDraw, ImageFont
    runtime = OCRRuntime()
    args.output.mkdir(parents=True, exist_ok=True)
    samples = []
    for item in json.loads((args.input/'manifest.json').read_text()):
        path = args.input/(item['id']+'.jpg'); data = path.read_bytes()
        assert hashlib.sha256(data).hexdigest() == item['sha256']
        samples.append((item['id'], 'saved_camera' if item.get('kind', 'camera') == 'camera' else item['kind'],
                        Image.open(path).convert('RGB'), item.get('operator_reference') or item.get('control_reference')))
    for name, label in [('arabic_digits','١٢٣٤٥٦'),('english_prefix','G 123444'),
                        ('foreign_pattern','AB 123 CD'),('foreign_hyphen','AB-1234'),
                        ('foreign_diacritic','ÅB 12345'),('blank','')]:
        im = Image.new('RGB',(560,120),'white')
        ImageDraw.Draw(im).text((24,22),label,fill='black',font=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',52))
        samples.append((name,'synthetic_control',im,label))
    rows=[]
    for name, kind, im, reference in samples:
        outputs={}; start=time.perf_counter()
        for profile in ('ar','en'):
            outputs[profile]=runtime.infer(im,profile)
        elapsed=round((time.perf_counter()-start)*1000,2)
        decision=combine(outputs,module.parse_plate_lines)
        row={'id':name,'kind':kind,'reference':reference,'outputs':outputs,'combined':decision,'elapsed_ms':elapsed}
        row['exact_by_profile']={p: key('\n'.join(l['text'] for l in o['lines'])) == key(reference) if reference is not None else None for p,o in outputs.items()}
        row['suggestion_exact']=key(decision['suggestion'])==key(reference) if reference is not None and decision['suggestion'] else None
        rows.append(row)
        im.save(args.output/(name+'.jpg'))
        (args.output/'results.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2))
        print(json.dumps({'completed':len(rows),'total':len(samples),'id':name,'status':decision['status']}),flush=True)
        time.sleep(.25)
    from collections import Counter
    summary={'samples':len(rows),'statuses':dict(Counter(r['combined']['status'] for r in rows)),
             'median_pair_ms':statistics.median(r['elapsed_ms'] for r in rows),
             'camera_references':sum(r['kind']=='saved_camera' and r['reference'] is not None for r in rows),
             'camera_exact_by_profile':{p:sum(r['kind']=='saved_camera' and r['exact_by_profile'][p] is True for r in rows) for p in ('ar','en')},
             'synthetic_controls':[{'id':r['id'],'reference':r['reference'],'exact':r['exact_by_profile'],'decision':r['combined']} for r in rows if r['kind']=='synthetic_control'],
             'limitations':'Sequential full OCR calls, one GPU; no production changes. Foreign patterns are synthetic, not country validation. Unknown readings retained; no automatic associations.'}
    (args.output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    esc=lambda x:html.escape(str(x if x is not None else 'Unlabeled'))
    table=[]
    for r in rows:
        img=base64.b64encode((args.output/(r['id']+'.jpg')).read_bytes()).decode()
        texts=['\n'.join(l['text'] for l in r['outputs'][p]['lines']) for p in ('ar','en')]
        table.append('<tr><td><img src="data:image/jpeg;base64,'+img+'"><br>'+esc(r['id'])+'</td>'+''.join('<td dir="auto">'+esc(t)+'</td>' for t in [r['reference'],*texts,r['combined']['status'],r['combined']['suggestion']])+'</tr>')
    (args.output/'report.html').write_text('<!doctype html><meta charset="utf-8"><title>Arabic + English plate experiment</title><style>body{background:#101923;color:#e1ebf4;font:16px system-ui;padding:24px}td,th{border:1px solid #536579;padding:12px;white-space:pre-wrap}table{border-collapse:collapse}img{max-width:260px;max-height:110px}</style><h1>Arabic + English: offline test</h1><p>Raw readings are retained. Conflicts and unfamiliar formats need review. No production deployment; labeled camera coverage is limited. Synthetic controls are not camera accuracy.</p><pre>'+esc(json.dumps(summary,ensure_ascii=False,indent=2))+'</pre><table><tr><th>Crop</th><th>Reference</th><th>Arabic OCR</th><th>English OCR</th><th>Decision</th><th>Suggestion</th></tr>'+''.join(table)+'</table>')
    print(json.dumps(summary,ensure_ascii=False),flush=True)

if __name__=='__main__':
    main()
