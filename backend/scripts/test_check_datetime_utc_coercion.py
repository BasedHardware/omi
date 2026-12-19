"""UTC boundary regression tests, without importing backend runtime modules."""

import json
import unittest
from pathlib import Path

import check_datetime_utc_coercion as guard


class DatetimeTests(unittest.TestCase):
    def test_subtraction(self):
        source = 'def age(value: datetime):\n return datetime.now(timezone.utc) - value'
        self.assertTrue(guard.findings(source, 'test.py'))
        for value in ('value.replace(tzinfo=timezone.utc)', 'value.astimezone(timezone.utc)', 'utc(value)'):
            self.assertFalse(guard.findings(source.replace(' - value', ' - ' + value), 'test.py'))

    def test_alias_and_coercion(self):
        source = 'def age(value: datetime):\n alias = value\n now = datetime.now(timezone.utc)\n return now - alias'
        self.assertTrue(guard.findings(source, 'test.py'))
        self.assertFalse(guard.findings(source.replace('alias = value', 'alias = utc(value)'), 'test.py'))

    def test_unrelated_normalization_not_enough(self):
        self.assertTrue(
            guard.findings(
                'def age(value: datetime):\n other = utc(other)\n return datetime.now(timezone.utc) - value', 'test.py'
            )
        )

    def test_day_boundary(self):
        source = 'def _day(value):\n return value.strftime("%Y%m%d")\ndef record(now: datetime):\n return _day(now or datetime.now(timezone.utc))'
        self.assertTrue(guard.findings(source, 'test.py'))
        self.assertFalse(
            guard.findings(source.replace('value.strftime', 'value.astimezone(timezone.utc).strftime'), 'test.py')
        )

    def test_non_datetime(self):
        self.assertFalse(guard.findings('def age(value: int):\n return datetime.now(timezone.utc) - value', 'test.py'))

    def test_stale_and_exact_baseline(self):
        key = ('x.py', 'age', 'now - value')
        self.assertFalse(guard.violations({key}, {key}))
        self.assertTrue(guard.violations(set(), {key}))
        self.assertTrue(guard.violations({key, ('y.py', 'age', 'now - value')}, {key}))

    def test_historical_bad_code(self):
        rows = json.loads(Path(__file__).with_name('fixtures_python_ci_guards.json').read_text())
        for row in rows:
            if row['guard'] == 'datetime':
                with self.subTest(ref=row['ref']):
                    self.assertTrue(guard.findings(row['source'], row['path']))


if __name__ == '__main__':
    unittest.main()
