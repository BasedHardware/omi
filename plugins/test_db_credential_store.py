"""Hermetic tests for the plugins credential store (Redis -> Firestore, SCA-8460).

Runs with a bare python3: `redis` and `models` are stubbed when missing, and
Firestore is an in-memory fake with versioned documents and retrying
transactions, so no test can reach a real Redis or Firestore.
"""

import importlib
import importlib.util
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import redis  # noqa: F401
except ImportError:
    _redis = types.ModuleType('redis')
    _redis.Redis = mock.MagicMock
    _redis.exceptions = types.ModuleType('redis.exceptions')
    _redis.exceptions.RedisError = type('RedisError', (Exception,), {})
    _redis.WatchError = type('WatchError', (_redis.exceptions.RedisError,), {})
    sys.modules['redis'] = _redis
    sys.modules['redis.exceptions'] = _redis.exceptions

try:
    import models  # noqa: F401
except Exception:
    _models = types.ModuleType('models')
    _models.TranscriptSegment = object
    sys.modules['models'] = _models

import redis  # noqa: E402

with mock.patch('redis.Redis'):
    sys.modules.pop('db', None)
    db = importlib.import_module('db')

RedisError = redis.exceptions.RedisError


def _has_firestore() -> bool:
    try:
        return importlib.util.find_spec('google.cloud.firestore') is not None
    except ModuleNotFoundError:
        return False


HAS_FIRESTORE = _has_firestore()
UID = 'user-1'


# ---------------------------------------------------------------- fakes


class FakeRedis:
    """Bytes-valued dict Redis with the calls plugins/db.py makes."""

    def __init__(self):
        self.store = {}
        self.calls = []
        self.fail = False

    def _call(self, name):
        self.calls.append(name)
        if self.fail:
            raise redis.exceptions.RedisError('redis down')

    @staticmethod
    def _b(value):
        return value if isinstance(value, bytes) else str(value).encode()

    def get(self, key):
        self._call('get')
        value = self.store.get(key)
        return value if isinstance(value, bytes) else None

    def mget(self, *keys):
        self._call('mget')
        return [self.store.get(k) if isinstance(self.store.get(k), bytes) else None for k in keys]

    def set(self, key, value):
        self._call('set')
        self.store[key] = self._b(value)

    def mset(self, mapping):
        self._call('mset')
        for key, value in mapping.items():
            self.store[key] = self._b(value)

    def smembers(self, key):
        self._call('smembers')
        return set(self.store.get(key) or set())

    def sadd(self, key, member):
        self._call('sadd')
        self.store.setdefault(key, set()).add(self._b(member))

    def srem(self, key, member):
        self._call('srem')
        self.store.get(key, set()).discard(self._b(member))

    def pipeline(self):
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, fake):
        self.fake = fake

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def watch(self, *keys):
        pass

    def mget(self, *keys):
        return self.fake.mget(*keys)

    def multi(self):
        pass

    def mset(self, mapping):
        self.pending = mapping

    def execute(self):
        self.fake.mset(self.pending)


class FakeSnapshot:
    def __init__(self, data):
        self._data = None if data is None else dict(data)
        self.exists = data is not None

    def to_dict(self):
        return None if self._data is None else dict(self._data)


class FakeTransaction:
    def __init__(self, firestore):
        self.firestore = firestore
        self.reads = {}
        self.writes = {}

    def set(self, ref, data):
        self.writes[ref.uid] = dict(data)


class FakeDocRef:
    def __init__(self, firestore, uid):
        self.firestore = firestore
        self.uid = uid

    def get(self, transaction=None):
        if self.firestore.fail_reads:
            raise RuntimeError('firestore read failed')
        version, data = self.firestore.docs.get(self.uid, (0, None))
        if transaction is not None:
            transaction.reads[self.uid] = version
        return FakeSnapshot(data)


class FakeCollection:
    def __init__(self, firestore, name):
        self.firestore = firestore
        assert name == db.CREDENTIAL_COLLECTION

    def document(self, uid):
        return FakeDocRef(self.firestore, uid)


class FakeFirestore:
    """Optimistic transactions: a commit retries `fn` if a document it read changed."""

    def __init__(self):
        self.docs = {}  # uid -> (version, data)
        self.fail_reads = False
        self.fail_commits = False
        self.before_commit = []  # one-shot hooks simulating concurrent writers
        self.attempts = 0

    def collection(self, name):
        return FakeCollection(self, name)

    def put(self, uid, data):
        version, _ = self.docs.get(uid, (0, None))
        self.docs[uid] = (version + 1, dict(data))

    def data(self, uid):
        return self.docs.get(uid, (0, None))[1]

    def run(self, client, fn):
        assert client is self
        for _ in range(5):
            self.attempts += 1
            transaction = FakeTransaction(self)
            result = fn(transaction)
            if self.before_commit:
                self.before_commit.pop(0)()
            if any(self.docs.get(uid, (0, None))[0] != v for uid, v in transaction.reads.items()):
                continue
            if self.fail_commits:
                raise RuntimeError('firestore commit failed')
            for uid, data in transaction.writes.items():
                self.put(uid, data)
            return result
        raise RuntimeError('transaction contention')


class StoreTestCase(unittest.TestCase):
    mode = 'dual'

    def setUp(self):
        self.redis = FakeRedis()
        self.fs = FakeFirestore()
        env = mock.patch.dict(os.environ, {'PLUGIN_CREDENTIAL_STORE': self.mode})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('PLUGIN_CREDENTIAL_STORE_EPOCH', None)
        for name, value in (('r', self.redis), ('_get_firestore', lambda: self.fs), ('_run_transaction', self.fs.run)):
            patcher = mock.patch.object(db, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def seed_redis(self):
        self.redis.store.update(
            {
                f'notion_crm_api_key:{UID}': b'notion-key',
                f'notion_database_id:{UID}': b'notion-db',
                f'zapier_user_status:{UID}': b'enabled',
                f'zapier_connection_id:{UID}': b'slot-1',
                f'zapier_subscribes:{UID}': {b'https://hooks.zapier.com/a', b'https://hooks.zapier.com/b'},
                f'multion_user_id:{UID}': b'multion-1',
            }
        )


# ---------------------------------------------------------------- tests


class RedisModeTests(StoreTestCase):
    mode = 'redis'

    def setUp(self):
        super().setUp()
        self.fs.fail_reads = self.fs.fail_commits = True  # any Firestore use would fail loudly

    def test_kill_switch_is_the_legacy_redis_path(self):
        self.seed_redis()
        self.assertEqual(db.get_notion_crm_api_key(UID), 'notion-key')
        self.assertEqual(db.get_zapier_connection(UID), (b'enabled', b'slot-1'))
        self.assertEqual(db.get_zapier_subscribes(UID), {b'https://hooks.zapier.com/a', b'https://hooks.zapier.com/b'})
        db.store_multion_user_id(UID, 'multion-2')
        self.assertEqual(db.get_multion_user_id(UID), 'multion-2')
        self.assertTrue(db.store_zapier_connection(UID, 'disabled', 'slot-2', (b'enabled', b'slot-1')))
        self.assertFalse(db.store_zapier_connection(UID, 'enabled', 'slot-3', (b'enabled', b'slot-1')))
        self.assertEqual(self.fs.docs, {})
        self.assertEqual(self.fs.attempts, 0)

    def test_unknown_mode_falls_back_to_redis(self):
        with mock.patch.dict(os.environ, {'PLUGIN_CREDENTIAL_STORE': 'bogus'}):
            self.assertEqual(db._store_mode(), 'redis')


class DualMigrationTests(StoreTestCase):
    def test_first_read_copies_every_redis_credential_once(self):
        self.seed_redis()
        self.assertEqual(db.get_notion_crm_api_key(UID), 'notion-key')
        doc = self.fs.data(UID)
        self.assertEqual(doc['notion_database_id'], 'notion-db')
        self.assertEqual(doc['zapier_user_status'], 'enabled')
        self.assertEqual(doc['zapier_connection_id'], 'slot-1')
        self.assertEqual(doc['zapier_subscribes'], ['https://hooks.zapier.com/a', 'https://hooks.zapier.com/b'])
        self.assertEqual(doc['multion_user_id'], 'multion-1')
        self.assertEqual(doc[db.EPOCH_FIELD], 1)
        # No Redis deletion in this migration.
        self.assertEqual(self.redis.store[f'notion_crm_api_key:{UID}'], b'notion-key')

        self.redis.calls.clear()
        self.assertEqual(db.get_notion_database_id(UID), 'notion-db')
        self.assertEqual(db.get_zapier_connection(UID), (b'enabled', b'slot-1'))
        self.assertEqual(db.get_zapier_user_status(UID), 'enabled')
        self.assertEqual(db.get_zapier_subscribes(UID), {'https://hooks.zapier.com/a', 'https://hooks.zapier.com/b'})
        self.assertEqual(db.get_multion_user_id(UID), 'multion-1')
        self.assertEqual(self.redis.calls, [], 'a migrated user must not read Redis again')

    def test_user_without_credentials_is_marked_and_not_rechecked(self):
        self.assertIsNone(db.get_notion_crm_api_key(UID))
        self.assertEqual(self.fs.data(UID), {db.EPOCH_FIELD: 1, 'updated_at': self.fs.data(UID)['updated_at']})
        self.redis.calls.clear()
        self.assertIsNone(db.get_zapier_user_status(UID))
        self.assertEqual(db.get_zapier_connection(UID), (None, None))
        self.assertEqual(self.redis.calls, [])

    def test_redis_flush_after_migration_loses_nothing(self):
        self.seed_redis()
        db.get_zapier_user_status(UID)
        self.redis.store.clear()
        self.assertEqual(db.get_notion_crm_api_key(UID), 'notion-key')
        self.assertEqual(db.get_zapier_connection(UID), (b'enabled', b'slot-1'))

    def test_firestore_read_error_falls_back_to_redis(self):
        self.seed_redis()
        self.fs.fail_reads = True
        with mock.patch('builtins.print') as log:
            self.assertEqual(db.get_notion_crm_api_key(UID), 'notion-key')
            self.assertEqual(db.get_multion_user_id(UID), 'multion-1')
            self.assertEqual(len(db.get_zapier_subscribes(UID)), 2)
        self.assertIn('event=fallback_read', log.call_args_list[0].args[0])
        self.assertNotIn(UID, str(log.call_args_list))

    def test_zapier_authorization_reads_fail_closed_on_firestore_error(self):
        # A revoke committed to Firestore whose Redis mirror failed must not be
        # undone by a later Firestore read error falling back to stale Redis.
        self.redis.store[f'zapier_user_status:{UID}'] = b'enabled'
        self.redis.store[f'zapier_connection_id:{UID}'] = b'old-slot'
        self.fs.put(UID, {'zapier_user_status': 'disabled', 'zapier_connection_id': 'revoked', db.EPOCH_FIELD: 1})
        self.fs.fail_reads = True
        with mock.patch('builtins.print') as log:
            with self.assertRaises(db.CredentialStoreUnavailable) as caught:
                db.get_zapier_connection(UID)
            self.assertIsInstance(caught.exception, RedisError, 'security.connection_slot maps RedisError to 503')
            with self.assertRaises(db.CredentialStoreUnavailable):
                db.get_zapier_user_status(UID)
        self.assertIn('event=read_error', log.call_args_list[0].args[0])

    def test_firestore_commit_error_on_migration_falls_back_to_redis(self):
        self.seed_redis()
        self.fs.fail_commits = True
        with mock.patch('builtins.print'):
            self.assertEqual(db.get_multion_user_id(UID), 'multion-1')

    def test_redis_outage_during_migration_raises_redis_error(self):
        self.redis.fail = True
        with self.assertRaises(RedisError):
            db.get_zapier_user_status(UID)

    def test_epoch_bump_recopies_present_redis_values_and_keeps_the_rest(self):
        self.seed_redis()
        db.get_zapier_user_status(UID)
        # Kill-switch window: Redis-only writes change some values, one key vanished.
        self.redis.store[f'zapier_user_status:{UID}'] = b'disabled'
        self.redis.store[f'zapier_subscribes:{UID}'] = {b'https://hooks.zapier.com/c'}
        del self.redis.store[f'notion_crm_api_key:{UID}']
        self.assertEqual(db.get_zapier_user_status(UID), 'enabled', 'same epoch: Firestore stays authoritative')
        with mock.patch.dict(os.environ, {'PLUGIN_CREDENTIAL_STORE_EPOCH': '2'}):
            self.assertEqual(db.get_zapier_user_status(UID), 'disabled')
            self.assertEqual(db.get_zapier_subscribes(UID), {'https://hooks.zapier.com/c'})
            self.assertEqual(db.get_notion_crm_api_key(UID), 'notion-key', 'a missing Redis key never clears Firestore')
            self.assertEqual(self.fs.data(UID)[db.EPOCH_FIELD], 2)

    def test_epoch_bump_with_empty_redis_keeps_subscriptions(self):
        self.seed_redis()
        db.get_zapier_subscribes(UID)
        self.redis.store.clear()
        with mock.patch.dict(os.environ, {'PLUGIN_CREDENTIAL_STORE_EPOCH': '2'}):
            self.assertEqual(len(db.get_zapier_subscribes(UID)), 2)

    def test_epoch_bump_after_last_unsubscribe_in_redis_mode_clears_hooks(self):
        self.seed_redis()
        db.get_zapier_subscribes(UID)
        # Kill-switch window: SREM of the last hook deletes the Redis key.
        del self.redis.store[f'zapier_subscribes:{UID}']
        with mock.patch.dict(os.environ, {'PLUGIN_CREDENTIAL_STORE_EPOCH': '2'}):
            self.assertEqual(db.get_zapier_subscribes(UID), set())
        self.assertEqual(self.fs.data(UID)['zapier_subscribes'], [])

    def test_invalid_epoch_uses_one(self):
        with mock.patch.dict(os.environ, {'PLUGIN_CREDENTIAL_STORE_EPOCH': 'x'}), mock.patch('builtins.print'):
            self.assertEqual(db._store_epoch(), 1)

    def test_migrate_user_credentials_writes_once(self):
        self.seed_redis()
        self.assertTrue(db.migrate_user_credentials(UID))
        self.assertFalse(db.migrate_user_credentials(UID))
        self.assertEqual(self.fs.data(UID)['multion_user_id'], 'multion-1')

    def test_migrate_user_credentials_wraps_firestore_errors(self):
        self.fs.fail_commits = True
        with self.assertRaises(db.CredentialStoreUnavailable):
            db.migrate_user_credentials(UID)


class DualWriteTests(StoreTestCase):
    def test_scalar_writes_land_in_firestore_then_redis(self):
        db.store_notion_crm_api_key(UID, 'k2')
        db.store_notion_database_id(UID, 'd2')
        db.store_multion_user_id(UID, 'm2')
        doc = self.fs.data(UID)
        self.assertEqual((doc['notion_crm_api_key'], doc['notion_database_id'], doc['multion_user_id']), ('k2', 'd2', 'm2'))
        self.assertEqual(self.redis.store[f'notion_crm_api_key:{UID}'], b'k2')
        self.assertEqual(self.redis.store[f'notion_database_id:{UID}'], b'd2')
        self.assertEqual(self.redis.store[f'multion_user_id:{UID}'], b'm2')
        self.assertEqual(db.get_notion_crm_api_key(UID), 'k2')

    def test_write_migrates_other_redis_values_in_the_same_transaction(self):
        self.seed_redis()
        db.store_notion_crm_api_key(UID, 'k2')
        doc = self.fs.data(UID)
        self.assertEqual(doc['notion_crm_api_key'], 'k2')
        self.assertEqual(doc['zapier_connection_id'], 'slot-1')
        self.assertEqual(doc[db.EPOCH_FIELD], 1)

    def test_firestore_write_failure_fails_closed_and_leaves_redis(self):
        self.seed_redis()
        self.fs.fail_commits = True
        with mock.patch('builtins.print') as log, self.assertRaises(db.CredentialStoreUnavailable) as caught:
            db.store_notion_crm_api_key(UID, 'k2')
        self.assertIsInstance(caught.exception, RedisError, 'zapier maps RedisError to 503')
        self.assertIn('event=write_error', log.call_args.args[0])
        self.assertEqual(self.redis.store[f'notion_crm_api_key:{UID}'], b'notion-key')

    def test_redis_mirror_failure_fails_the_write_after_firestore_commits(self):
        original = self.redis.set

        def broken_set(key, value):
            raise redis.exceptions.RedisError('mirror down')

        self.redis.set = broken_set
        with self.assertRaises(RedisError):
            db.store_multion_user_id(UID, 'm2')
        self.assertEqual(self.fs.data(UID)['multion_user_id'], 'm2')
        self.redis.set = original

    def test_subscriptions_add_remove_dedupe(self):
        self.seed_redis()
        db.store_zapier_subscribes(UID, 'https://hooks.zapier.com/a')
        db.store_zapier_subscribes(UID, 'https://hooks.zapier.com/c')
        db.remove_zapier_subscribes(UID, 'https://hooks.zapier.com/b')
        expected = {'https://hooks.zapier.com/a', 'https://hooks.zapier.com/c'}
        self.assertEqual(set(self.fs.data(UID)['zapier_subscribes']), expected)
        self.assertEqual(len(self.fs.data(UID)['zapier_subscribes']), 2)
        self.assertEqual(self.redis.store[f'zapier_subscribes:{UID}'], {s.encode() for s in expected})
        self.assertEqual(db.get_zapier_subscribes(UID), expected)

    def test_remove_before_migration_keeps_other_redis_members(self):
        self.seed_redis()
        db.remove_zapier_subscribes(UID, 'https://hooks.zapier.com/a')
        self.assertEqual(self.fs.data(UID)['zapier_subscribes'], ['https://hooks.zapier.com/b'])


class DualZapierConnectionTests(StoreTestCase):
    def test_first_connect_from_empty(self):
        current = db.get_zapier_connection(UID)
        self.assertEqual(current, (None, None))
        self.assertTrue(db.store_zapier_connection(UID, 'enabled', 'slot-1', current))
        self.assertEqual(db.get_zapier_connection(UID), (b'enabled', b'slot-1'))
        self.assertEqual(self.redis.store[f'zapier_connection_id:{UID}'], b'slot-1')

    def test_compare_and_swap_from_migrated_redis_state(self):
        self.seed_redis()
        current = db.get_zapier_connection(UID)
        self.assertTrue(db.store_zapier_connection(UID, 'disabled', 'revoked', current))
        self.assertEqual(db.get_zapier_user_status(UID), 'disabled')
        self.assertEqual(self.redis.store[f'zapier_user_status:{UID}'], b'disabled')
        self.assertFalse(db.store_zapier_connection(UID, 'enabled', 'slot-9', current), 'stale expected tuple')
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))

    def test_expected_tuple_accepts_str_or_bytes(self):
        db.store_zapier_connection(UID, 'enabled', 'slot-1', (None, None))
        self.assertTrue(db.store_zapier_connection(UID, 'disabled', 'r', ('enabled', 'slot-1')))

    def test_concurrent_change_between_read_and_commit_rejects(self):
        current = db.get_zapier_connection(UID)
        self.fs.before_commit.append(
            lambda: self.fs.put(UID, {**self.fs.data(UID), 'zapier_user_status': 'enabled', 'zapier_connection_id': 'other'})
        )
        self.assertFalse(db.store_zapier_connection(UID, 'enabled', 'mine', current))
        self.assertEqual(self.fs.data(UID)['zapier_connection_id'], 'other')
        self.assertNotIn(f'zapier_connection_id:{UID}', self.redis.store, 'rejected swaps never mirror')

    def test_lazy_migration_racing_a_write_cannot_restore_the_old_value(self):
        self.seed_redis()

        # A concurrent dual writer commits a revoke to Firestore before Redis
        # mirrors it; the reader's migration transaction must retry, see the
        # stamped epoch and keep the revoke.
        def writer():
            self.fs.put(
                UID,
                {'zapier_user_status': 'disabled', 'zapier_connection_id': 'revoked', db.EPOCH_FIELD: 1},
            )

        self.fs.before_commit.append(writer)
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))
        self.assertEqual(self.fs.data(UID)['zapier_user_status'], 'disabled')


class FirestoreModeTests(StoreTestCase):
    mode = 'firestore'

    def setUp(self):
        super().setUp()
        self.redis.fail = True  # any Redis use would raise

    def test_firestore_only(self):
        self.assertIsNone(db.get_notion_crm_api_key(UID))
        self.assertEqual(db.get_zapier_connection(UID), (None, None))
        self.assertTrue(db.store_zapier_connection(UID, 'enabled', 'slot-1', (None, None)))
        db.store_zapier_subscribes(UID, 'https://hooks.zapier.com/a')
        db.store_notion_crm_api_key(UID, 'k')
        self.assertEqual(db.get_zapier_subscribes(UID), {'https://hooks.zapier.com/a'})
        self.assertEqual(db.get_notion_crm_api_key(UID), 'k')
        self.assertEqual(self.redis.calls, [])
        self.assertNotIn(db.EPOCH_FIELD, self.fs.data(UID))

    def test_read_error_raises_unavailable(self):
        self.fs.fail_reads = True
        with self.assertRaises(db.CredentialStoreUnavailable):
            db.get_zapier_user_status(UID)


class ClientConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.redis = FakeRedis()
        patcher = mock.patch.object(db, 'r', self.redis)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _reset_client(self):
        for name, value in (('_firestore_client', None), ('_firestore_missing', False)):
            patcher = mock.patch.object(db, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_missing_credentials_degrade_dual_to_redis(self):
        with mock.patch.object(db, '_get_firestore', return_value=None), mock.patch.dict(
            os.environ, {'PLUGIN_CREDENTIAL_STORE': 'dual'}
        ):
            self.redis.store[f'multion_user_id:{UID}'] = b'm'
            self.assertEqual(db.get_multion_user_id(UID), 'm')
            db.store_multion_user_id(UID, 'm2')
            self.assertEqual(self.redis.store[f'multion_user_id:{UID}'], b'm2')

    def test_missing_credentials_fail_firestore_mode(self):
        with mock.patch.object(db, '_get_firestore', return_value=None), mock.patch.dict(
            os.environ, {'PLUGIN_CREDENTIAL_STORE': 'firestore'}
        ):
            with self.assertRaises(db.CredentialStoreUnavailable):
                db.get_multion_user_id(UID)

    @unittest.skipUnless(HAS_FIRESTORE, 'google-cloud-firestore not installed')
    def test_client_without_adc_is_cached_as_missing(self):
        from google.auth.exceptions import DefaultCredentialsError

        self._reset_client()
        with mock.patch('google.auth.default', side_effect=DefaultCredentialsError('no adc')) as adc, mock.patch(
            'google.cloud.firestore.Client'
        ) as client, mock.patch('builtins.print'):
            self.assertIsNone(db._get_firestore())
            self.assertIsNone(db._get_firestore())
        self.assertEqual(adc.call_count, 1)
        client.assert_not_called()

    @unittest.skipUnless(HAS_FIRESTORE, 'google-cloud-firestore not installed')
    def test_transient_client_error_is_not_cached(self):
        self._reset_client()
        with mock.patch('google.auth.default', return_value=('creds', 'dev-project')), mock.patch(
            'google.cloud.firestore.Client', side_effect=[RuntimeError('boom'), 'client']
        ):
            with self.assertRaises(RuntimeError):
                db._get_firestore()
            self.assertEqual(db._get_firestore(), 'client')

    @unittest.skipUnless(HAS_FIRESTORE, 'google-cloud-firestore not installed')
    def test_production_client_targets_the_named_database(self):
        self._reset_client()
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch(
            'google.auth.default', return_value=('creds', 'based-hardware')
        ), mock.patch('google.cloud.firestore.Client', return_value='client') as client:
            os.environ.pop('FIRESTORE_DATABASE_ID', None)
            os.environ.pop('FIRESTORE_EMULATOR_HOST', None)
            self.assertEqual(db._get_firestore(), 'client')
        client.assert_called_once_with(project='based-hardware', credentials='creds', database='omi-uc1')

    def test_database_selection(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('FIRESTORE_DATABASE_ID', None)
            os.environ.pop('FIRESTORE_EMULATOR_HOST', None)
            self.assertEqual(db.firestore_database('based-hardware'), 'omi-uc1')
            self.assertEqual(db.firestore_database('based-hardware-dev'), '(default)')
            self.assertEqual(db.firestore_database(None), '(default)')
            os.environ['FIRESTORE_DATABASE_ID'] = '(default)'
            with self.assertRaises(ValueError):
                db.firestore_database('based-hardware')
            os.environ['FIRESTORE_DATABASE_ID'] = 'omi-uc1'
            self.assertEqual(db.firestore_database('based-hardware'), 'omi-uc1')

    def test_production_database_list_matches_backend_fence(self):
        fence = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'backend', 'utils', 'staging_fence.py')
        if not os.path.exists(fence):
            self.skipTest('backend tree not present')
        import ast

        values = {}
        for node in ast.parse(open(fence).read()).body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                if name == 'PROD_FIRESTORE_PROJECT':
                    values[name] = ast.literal_eval(node.value)
                elif name == 'PROD_NAMED_DATABASES':
                    values[name] = set(ast.literal_eval(node.value.args[0]))
        self.assertEqual(values['PROD_FIRESTORE_PROJECT'], db.PROD_FIRESTORE_PROJECT)
        self.assertEqual(values['PROD_NAMED_DATABASES'], set(db.PROD_FIRESTORE_DATABASES))
        self.assertIn(db.PROD_DEFAULT_DATABASE, db.PROD_FIRESTORE_DATABASES)

    def test_transient_client_error_reads_fall_back_and_writes_fail_closed(self):
        self.redis.store[f'multion_user_id:{UID}'] = b'm'
        with mock.patch.object(db, '_get_firestore', side_effect=RuntimeError('boom')), mock.patch.dict(
            os.environ, {'PLUGIN_CREDENTIAL_STORE': 'dual'}
        ), mock.patch('builtins.print'):
            self.assertEqual(db.get_multion_user_id(UID), 'm')
            with self.assertRaises(db.CredentialStoreUnavailable):
                db.store_multion_user_id(UID, 'm2')
        self.assertEqual(self.redis.store[f'multion_user_id:{UID}'], b'm')


class BackfillScriptTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        scripts = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scripts')
        sys.path.insert(0, scripts)
        self.addCleanup(sys.path.remove, scripts)
        sys.modules.pop('backfill_plugin_credentials', None)
        self.backfill = importlib.import_module('backfill_plugin_credentials')

        def scan_iter(match, count):
            prefix = match[:-1]
            return [k.encode() for k in self.redis.store if k.startswith(prefix)]

        self.redis.scan_iter = scan_iter
        self.seed_redis()
        self.redis.store[b'unrelated:key'.decode()] = b'x'
        self.redis.store['zapier_user_status:user-2'] = b'enabled'

    def test_dry_run_counts_without_writes_or_values(self):
        with mock.patch('builtins.print') as out:
            self.assertEqual(self.backfill.main([]), 0)
        printed = '\n'.join(str(c.args[0]) for c in out.call_args_list)
        self.assertIn('users: 2', printed)
        self.assertIn('keys zapier_user_status: 2', printed)
        self.assertNotIn('notion-key', printed)
        self.assertNotIn(UID, printed)
        self.assertEqual(self.fs.docs, {})

    def test_apply_migrates_each_user_once_and_is_rerunnable(self):
        with mock.patch('builtins.print'):
            self.assertEqual(self.backfill.main(['--apply']), 0)
        self.assertEqual(self.fs.data(UID)['notion_crm_api_key'], 'notion-key')
        self.assertEqual(self.fs.data('user-2')['zapier_user_status'], 'enabled')
        with mock.patch('builtins.print') as out:
            self.assertEqual(self.backfill.main(['--apply']), 0)
        self.assertIn('migrated=0 already=2 failed=0', out.call_args_list[-1].args[0])

    def test_apply_reports_failures(self):
        self.fs.fail_commits = True
        with mock.patch('builtins.print') as out:
            self.assertEqual(self.backfill.main(['--apply', '--limit', '1']), 1)
        self.assertIn('migrated=0 already=0 failed=1', out.call_args_list[-1].args[0])


if __name__ == '__main__':
    unittest.main()
