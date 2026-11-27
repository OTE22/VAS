"""Literal digit matching: never convert Arabic digits into English digits."""
import unicodedata
from .ocr_state import original_readings, reading


def digits_key(value):
    digits = ''.join(c for c in (value or '') if c.isdecimal())
    if not digits or len(digits) > 64:
        return None
    groups = set()
    for c in digits:
        if '0' <= c <= '9': groups.add('ascii')
        elif '\u0660' <= c <= '\u0669': groups.add('arabic')
        elif '\u06f0' <= c <= '\u06f9': groups.add('extended_arabic')
        else: return None
    return digits if len(groups) == 1 else None


def full_plate_key(value):
    return ''.join(c for c in unicodedata.normalize('NFC', value or '').upper() if c.isalnum())


def raw_ocr_text(result):
    """All returned crop readings, separated for export; never merge different plates for matching."""
    return '\n---\n'.join(original_readings(result))


def crop_text(plate):
    return reading(plate.get('ocr', {}))


def sighting_digits(sighting):
    if sighting.review_state == 'confirmed':
        return digits_key(sighting.plate)
    if sighting.review_state in ('rejected', 'unreadable'):
        return None
    if sighting.processing_state != 'done':
        return None
    # Multiple distinct plate readings require review; do not select a watchlist hit to resolve ambiguity.
    texts = [t for t in original_readings(sighting.ocr_result) if t.strip()]
    keys = [digits_key(t) for t in texts]
    return keys[0] if keys and all(k is not None and k == keys[0] for k in keys) else None
