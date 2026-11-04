"""Decision policy tests; actual OCR quality is measured by the separate GPU replay."""
import importlib.util
from pathlib import Path
import unittest
ROOT = Path(__file__).resolve().parents[1]
def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module
experiment = load(ROOT/'scripts/benchmark_plate_languages.py')
parser = load(ROOT/'backend/vehicles/plate_parser.py')

def decide(ar, en):
    return experiment.combine({p:{'lines':[{'text':t,'score':.99}] if t else []} for p,t in [('ar',ar),('en',en)]},parser.parse_plate_lines)

class CombinedPolicyTests(unittest.TestCase):
    def test_equivalent_digits(self):
        self.assertEqual(decide('١٢٣٤٥٦','123456')['suggestion'],'123456')
    def test_conflicts_never_choose_by_score(self):
        self.assertEqual(decide('١٢٣٤٥٦','123458')['status'],'conflicting_readings')
        self.assertIsNone(decide('١٢٣٤٥٦','123458')['suggestion'])
    def test_rare_plate_is_not_no_text(self):
        self.assertEqual(decide('', 'AB 123 CD')['status'],'unfamiliar_format_needs_review')
    def test_blank(self):
        self.assertEqual(decide('','')['status'],'no_text')
    def test_no_automatic_confirmation(self):
        for ar,en in [('١٢٣٤٥٦','123456'),('','G 123444'),('','AB-1234'),('','')]:
            self.assertTrue(decide(ar,en)['review_required'])

if __name__=='__main__': unittest.main()
