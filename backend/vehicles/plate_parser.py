"""Conservative OCR candidate extraction, not legal plate validation.

LB rules cover a single Latin prefix + 3–7 digits and the user-confirmed
six-digit numeric format. This is not an exhaustive military plate specification. Other
formats remain available in raw OCR for operator review. Never substitute
ambiguous letters/digits or infer identity from a matching format.
"""
import re
import unicodedata

_PATTERN = re.compile(r'[A-Z][0-9]{3,7}\Z')
_NUMERIC_PATTERN = re.compile(r'[0-9]{6}\Z')
_SEPARATORS = re.compile(r'[\s\-]+')


def _normalize(text):
    text = unicodedata.normalize('NFKC', text).upper()
    return ''.join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)


# Position-specific hypotheses, never automatic identity corrections.
PREFIX_ALTERNATIVES = {'0': ('O',), '1': ('I', 'L'), '2': ('Z',),
                       '5': ('S',), '6': ('G',), '8': ('B',)}
DIGIT_ALTERNATIVES = {'O': '0', 'Q': '0', 'D': '0', 'I': '1', 'L': '1',
                      'Z': '2', 'S': '5', 'G': '6', 'B': '8'}


def correction_suggestions(raw):
    suggestions = {}
    sources = [(text, [i]) for i, text in enumerate(raw)]
    sources += [(raw[i] + ' ' + raw[i+1], [i, i+1]) for i in range(len(raw)-1)
                if re.fullmatch(r'[A-Za-z012568]', _normalize(raw[i]))]
    for text, indices in sources:
        normalized = _normalize(text).strip()
        # Numeric prefixes require a visible separator and six following slots.
        # A valid six-digit numeric plate always takes precedence.
        if re.fullmatch(r'[0-9]{6}', re.sub(r'\s+', '', normalized)):
            continue
        match = re.fullmatch(r'([A-Z])\s*-?\s*([0-9OQDILZSGB]{3,7})', normalized)
        if match:
            prefix, tail = match.groups()
            prefixes = (prefix,)
        else:
            match = re.fullmatch(r'([012568])\s+([0-9OQDILZSGB]{6})', normalized)
            if not match:
                continue
            prefix, tail = match.groups()
            prefixes = PREFIX_ALTERNATIVES[prefix]
        changes = int(prefix.isdigit()) + sum(c in DIGIT_ALTERNATIVES for c in tail)
        if not 1 <= changes <= 2:
            continue
        digits = ''.join(DIGIT_ALTERNATIVES.get(c, c) for c in tail)
        for alternative in prefixes:
            plate = alternative + digits
            suggestions.setdefault(plate, {'plate': plate, 'line_indices': indices,
                'reason': 'Possible letter/digit confusion; compare with the image',
                'requires_confirmation': True})
    return list(suggestions.values())[:8]


def parse_plate_lines(lines, country='LB'):
    raw = [str(line.get('text', '')).strip() for line in lines]
    result = {'version': 3, 'raw_text': '\n'.join(raw), 'candidates': [],
              'suggestions': [], 'requires_confirmation': True, 'plate': None, 'status': 'no_supported_candidate', 'line_indices': []}
    if country.upper() != 'LB':
        result.update(status='unsupported_country')
        return result
    normalized = [_SEPARATORS.sub('', _normalize(text)) for text in raw]
    candidates = {}
    for index, text in enumerate(normalized):
        if _PATTERN.fullmatch(text):
            candidates.setdefault(text, [index])
    # Join adjacent prefix/number lines only; never concatenate unrelated words.
    prefixed_number_indices = set()
    for index in range(len(normalized) - 1):
        if re.fullmatch(r'[A-Z]', normalized[index]) and re.fullmatch(r'[0-9]{3,7}', normalized[index + 1]):
            candidates.setdefault(normalized[index] + normalized[index + 1], [index, index + 1])
            prefixed_number_indices.add(index + 1)
    # A split civilian plate must not also yield a conflicting numeric candidate.
    # Numeric candidates accept spacing, but not date/time punctuation or words.
    # Never join separate number lines: their order/layout has not been validated.
    for index, text in enumerate(raw):
        numeric = re.sub(r'\s+', '', _normalize(text))
        if index not in prefixed_number_indices and _NUMERIC_PATTERN.fullmatch(numeric):
            candidates.setdefault(numeric, [index])
    result['suggestions'] = correction_suggestions(raw)
    result['candidates'] = list(candidates)
    if len(candidates) == 1:
        plate = next(iter(candidates))
        result.update(plate=plate, status='candidate', line_indices=candidates[plate])
    elif candidates:
        result['status'] = 'ambiguous'
    return result


def apply_pending_ocr(sighting, lines, parsing, normalize_key):
    """Apply an unconfirmed suggestion only; operator decisions take precedence."""
    if sighting.review_state != 'pending':
        return
    if parsing['status'] == 'unsupported_country':
        raw = ' '.join(str(line.get('text', '')) for line in lines).strip()[:64]
        selected_lines = lines
    else:
        raw = parsing['plate'] or ''
        selected_lines = [lines[i] for i in parsing['line_indices']]
    sighting.plate = raw or None
    sighting.plate_key = normalize_key(raw) or None
    sighting.plate_score = (sum(float(line.get('score', 0)) for line in selected_lines)
                            / len(selected_lines)) if selected_lines else None
    # Text outside this narrow pattern is not evidence that a plate is unreadable.
    # Leave it in Needs review, with raw OCR retained in the candidate metadata.
    if not raw and not parsing['raw_text'].strip():
        sighting.review_state = 'unreadable'
