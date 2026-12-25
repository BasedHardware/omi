"""Synthetic boundaries and verbatim historical regression excerpts."""

import json
import unittest
from pathlib import Path

import check_revocable_cache_contract as guard


class CacheTests(unittest.TestCase):
    def test_strict_cached_vocabulary(self):
        source = 'def load():\n v = user_vocabulary(uid{strict})\n alias = entry(v.terms())\n set_generic_cache(key, alias, 900)'
        self.assertTrue(guard.findings(source.format(strict=''), guard.PATHS[0]))
        self.assertFalse(guard.findings(source.format(strict=', strict=True'), guard.PATHS[0]))
        self.assertTrue(guard.findings(source.format(strict=', strict=False'), guard.PATHS[0]))

    def test_uncached_vocabulary(self):
        self.assertFalse(guard.findings('def f():\n return user_vocabulary(uid)', guard.PATHS[0]))

    def test_generation_key_required(self):
        source = "def f():\n generation = read_people_generation(db, uid)\n key = f'people:{uid}:{generation}'\n set_generic_cache(key, rows, 60)"
        self.assertFalse(guard.findings(source, guard.PATHS[1]))
        self.assertTrue(guard.findings(source.replace(':{generation}', ''), guard.PATHS[1]))

    def test_legal_hold_ttl(self):
        source = (
            'def f(state):\n if clock() - state.legal_read_at < CLEANUP_LEGAL_HOLDS_SECONDS:\n  return state.legal_held'
        )
        self.assertTrue(guard.findings(source, guard.PATHS[2]))
        self.assertFalse(
            guard.findings('def f(state):\n state.legal_held = read()\n return state.legal_held', guard.PATHS[2])
        )

    def test_historical_bad_code(self):
        rows = json.loads(Path(__file__).with_name('fixtures_python_ci_guards.json').read_text())
        for row in rows:
            if row['guard'] == 'cache':
                with self.subTest(ref=row['ref']):
                    self.assertTrue(guard.findings(row['source'], row['path']))


if __name__ == '__main__':
    unittest.main()
