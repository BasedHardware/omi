"""Regression tests for recursive, shrinking route-body baseline."""

import json
import tempfile
import unittest
from pathlib import Path

import check_no_data_dict_bodies as guard


class BodyTests(unittest.TestCase):
    def scan(self, source, baseline=(), filename='route.py'):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = root / filename
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(source)
            return guard.violations(root, baseline)

    def test_new_body(self):
        for annotation in ('dict', 'Dict', 'dict[str, str]', 'Dict[str, str]'):
            with self.subTest(annotation=annotation):
                self.assertTrue(self.scan(f'@router.post("/")\ndef route(*, data: {annotation}): pass'))

    def test_qualified_dictionary(self):
        for annotation in ('typing.Dict[str, Any]', 'typing.Dict', 'builtins.dict[str, Any]'):
            with self.subTest(annotation=annotation):
                self.assertTrue(self.scan(f'@router.post("/")\ndef route(data: {annotation}): pass'))

    def test_model_and_nonroute(self):
        self.assertFalse(self.scan('@router.post("/")\ndef route(data: Request): pass\ndef helper(data: dict): pass'))

    def test_baseline_and_stale(self):
        baseline = {('route.py', 'route')}
        self.assertFalse(self.scan('@router.post("/")\ndef route(data: dict): pass', baseline))
        self.assertIn('stale', self.scan('def route(data: Request): pass', baseline)[0])

    def test_subpackage(self):
        self.assertIn(
            'nested/route.py',
            self.scan('@router.post("/")\nasync def route(data: dict): pass', filename='nested/route.py')[0],
        )

    def test_historical_bad_code(self):
        rows = json.loads(Path(__file__).with_name('fixtures_python_ci_guards.json').read_text())
        for row in rows:
            if row['guard'] == 'body':
                self.assertTrue(self.scan(row['source']))

    def test_parse_error(self):
        with self.assertRaises(SyntaxError):
            self.scan('def broken(')


if __name__ == '__main__':
    unittest.main()
