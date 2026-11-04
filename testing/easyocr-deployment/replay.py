import json
import urllib.request
import time
from pathlib import Path
from plate_parser import parse_plate_lines
for attempt in range(60):
    try:
        health = json.load(urllib.request.urlopen('http://127.0.0.1:8091/health/ready', timeout=2))
        break
    except Exception:
        time.sleep(1)
else:
    raise RuntimeError('Worker not ready')
print(json.dumps({'health': health}), flush=True)
rows = json.loads(Path('/samples/results.json').read_text())
assert len(rows) == 56
for row in rows:
    payload = Path('/samples', row['id']+'.png').read_bytes()
    request = urllib.request.Request('http://127.0.0.1:8091/recognize?profile=en', data=payload, headers={'Content-Type':'image/png'})
    response = json.load(urllib.request.urlopen(request, timeout=30))
    assert response['effective_languages'] == ['ar','en']
    assert response['review_required'] is True
    parsed = parse_plate_lines(response['lines'])
    assert parsed['requires_confirmation'] is True
    print(json.dumps({'id':row['id'], 'reference':row['reference'], 'kind':row['kind'], 'ocr':response, 'parsing':parsed},ensure_ascii=False),flush=True)
