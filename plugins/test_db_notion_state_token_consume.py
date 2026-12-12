"""Hermetic regression tests for consume_notion_state_token deploy-window compatibility.

The state-token helper rename moved the record's Redis key prefix from
``notion_oauth_state:`` to ``notion_state_token:``. A linking attempt issued by
the previous release stores its record under the retired prefix, and the new
build's consume must still redeem it exactly once — otherwise the callback
rejects a legitimately issued state during a rolling deploy.

Consume stays single-use: each token exists under exactly one prefix, both
reads are atomic GETDELs, and the retired prefix is never written.

Stubs `redis` and `models` in sys.modules so the test runs without the real
Redis server or the omi_plugin_sdk package (same pattern as
test_db_transcript_segments.py).
"""

import importlib
import os
import sys
import types
import unittest


CURRENT_PREFIX = 'notion_state_token:'
RETIRED_PREFIX = 'notion_oauth_state:'


class FakeRedis:
    def __init__(self, store=None):
        self.store = store if store is not None else {}
        self.getdel_calls = []

    def getdel(self, key):
        self.getdel_calls.append(key)
        return self.store.pop(key, None)

    def setex(self, key, ttl, value):
        self.store[key] = value.encode('utf-8') if isinstance(value, str) else value


def load_db_module():
    fake_models = types.ModuleType('models')
    fake_models.TranscriptSegment = type('TranscriptSegment', (), {})
    sys.modules['models'] = fake_models

    fake_redis_module = types.ModuleType('redis')
    fake_redis_module.Redis = lambda **kwargs: FakeRedis()
    fake_redis_module.exceptions = types.ModuleType('redis.exceptions')
    fake_redis_module.exceptions.RedisError = type('RedisError', (Exception,), {})
    sys.modules['redis'] = fake_redis_module

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.modules.pop('db', None)
    return importlib.import_module('db')


class ConsumeStateTokenTest(unittest.TestCase):
    def setUp(self):
        self.db = load_db_module()

    def test_consumes_record_under_current_prefix_without_touching_retired_key(self):
        store = {f'{CURRENT_PREFIX}tok-1': b'record-1'}
        self.db.r = FakeRedis(store)
        self.assertEqual(self.db.consume_notion_state_token('tok-1'), 'record-1')
        self.assertEqual(self.db.r.getdel_calls, [f'{CURRENT_PREFIX}tok-1'])

    def test_redeems_record_issued_by_previous_release_under_retired_prefix(self):
        store = {f'{RETIRED_PREFIX}tok-2': b'record-2'}
        self.db.r = FakeRedis(store)
        self.assertEqual(self.db.consume_notion_state_token('tok-2'), 'record-2')
        self.assertEqual(
            self.db.r.getdel_calls,
            [f'{CURRENT_PREFIX}tok-2', f'{RETIRED_PREFIX}tok-2'],
        )

    def test_redemption_is_single_use_across_the_fallback(self):
        store = {f'{RETIRED_PREFIX}tok-3': b'record-3'}
        self.db.r = FakeRedis(store)
        self.assertEqual(self.db.consume_notion_state_token('tok-3'), 'record-3')
        self.assertIsNone(self.db.consume_notion_state_token('tok-3'))
        self.assertEqual(len(self.db.r.getdel_calls), 4)

    def test_unknown_state_still_returns_none(self):
        self.db.r = FakeRedis()
        self.assertIsNone(self.db.consume_notion_state_token('never-issued'))


if __name__ == '__main__':
    unittest.main()
