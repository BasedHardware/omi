"""Hermetic regression tests for the Notion linking-state store across a rolling deploy.

The state-token helper rename moved the record's Redis key prefix from
``notion_oauth_state:`` to ``notion_state_token:``, and a Notion redirect can
arrive at either revision while a rolling deploy overlaps them, so both
directions must stay redeemable: a record issued by the previous release must
be redeemed by this build, and a record issued by this build must be redeemed
by the previous release. The store therefore keeps writing the one prefix both
releases consume (``notion_oauth_state:``, the previous release's prefix),
while consume keeps an atomic fallback GETDEL of the transitional
``notion_state_token:`` prefix the deployed build still writes; that prefix is
read-only here, and a later PR removes it once no serving revision writes it.

Redemption stays single-use: each token exists under exactly one prefix, both
reads are atomic GETDELs, and the record self-expires with its own TTL.

Stubs `redis` and `models` in sys.modules so the test runs without the real
Redis server or the omi_plugin_sdk package (same pattern as
test_db_transcript_segments.py).
"""

import importlib
import os
import sys
import types
import unittest


WRITE_PREFIX = 'notion_oauth_state:'
TRANSITIONAL_PREFIX = 'notion_state_token:'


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

    def test_consumes_record_written_by_deployed_build_under_transitional_prefix(self):
        store = {f'{TRANSITIONAL_PREFIX}tok-1': b'record-1'}
        self.db.r = FakeRedis(store)
        self.assertEqual(self.db.consume_notion_state_token('tok-1'), 'record-1')
        self.assertEqual(self.db.r.getdel_calls, [f'{TRANSITIONAL_PREFIX}tok-1'])

    def test_redeems_record_issued_by_previous_release_under_write_prefix(self):
        store = {f'{WRITE_PREFIX}tok-2': b'record-2'}
        self.db.r = FakeRedis(store)
        self.assertEqual(self.db.consume_notion_state_token('tok-2'), 'record-2')
        self.assertEqual(
            self.db.r.getdel_calls,
            [f'{TRANSITIONAL_PREFIX}tok-2', f'{WRITE_PREFIX}tok-2'],
        )

    def test_redemption_is_single_use_across_the_fallback(self):
        store = {f'{WRITE_PREFIX}tok-3': b'record-3'}
        self.db.r = FakeRedis(store)
        self.assertEqual(self.db.consume_notion_state_token('tok-3'), 'record-3')
        self.assertIsNone(self.db.consume_notion_state_token('tok-3'))
        self.assertEqual(len(self.db.r.getdel_calls), 4)

    def test_unknown_state_still_returns_none(self):
        self.db.r = FakeRedis()
        self.assertIsNone(self.db.consume_notion_state_token('never-issued'))

    def test_record_written_by_this_helper_is_redeemed_by_previous_release_exactly_once(self):
        self.db.r = FakeRedis()
        self.db.store_notion_state_token('tok-5', 'record-5', 600)

        # Exactly one key per token, under the prefix both releases consume.
        self.assertEqual(list(self.db.r.store), [f'{WRITE_PREFIX}tok-5'])

        # The previous release's consume only GETDELs its native prefix; the
        # record must redeem exactly once there.
        def previous_release_consume(state):
            return self.db.r.getdel(f'{WRITE_PREFIX}{state}')

        self.assertEqual(previous_release_consume('tok-5'), b'record-5')
        self.assertIsNone(previous_release_consume('tok-5'))


if __name__ == '__main__':
    unittest.main()
