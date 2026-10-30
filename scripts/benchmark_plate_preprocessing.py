"""Offline plate-crop experiment; run inside the installed OCR image, not the live worker.

Input: directory of <id>.jpg files and manifest.json. Output: JSON results only.
No database, camera, network, or production-configuration access is required.
Operator references are comparison labels, not an independently verified test set.
"""
import argparse
import hashlib
import json
import statistics
import time
import unicodedata
from pathlib import Path

from PIL import Image, ImageOps


def normalize(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text or '').upper() if c.isalnum())


def variants(image):
    # Deterministic interpolation only. No generated detail or OCR-driven selection.
    yield 'original', image
    yield 'pad16', ImageOps.expand(image, border=16, fill='white')
    for factor in (2, 4):
        enlarged = image.resize((image.width * factor, image.height * factor), Image.Resampling.BICUBIC)
        yield f'scale{factor}', enlarged
        if factor == 2:
            yield 'scale2_pad16', ImageOps.expand(enlarged, border=16, fill='white')
            for angle in (-30, -15, 15, 30):
                rotated = enlarged.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor='white')
                yield f'scale2_rotate{angle:+d}', ImageOps.expand(rotated, border=16, fill='white')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--pause', type=float, default=.15)
    parser.add_argument('--variants', nargs='+', help='Optional subset, e.g. original pad16')
    args = parser.parse_args()
    from worker import OCRRuntime, MAX_PIXELS, MAX_SIDE
    runtime = OCRRuntime()
    manifest = json.loads((args.input / 'manifest.json').read_text())
    args.output.mkdir(parents=True, exist_ok=True)
    results = []
    for index, item in enumerate(manifest):
        path = args.input / (item['id'] + '.jpg')
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != item['sha256']:
            raise ValueError('Input hash mismatch: ' + item['id'])
        image = Image.open(path).convert('RGB')
        for variant, prepared in variants(image):
            if args.variants and variant not in args.variants:
                continue
            record = {'id': item['id'], 'variant': variant, 'input_size': list(image.size),
                      'prepared_size': list(prepared.size), 'kind': item.get('kind', 'camera')}
            if max(prepared.size) > MAX_SIDE or prepared.width * prepared.height > MAX_PIXELS:
                record['skipped'] = 'Exceeds production input bounds'
            else:
                start = time.perf_counter()
                try:
                    result = runtime.infer(prepared, item.get('profile', 'en'))
                    record['elapsed_ms'] = round((time.perf_counter() - start) * 1000, 2)
                    record['lines'] = result['lines']
                    record['text'] = ' '.join(line['text'] for line in result['lines']).strip()
                    record['mean_score'] = statistics.mean(line['score'] for line in result['lines']) if result['lines'] else None
                    reference = item.get('operator_reference') or item.get('control_reference')
                    if reference:
                        record['reference_kind'] = 'operator' if item.get('operator_reference') else 'control'
                        record['exact_reference_match'] = normalize(record['text']) == normalize(reference)
                except Exception as exc:
                    record['error'] = type(exc).__name__ + ': ' + str(exc)
                time.sleep(max(0, args.pause))
            results.append(record)
        (args.output / 'results.json').write_text(json.dumps(results, indent=2, ensure_ascii=False))
        print(json.dumps({'completed_images': index + 1, 'total_images': len(manifest)}), flush=True)
    summary = {}
    for name in dict.fromkeys(r['variant'] for r in results):
        group = [r for r in results if r['variant'] == name]
        camera = [r for r in group if r['kind'] == 'camera']
        latencies = [r['elapsed_ms'] for r in group if 'elapsed_ms' in r]
        summary[name] = {
            'camera_crops': len(camera),
            'camera_nonempty': sum(bool(r.get('text')) for r in camera),
            'operator_reference_matches': sum(r.get('exact_reference_match', False) for r in camera),
            'operator_reference_count': sum(r.get('reference_kind') == 'operator' for r in camera),
            'control_reference_count': sum(r.get('reference_kind') == 'control' for r in group),
            'skipped': sum('skipped' in r for r in group),
            'control_matches': sum(r.get('exact_reference_match', False) for r in group if r['kind'] == 'positive_control'),
            'negative_control_nonempty': sum(bool(r.get('text')) for r in group if r['kind'] == 'negative_control'),
            'errors': sum('error' in r for r in group),
            'median_ms': round(statistics.median(latencies), 2) if latencies else None,
        }
    (args.output / 'summary.json').write_text(json.dumps(summary, indent=2))
    print(json.dumps({'summary': summary}), flush=True)


if __name__ == '__main__':
    main()
