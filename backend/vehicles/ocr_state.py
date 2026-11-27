"""One sighting's immutable OCR and operator correction, stored in its existing JSON."""
from copy import deepcopy
from datetime import datetime


def reading(ocr):
    if isinstance(ocr.get('raw_text'), str):
        return ocr['raw_text']
    return '\n'.join(str(line.get('text', '')) for line in ocr.get('lines', []))


def original_readings(result):
    result = result or {}
    if 'original_ocr' in result:
        return [reading(ocr) for ocr in result['original_ocr']]
    return [reading(p.get('ocr', {})) for p in result.get('plates', [])]


def preserve_original(result):
    """Freeze the earliest available nonempty engine response, including legacy evidence."""
    result = deepcopy(result or {})
    if 'original_ocr' not in result and any(t.strip() for t in original_readings(result)):
        result['original_ocr'] = [deepcopy(p.get('ocr', {})) for p in result.get('plates', [])]
    return result


def ocr_fields(row):
    raw = row.ocr_result or {}
    texts = original_readings(raw)
    original = texts[0] if texts else ''
    correction = raw.get('manual_correction') or {}
    # An explicit unreadable decision must never fall back to OCR.
    effective = row.plate
    if row.review_state == 'pending' and not correction and not effective and original.strip():
        effective = original
    return dict(original_ocr=original, original_ocr_readings=texts,
        edited_ocr=correction.get('value'), effective_plate=effective,
        correction_status='manually_corrected' if correction else 'not_corrected',
        modified_by=correction.get('username'), modified_by_id=correction.get('user_id'),
        modified_at=correction.get('modified_at'), ocr_completed_at=raw.get('ocr_completed_at'))


def apply_original_plate(row, normalize_key):
    if row.review_state != 'pending' or (row.ocr_result or {}).get('manual_correction'):
        return
    text = ocr_fields(row)['original_ocr']
    row.plate = text if text.strip() and len(text) <= 64 else None
    row.plate_key = normalize_key(row.plate) or None
    if not text.strip():
        row.review_state = 'unreadable'


def record_correction(row, value, user):
    raw = preserve_original(row.ocr_result)
    raw['manual_correction'] = {'value': value, 'user_id': user['id'],
        'username': user.get('username') or str(user['id']),
        'modified_at': datetime.utcnow().isoformat()+'Z'}
    row.ocr_result = raw


async def notify_sighting(row_id, version, pipeline_id, ocr_completed_at=None):
    """Call only after commit. API polling recovers a lost notification."""
    try:
        from backend.core.websocket_manager import ws_manager
        await ws_manager.broadcast({'type':'vehicle_sighting_updated', 'sighting_id':str(row_id),
            'version':version, 'ocr_completed_at':ocr_completed_at,
            'emitted_at':datetime.utcnow().isoformat()+'Z'}, pipeline_id=pipeline_id, admin_only=True)
    except Exception:
        import logging
        logging.getLogger(__name__).warning('Sighting update notification deferred; changes persisted')
