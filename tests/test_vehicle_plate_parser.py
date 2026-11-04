"""Pure OCR parsing tests; no database, models or services needed."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('plate_parser', Path(__file__).resolve().parents[1] / 'backend/vehicles/plate_parser.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def parse(*texts, country='LB'):
    return module.parse_plate_lines([{'text': text, 'score': .9} for text in texts], country)


class PlateParsingTests(unittest.TestCase):
    def test_corrections_are_review_only(self):
        for raw, expected in [('6 123456','G123456'), ('N146O92','N146092'),
                              ('8 123456','B123456'), ('G12S456','G125456')]:
            result = parse(raw)
            self.assertIsNone(result['plate'])
            self.assertIn(expected, [s['plate'] for s in result['suggestions']])
            self.assertTrue(all(s['requires_confirmation'] for s in result['suggestions']))
        self.assertEqual({s['plate'] for s in parse('1 123456')['suggestions']}, {'I123456', 'L123456'})
        for raw in ('612345', '٦١٢٣٤٥', '6123456', 'AB 123 CD', 'ÅB 12345', '48-1234'):
            self.assertEqual(parse(raw)['suggestions'], [])
        self.assertEqual(parse('6','123456')['suggestions'][0]['plate'], 'G123456')

    def test_observed_plates(self):
        for plate in ('N146092', 'O255017', 'G576062'):
            self.assertEqual(parse(plate)['plate'], plate)

    def test_normalizes_without_changing_characters(self):
        self.assertEqual(parse(' n - ١٤٦٠٩٢ ')['plate'], 'N146092')
        self.assertEqual(parse('Ｎ１４６０９２')['plate'], 'N146092')

    def test_overlay_does_not_pollute_plate(self):
        result = parse('mainn', 'N146092', '2026/10/30')
        self.assertEqual(result['plate'], 'N146092')
        self.assertEqual(result['line_indices'], [1])
        self.assertIn('mainn', result['raw_text'])

    def test_no_guessing(self):
        for text in ('mainn', 'N146O92', 'AB12CDE', 'N146092!', '12345', 'ب١٢٣٤٥٦'):
            self.assertIsNone(parse(text)['plate'])
            self.assertEqual(parse(text)['raw_text'], text)

    def test_split_lines(self):
        self.assertEqual(parse('N', '146092')['plate'], 'N146092')
        self.assertEqual(parse('N', 'mainn', '146092')['plate'], '146092')

    def test_conflicts_are_not_chosen(self):
        result = parse('N146092', 'O255017')
        self.assertEqual(result['status'], 'ambiguous')
        self.assertIsNone(result['plate'])
        self.assertEqual(parse('N146092', 'N146092')['plate'], 'N146092')

    def test_six_digit_arabic_indic_candidate_preserves_raw(self):
        result = parse('١٢٣٤٥٦')
        self.assertEqual(result['plate'], '123456')
        self.assertEqual(result['raw_text'], '١٢٣٤٥٦')
        self.assertEqual(result['line_indices'], [0])
        self.assertEqual(result['version'], 3)
        for text in ('123456', '۱۲۳۴۵۶', '١٢٣ ٤٥٦'):
            self.assertEqual(parse(text)['plate'], '123456')
        self.assertEqual(parse('٠٠١٢٣٤')['plate'], '001234')

    def test_numeric_candidate_rejects_words_dates_and_wrong_lengths(self):
        for text in ('12345', '1234567', '12-34-56', '12:34:56',
                     '١٢/٣٤/٥٦', 'الجيش ١٢٣٤٥٦', '123O56', '123456!'):
            self.assertIsNone(parse(text)['plate'])
        self.assertIsNone(parse('١٢٣', '٤٥٦')['plate'])
        self.assertEqual(parse('الجيش', '١٢٣٤٥٦')['plate'], '123456')

    def test_numeric_conflicts_and_equivalent_scripts(self):
        self.assertEqual(parse('١٢٣٤٥٦', '123456')['candidates'], ['123456'])
        for texts in [('١٢٣٤٥٦', '123457'), ('N123456', '١٢٣٤٥٦')]:
            result = parse(*texts)
            self.assertEqual(result['status'], 'ambiguous')
            self.assertIsNone(result['plate'])
        result = parse('N', '١٢٣٤٥٦')
        self.assertEqual(result['candidates'], ['N123456'])
        self.assertEqual(result['line_indices'], [0, 1])

    def test_empty_and_other_country(self):
        self.assertIsNone(parse()['plate'])
        self.assertEqual(parse('AB12CDE', country='GB')['status'], 'unsupported_country')


class ProcessingTests(unittest.TestCase):
    def row(self, state='pending'):
        from types import SimpleNamespace
        return SimpleNamespace(review_state=state, plate='OPERATOR123',
                               plate_key='OPERATOR123', plate_score=.75)

    def apply(self, row, lines, country='LB'):
        module.apply_pending_ocr(row, lines, module.parse_plate_lines(lines, country),
                                 lambda text: ''.join(c for c in text.upper() if c.isalnum()))

    def test_operator_decisions_are_preserved(self):
        for state in ('confirmed', 'rejected', 'unreadable'):
            row = self.row(state)
            before = vars(row).copy()
            self.apply(row, [{'text': 'N146092', 'score': .99}])
            self.assertEqual(vars(row), before)

    def test_score_excludes_overlay_and_remains_pending(self):
        row = self.row()
        self.apply(row, [{'text': 'mainn', 'score': .99}, {'text': 'N146092', 'score': .6}])
        self.assertEqual((row.plate, row.plate_key, row.plate_score, row.review_state),
                         ('N146092', 'N146092', .6, 'pending'))

    def test_no_candidate_or_conflict_never_confirms(self):
        for texts in ([], ['mainn'], ['N146092', 'O255017'], ['ب١٢٣٤٥٦'], ['12345'], ['AB12CDE']):
            row = self.row()
            self.apply(row, [{'text': text, 'score': .99} for text in texts])
            self.assertEqual((row.plate, row.plate_key, row.plate_score, row.review_state),
                             (None, None, None, 'pending' if texts else 'unreadable'))

    def test_numeric_suggestion_remains_pending_and_preserves_decisions(self):
        import copy
        lines = [{'text': 'الجيش', 'score': .99}, {'text': '١٢٣٤٥٦', 'score': .7}]
        original = copy.deepcopy(lines)
        row = self.row()
        self.apply(row, lines)
        self.assertEqual((row.plate, row.plate_key, row.plate_score, row.review_state),
                         ('123456', '123456', .7, 'pending'))
        self.assertEqual(lines, original)
        for state in ('confirmed', 'rejected', 'unreadable'):
            row = self.row(state)
            before = vars(row).copy()
            self.apply(row, lines)
            self.assertEqual(vars(row), before)

    def test_other_country_keeps_existing_behavior(self):
        row = self.row()
        self.apply(row, [{'text': 'AB12 CDE', 'score': .8}], 'GB')
        self.assertEqual((row.plate, row.plate_key, row.review_state),
                         ('AB12 CDE', 'AB12CDE', 'pending'))


class FallbackPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('policy', Path(__file__).resolve().parents[1] / 'scripts/benchmark_plate_policy.py')
        cls.policy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.policy)

    def test_padding_recovers_candidate(self):
        source, result = self.policy.select([], [{'text': 'N 146092'}])
        self.assertEqual((source, result['plate']), ('pad16', 'N146092'))

    def test_format_matching_error_is_not_fixed_by_fallback(self):
        source, result = self.policy.select([{'text': 'E 4609'}], [{'text': 'N146092'}])
        self.assertEqual((source, result['plate']), ('original', 'E4609'))

    def test_original_conflict_is_not_hidden(self):
        source, result = self.policy.select([{'text': 'N146092'}, {'text': 'O255017'}], [{'text': 'N146092'}])
        self.assertEqual((source, result['status'], result['plate']), ('original', 'ambiguous', None))

    def test_padding_conflict_stays_unresolved(self):
        source, result = self.policy.select([], [{'text': 'N146092'}, {'text': 'O255017'}])
        self.assertEqual((source, result['status'], result['plate']), ('pad16', 'ambiguous', None))

    def test_input_evidence_is_unchanged(self):
        import copy
        original = [{'text': 'mainn', 'score': .99}]
        padded = [{'text': 'N 146092', 'score': .8}]
        before = copy.deepcopy([original, padded])
        self.policy.select(original, padded)
        self.assertEqual([original, padded], before)


if __name__ == '__main__':
    unittest.main()
