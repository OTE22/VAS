import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('corrections', Path(__file__).resolve().parents[1] / 'scripts/benchmark_plate_corrections.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CorrectionTests(unittest.TestCase):
    def parse(self, *texts):
        return module.suggest([{'text': text} for text in texts])

    def test_prefix_suggestion_requires_confirmation(self):
        result = self.parse('6 123456')
        self.assertEqual(result['suggestion'], 'G123456')
        self.assertTrue(result['requires_confirmation'])
        self.assertEqual(result['raw_text'], '6 123456')

    def test_numeric_plate_not_corrected(self):
        for text in ('612345', '٦١٢٣٤٥', '6 12345'):
            self.assertEqual(self.parse(text)['suggestion'], '612345')
        self.assertIsNone(self.parse('6123456')['suggestion'])

    def test_merge_prefix_lines(self):
        self.assertEqual(self.parse('G', '123456')['suggestion'], 'G123456')
        self.assertEqual(self.parse('6', '123456')['suggestion'], 'G123456')
        self.assertIsNone(self.parse('123', '456')['suggestion'])

    def test_preserve_unfamiliar_and_multiple_plates(self):
        for texts in [('AB 123 CD',), ('48-1234',), ('ÅB 12345',), ('A8 12345',), ('G1234', 'B5678'), ('123-456',), ('',)]:
            result = self.parse(*texts)
            self.assertIsNone(result['suggestion'])
            self.assertEqual(result['raw_text'], '\n'.join(texts))


if __name__ == '__main__':
    unittest.main()
