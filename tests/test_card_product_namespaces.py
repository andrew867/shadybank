import sys
import json
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from card_product_namespaces import PRODUCT_PREFIX_RANGES, product_for_selector


class CardProductNamespaceTests(unittest.TestCase):
    def test_versioned_manifest_matches_runtime_catalogue(self):
        manifest = json.loads((Path(__file__).resolve().parents[1] / 'docs/card-product-namespaces.v1.json').read_text())
        self.assertEqual(manifest['schema_version'], 1)
        self.assertEqual(manifest['selector_digits'], 6)
        self.assertFalse(manifest['external_registration_verified'])
        self.assertEqual(tuple((p['product_type'], p['first'], p['last']) for p in manifest['products']), PRODUCT_PREFIX_RANGES)

    def test_all_selected_six_digit_selectors_and_boundaries(self):
        observed = {}
        for product, first, last in PRODUCT_PREFIX_RANGES:
            for number in range(int(first), int(last) + 1):
                selector = str(number)
                self.assertNotIn(selector, observed)
                self.assertEqual(product_for_selector(selector), product)
                observed[selector] = product
        self.assertEqual(len(observed), 30)
        self.assertEqual(product_for_selector('696900'), 'magnetic')
        self.assertEqual(product_for_selector('696909'), 'magnetic')
        self.assertEqual(product_for_selector('696910'), 'stored_value')
        self.assertEqual(product_for_selector('696919'), 'stored_value')
        self.assertEqual(product_for_selector('696920'), 'contact_application')
        self.assertEqual(product_for_selector('696929'), 'contact_application')
        self.assertIsNone(product_for_selector('696899'))
        self.assertIsNone(product_for_selector('696930'))

    def test_only_exact_six_digit_ascii_selectors_are_accepted(self):
        for invalid in ('6969', '6969000', ' 696900', '6969xx', '６９６９００', None, 696900):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                product_for_selector(invalid)
