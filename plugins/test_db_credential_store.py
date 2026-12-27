"""Hermetic tests for the plugins credential store (Redis <-> Firestore, SCA-8460).

Runs with a bare python3: `redis` and `models` are stubbed when missing.
Firestore is an in-memory fake with versioned documents and retrying
transactions; Redis is a dict fake whose mirror script mirrors the Lua
semantics. `LuaMirrorTests` runs the real Lua script against fakeredis[lua]
or, when PLUGIN_CREDS_TEST_REDIS_URL is set, a real Redis/Valkey.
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
UID = 'user-1'
HOOK_A = 'https://hooks.zapier.com/a'
HOOK_B = 'https://hooks.zapier.com/b'
HOOK_C = 'https://hooks.zapier.com/c'


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:
        return False


HAS_FIRESTORE = _has_module('google.cloud.firestore')


def _b(value):
    return value if isinstance(value, bytes) else str(value).encode()


# ---------------------------------------------------------------- fakes


class FakeRedis:
    """Bytes-valued dict Redis with the calls plugins/db.py makes."""

    def __init__(self):
        self.store = {}
        self.calls = []
        self.fail = False
        self.fail_scripts = False
        self.before_script = []  # one-shot hooks: a write landing between read and mirror
        self.pause_next = None  # callable run while the next mirror is held; the held mirror lands first
        self.paused = []

    def _call(self, name):
        self.calls.append(name)
        if self.fail:
            raise redis.exceptions.RedisError('redis down')

    def get(self, key):
        self._call('get')
        value = self.store.get(key)
        return value if isinstance(value, bytes) else None

    def mget(self, *keys):
        self._call('mget')
        return [self.store.get(k) if isinstance(self.store.get(k), bytes) else None for k in keys]

    def set(self, key, value):
        self._call('set')
        self.store[key] = _b(value)

    def mset(self, mapping):
        self._call('mset')
        for key, value in mapping.items():
            self.store[key] = _b(value)

    def delete(self, *keys):
        self._call('delete')
        for key in keys:
            self.store.pop(key, None)

    def smembers(self, key):
        self._call('smembers')
        return set(self.store.get(key) or set())

    def sadd(self, key, member):
        self._call('sadd')
        self.store.setdefault(key, set()).add(_b(member))

    def srem(self, key, member):
        self._call('srem')
        members = self.store.get(key, set())
        members.discard(_b(member))
        if not members:
            self.store.pop(key, None)  # Redis deletes an emptied set

    def scan_iter(self, match, count):
        prefix = match[:-1]
        return [k.encode() for k in list(self.store) if k.startswith(prefix)]

    def pipeline(self):
        return FakePipeline(self)

    def register_script(self, lua):
        assert lua == db._MIRROR_LUA
        return self._mirror

    def _mirror(self, keys, args):
        if self.pause_next is not None:
            # Hold this mirror while `pause_next` runs another writer; the held
            # mirror lands first, at the start of that writer's mirror call.
            run, self.pause_next = self.pause_next, None
            held = {}
            self.paused.append((keys, args, held))
            run()
            self._flush_paused()
            return held['result']
        self._flush_paused()
        if self.before_script:
            self.before_script.pop(0)()
        self._call('evalsha')
        if self.fail_scripts:
            raise redis.exceptions.RedisError('mirror failed')
        return self._apply(keys, args)

    def _flush_paused(self):
        while self.paused:
            keys, args, held = self.paused.pop(0)
            held['result'] = self._apply(keys, args)

    def _apply(self, keys, args):
        args = [_b(a) for a in args]
        n, rev = 5, int(args[0])
        cur = self.store.get(keys[n + 1])
        if cur is not None and int(cur.split(b':')[0]) >= rev:
            return 0
        i = 3
        for k in range(n):
            value = self.store.get(keys[k])
            if (b'-' if value is None else b'+' + value) != args[i]:
                return -1
            i += 1
        nbase = int(args[2])
        members = self.store.get(keys[n]) or set()
        if len(members) != nbase:
            return -1
        for _ in range(nbase):
            if args[i] not in members:
                return -1
            i += 1
        for k in range(n):
            if args[i] == b'-':
                self.store.pop(keys[k], None)
            else:
                self.store[keys[k]] = args[i][1:]
            i += 1
        self.store.pop(keys[n], None)
        if args[i:]:
            self.store[keys[n]] = set(args[i:])
        self.store[keys[n + 1]] = args[1]
        return 1


class FakePipeline:
    def __init__(self, fake):
        self.fake = fake
        self.deletes = ()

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

    def delete(self, *keys):
        self.deletes = keys

    def execute(self):
        self.fake.mset(self.pending)
        if self.deletes:
            self.fake.delete(*self.deletes)


class FakeSnapshot:
    def __init__(self, uid, data):
        self.id = uid
        self._data = None if data is None else dict(data)
        self.exists = data is not None

    def to_dict(self):
        return None if self._data is None else dict(self._data)


class FakeTransaction:
    def __init__(self):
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
        return FakeSnapshot(self.uid, data)


class FakeCollection:
    def __init__(self, firestore, name):
        assert name in (db.CREDENTIAL_COLLECTION, db.DELETION_COLLECTION)
        self.firestore = firestore
        self.prefix = 'deletion/' if name == db.DELETION_COLLECTION else ''

    def document(self, uid):
        return FakeDocRef(self.firestore, self.prefix + uid)

    def stream(self):
        return [FakeSnapshot(uid, data) for uid, (_, data) in sorted(self.firestore.docs.items())]


class FakeFirestore:
    """Optimistic transactions: a commit retries `fn` if a document it read changed."""

    def __init__(self):
        self.docs = {}  # uid -> (version, data)
        self.fail_reads = False
        self.fail_commits = False
        self.before_commit = []  # one-shot hooks simulating concurrent writers
        self.commits = 0
        self.project = 'test-project'
        self._database = '(default)'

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
            transaction = FakeTransaction()
            result = fn(transaction)
            if self.before_commit:
                self.before_commit.pop(0)()
            if any(self.docs.get(uid, (0, None))[0] != v for uid, v in transaction.reads.items()):
                continue
            if self.fail_commits:
                raise RuntimeError('firestore commit failed')
            for uid, data in transaction.writes.items():
                self.put(uid, data)
                self.commits += 1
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
        for name, value in (('r', self.redis), ('_get_firestore', lambda: self.fs), ('_run_transaction', self.fs.run)):
            patcher = mock.patch.object(db, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        printer = mock.patch('builtins.print')
        self.log = printer.start()
        self.addCleanup(printer.stop)

    def use_mode(self, mode):
        os.environ['PLUGIN_CREDENTIAL_STORE'] = mode

    def seed_redis(self, uid=UID):
        self.redis.store.update(
            {
                f'notion_crm_api_key:{uid}': b'notion-key',
                f'notion_database_id:{uid}': b'notion-db',
                f'zapier_user_status:{uid}': b'enabled',
                f'zapier_connection_id:{uid}': b'slot-1',
                f'zapier_subscribes:{uid}': {HOOK_A.encode(), HOOK_B.encode()},
                f'multion_user_id:{uid}': b'multion-1',
            }
        )

    def stamp_rev(self, uid=UID):
        stamp = self.redis.store.get(f'{db.MIRROR_REV_PREFIX}:{uid}')
        return None if stamp is None else int(stamp.split(b':')[0])

    def fs_rev(self, uid=UID):
        return (self.fs.data(uid) or {}).get(db.REV_FIELD)

    def events(self):
        return [str(c.args[0]) for c in self.log.call_args_list if c.args]


# ---------------------------------------------------------------- tests


class RedisModeTests(StoreTestCase):
    mode = 'redis'

    def setUp(self):
        super().setUp()
        self.fs.fail_reads = self.fs.fail_commits = True  # any Firestore use would fail loudly

    def test_kill_switch_is_the_legacy_redis_path(self):
        self.seed_redis()
        self.assertEqual(db.get_notion_crm_connection(UID)[:2], ('notion-key', 'notion-db'))
        self.assertEqual(self.redis.calls, ['mget'])
        self.assertEqual(db.get_zapier_connection(UID), (b'enabled', b'slot-1'))
        self.assertEqual(db.get_zapier_subscribes(UID), {HOOK_A.encode(), HOOK_B.encode()})
        db.store_multion_user_id(UID, 'multion-2')
        self.assertEqual(db.get_multion_user_id(UID), 'multion-2')
        self.assertTrue(db.store_zapier_connection(UID, 'disabled', 'slot-2', (b'enabled', b'slot-1')))
        self.assertFalse(db.store_zapier_connection(UID, 'enabled', 'slot-3', (b'enabled', b'slot-1')))
        self.assertEqual(self.fs.docs, {})
        self.assertNotIn('evalsha', self.redis.calls)

    def test_unknown_mode_falls_back_to_redis(self):
        self.use_mode('bogus')
        self.assertEqual(db._store_mode(), 'redis')


class DualMigrationTests(StoreTestCase):
    def test_first_read_adopts_every_redis_credential_and_stamps_the_mirror(self):
        self.seed_redis()
        self.assertEqual(db.get_notion_crm_connection(UID)[:2], ('notion-key', 'notion-db'))
        doc = self.fs.data(UID)
        self.assertEqual(doc['notion_database_id'], 'notion-db')
        self.assertEqual(doc['zapier_user_status'], 'enabled')
        self.assertEqual(doc['zapier_connection_id'], 'slot-1')
        self.assertEqual(doc['zapier_subscribes'], [HOOK_A, HOOK_B])
        self.assertEqual(doc['multion_user_id'], 'multion-1')
        self.assertEqual(doc[db.REV_FIELD], 1)
        self.assertEqual(self.stamp_rev(), 1)
        self.assertEqual(self.redis.store[f'notion_crm_api_key:{UID}'], b'notion-key', 'no Redis deletion')

        commits = self.fs.commits
        self.assertEqual(db.get_zapier_connection(UID), (b'enabled', b'slot-1'))
        self.assertEqual(db.get_zapier_subscribes(UID), {HOOK_A, HOOK_B})
        self.assertEqual(db.get_multion_user_id(UID), 'multion-1')
        self.assertEqual(self.fs.commits, commits, 'an in-sync user is read without writes')
        self.assertNotIn('evalsha', self.redis.calls[-6:])

    def test_unknown_user_read_writes_nothing(self):
        self.assertIsNone(db.get_zapier_user_status(UID))
        self.assertEqual(db.get_zapier_connection(UID), (None, None))
        self.assertEqual(self.fs.docs, {})
        self.assertNotIn('evalsha', self.redis.calls)

    def test_redis_flush_after_migration_loses_nothing_and_repopulates_the_mirror(self):
        self.seed_redis()
        db.get_zapier_user_status(UID)
        self.redis.store.clear()
        self.assertEqual(db.get_notion_crm_connection(UID)[:2], ('notion-key', 'notion-db'))
        self.assertEqual(db.get_zapier_subscribes(UID), {HOOK_A, HOOK_B})
        self.assertEqual(self.redis.store[f'zapier_connection_id:{UID}'], b'slot-1')
        self.assertEqual(self.stamp_rev(), self.fs_rev())

    def test_firestore_read_error_falls_back_to_redis(self):
        self.seed_redis()
        self.fs.fail_reads = True
        self.assertEqual(db.get_multion_user_id(UID), 'multion-1')
        self.assertEqual(len(db.get_zapier_subscribes(UID)), 2)
        self.assertIn('event=fallback_read', self.events()[0])
        self.assertNotIn(UID, ' '.join(self.events()))
        with self.assertRaises(db.CredentialStoreUnavailable):
            db.get_notion_crm_connection(UID)

    def test_zapier_authorization_reads_fail_closed_on_firestore_error(self):
        self.seed_redis()
        db.get_zapier_user_status(UID)
        self.fs.fail_reads = True
        with self.assertRaises(db.CredentialStoreUnavailable) as caught:
            db.get_zapier_connection(UID)
        self.assertIsInstance(caught.exception, RedisError, 'security.connection_slot maps RedisError to 503')
        with self.assertRaises(db.CredentialStoreUnavailable):
            db.get_zapier_user_status(UID)
        self.assertTrue(any('event=read_error' in e for e in self.events()))

    def test_redis_outage_on_read_serves_firestore(self):
        self.seed_redis()
        db.get_zapier_user_status(UID)
        self.redis.fail = True
        self.assertEqual(db.get_zapier_connection(UID), (b'enabled', b'slot-1'))
        self.assertTrue(any('event=mirror_unreachable' in e for e in self.events()))

    def test_redis_outage_before_migration_raises_redis_error(self):
        self.redis.fail = True
        with self.assertRaises(RedisError):
            db.store_multion_user_id(UID, 'm')
        self.assertEqual(self.fs.docs, {}, 'a write needs Redis before it commits anything')

    def test_sync_user_credentials_is_idempotent(self):
        self.seed_redis()
        db.sync_user_credentials(UID)
        commits = self.fs.commits
        db.sync_user_credentials(UID)
        self.assertEqual(self.fs.commits, commits)
        self.assertEqual(self.fs.data(UID)['multion_user_id'], 'multion-1')

    def test_sync_user_credentials_wraps_firestore_errors(self):
        self.seed_redis()
        self.fs.fail_commits = True
        with self.assertRaises(db.CredentialStoreUnavailable):
            db.sync_user_credentials(UID)


class RedisOnlyWriterTests(StoreTestCase):
    """Old-revision drain and `redis` kill-switch windows: Redis-only writes are adopted."""

    def migrate(self):
        self.seed_redis()
        db.get_zapier_user_status(UID)
        self.assertEqual(self.stamp_rev(), 1)

    def test_old_revision_revoke_after_migration_is_effective_immediately(self):
        self.migrate()
        # The draining old revision writes Redis only.
        self.redis.store[f'zapier_user_status:{UID}'] = b'disabled'
        self.redis.store[f'zapier_connection_id:{UID}'] = b'revoked'
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))
        self.assertEqual(self.fs.data(UID)['zapier_user_status'], 'disabled')
        self.assertEqual(self.fs.data(UID)['notion_crm_api_key'], 'notion-key', 'untouched fields keep Firestore')
        self.assertEqual(self.stamp_rev(), self.fs_rev())
        self.assertTrue(any('event=adopt detail=2' in e for e in self.events()))

    def test_old_revision_write_racing_our_mirror_is_kept(self):
        self.migrate()

        def old_revision_revokes():
            self.redis.store[f'zapier_user_status:{UID}'] = b'disabled'

        self.redis.before_script.append(old_revision_revokes)
        db.store_notion_crm_connection(UID, 'k2', 'notion-db')
        doc = self.fs.data(UID)
        self.assertEqual((doc['notion_crm_api_key'], doc['zapier_user_status']), ('k2', 'disabled'))
        self.assertEqual(self.redis.store[f'zapier_user_status:{UID}'], b'disabled')
        self.assertEqual(self.redis.store[f'notion_crm_api_key:{UID}'], b'k2')
        self.assertTrue(any('event=mirror_conflict' in e for e in self.events()))

    def test_kill_switch_round_trip_needs_no_epoch(self):
        self.migrate()
        self.use_mode('redis')
        db.store_notion_crm_connection(UID, 'k-redis', 'notion-db')
        self.assertTrue(db.store_zapier_connection(UID, 'disabled', 'revoked', (b'enabled', b'slot-1')))
        self.use_mode('dual')
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))
        self.assertEqual(db.get_notion_crm_connection(UID)[0], 'k-redis')
        self.assertEqual(db.get_multion_user_id(UID), 'multion-1')

    def test_last_unsubscribe_in_redis_mode_clears_hooks(self):
        self.migrate()
        self.use_mode('redis')
        db.remove_zapier_subscribes(UID, HOOK_A)
        db.remove_zapier_subscribes(UID, HOOK_B)
        self.assertNotIn(f'zapier_subscribes:{UID}', self.redis.store)
        self.use_mode('dual')
        self.assertEqual(db.get_zapier_subscribes(UID), set())
        self.assertEqual(self.fs.data(UID)['zapier_subscribes'], [])

    def test_notion_mirror_conflict_defers_repair_without_reapplying(self):
        self.migrate()
        flips = iter(range(10))
        self.redis.before_script.extend(
            [lambda: self.redis.store.__setitem__(f'multion_user_id:{UID}', f'x{next(flips)}'.encode())] * 3
        )
        db.store_notion_crm_connection(UID, 'k2', 'notion-db')
        self.assertTrue(any('event=notion_mirror_deferred detail=conflict' in e for e in self.events()))
        self.assertEqual(self.fs.data(UID)['notion_crm_api_key'], 'k2')
        self.assertFalse(self.redis.before_script)
        self.assertEqual(db.get_multion_user_id(UID), 'x2')
        self.assertEqual(self.redis.store[f'notion_crm_api_key:{UID}'], b'k2')

    def test_redis_unreachable_on_reconciliation_after_a_committed_notion_write(self):
        self.migrate()

        def conflict_then_outage(*args):
            self.redis.fail = True
            return -1

        with mock.patch.object(db, '_mirror', side_effect=conflict_then_outage):
            try:
                db.store_notion_crm_connection(UID, 'new-key', 'new-database')
            except RedisError:
                self.fail('A reconciliation error must not report a committed reconnect as failed')
        self.assertTrue(any('event=notion_mirror_deferred' in event for event in self.events()))
        self.redis.fail = False
        self.assertEqual(db.get_notion_crm_connection(UID)[0], 'new-key')
        self.assertEqual(self.redis.store[f'notion_database_id:{UID}'], b'new-database')


class MirrorFailureTests(StoreTestCase):
    """The DESIGN regressions: a failed revoke mirror and reversed mirror completion."""

    def connect(self):
        self.assertTrue(db.store_zapier_connection(UID, 'enabled', 'slot-1', db.get_zapier_connection(UID)))
        self.assertEqual(self.redis.store[f'zapier_user_status:{UID}'], b'enabled')

    def test_failed_revoke_mirror_is_repaired_and_never_undone(self):
        self.connect()
        self.redis.fail_scripts = True
        with self.assertRaises(RedisError):
            db.store_zapier_connection(UID, 'disabled', 'revoked', (b'enabled', b'slot-1'))
        self.redis.fail_scripts = False
        self.assertEqual(self.redis.store[f'zapier_user_status:{UID}'], b'enabled', 'mirror is behind')
        self.assertEqual(self.fs.data(UID)['zapier_user_status'], 'disabled')

        # The rollback gate sees it ...
        backfill = load_backfill()
        with mock.patch.object(backfill, '_firestore', lambda: self.fs):
            self.assertEqual(backfill.main(['--check-mirror']), 1)
        self.assertIn('stale=1', ' '.join(self.events()))
        # ... and any dual read repairs it, keeping the revoke.
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))
        self.assertEqual(self.redis.store[f'zapier_user_status:{UID}'], b'disabled')
        with mock.patch.object(backfill, '_firestore', lambda: self.fs):
            self.assertEqual(backfill.main(['--check-mirror']), 0)
        self.use_mode('redis')
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))

    def test_failed_first_mirror_of_a_revoke_is_not_undone_by_pre_migration_redis(self):
        self.seed_redis()  # pre-migration, unstamped: enabled / slot-1
        self.redis.fail_scripts = True
        with self.assertRaises(RedisError):
            db.store_zapier_connection(UID, 'disabled', 'revoked', (b'enabled', b'slot-1'))
        self.redis.fail_scripts = False
        self.assertIsNone(self.stamp_rev())
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))
        self.assertEqual(self.redis.store[f'zapier_user_status:{UID}'], b'disabled')
        self.assertEqual(self.fs.data(UID)['notion_crm_api_key'], 'notion-key')

    def test_reversed_mirror_completion_keeps_the_newest_value(self):
        self.connect()

        def newer_write_completes_first():
            db.store_zapier_connection(UID, 'disabled', 'revoked', (b'enabled', b'slot-2'))

        # Write A (rev n) commits, then write B (rev n+1) commits and mirrors
        # before A's mirror runs.
        self.redis.before_script.append(newer_write_completes_first)
        self.assertTrue(db.store_zapier_connection(UID, 'enabled', 'slot-2', (b'enabled', b'slot-1')))
        self.assertEqual(self.fs.data(UID)['zapier_user_status'], 'disabled')
        self.assertEqual(self.redis.store[f'zapier_user_status:{UID}'], b'disabled')
        self.assertEqual(self.redis.store[f'zapier_connection_id:{UID}'], b'revoked')
        self.assertEqual(self.stamp_rev(), self.fs_rev())
        self.use_mode('redis')
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))

    def test_repair_mirror_fixes_every_flagged_user(self):
        for uid in ('u1', 'u2'):
            self.seed_redis(uid)
            db.sync_user_credentials(uid)
        self.redis.fail_scripts = True
        for uid in ('u1', 'u2'):
            with self.assertRaises(RedisError):
                db.store_multion_user_id(uid, f'new-{uid}')
        self.redis.fail_scripts = False
        backfill = load_backfill()
        with mock.patch.object(backfill, '_firestore', lambda: self.fs):
            self.assertEqual(backfill.main(['--repair-mirror', '--project', 'test-project']), 0)
        self.assertEqual(self.redis.store['multion_user_id:u2'], b'new-u2')
        self.assertIn('ok=2 stale=0 diverged=0', self.events()[-1])


class DualWriteTests(StoreTestCase):
    def test_scalar_writes_land_in_firestore_and_the_mirror(self):
        db.store_notion_crm_connection(UID, 'k2', 'd2')
        db.store_multion_user_id(UID, 'm2')
        doc = self.fs.data(UID)
        self.assertEqual((doc['notion_crm_api_key'], doc['notion_database_id'], doc['multion_user_id']), ('k2', 'd2', 'm2'))
        self.assertEqual(doc[db.REV_FIELD], 2)
        self.assertEqual(self.redis.store[f'notion_crm_api_key:{UID}'], b'k2')
        self.assertEqual(self.redis.store[f'multion_user_id:{UID}'], b'm2')
        self.assertEqual(self.stamp_rev(), 2)

    def test_write_adopts_other_redis_values_in_the_same_transaction(self):
        self.seed_redis()
        db.store_notion_crm_connection(UID, 'k2', 'notion-db')
        doc = self.fs.data(UID)
        self.assertEqual(doc['notion_crm_api_key'], 'k2')
        self.assertEqual(doc['zapier_connection_id'], 'slot-1')

    def test_firestore_write_failure_fails_closed_and_leaves_redis(self):
        self.seed_redis()
        self.fs.fail_commits = True
        with self.assertRaises(db.CredentialStoreUnavailable) as caught:
            db.store_notion_crm_connection(UID, 'k2', 'd2')
        self.assertIsInstance(caught.exception, RedisError, 'zapier maps RedisError to 503')
        self.assertTrue(any('event=write_error' in e for e in self.events()))
        self.assertEqual(self.redis.store[f'notion_crm_api_key:{UID}'], b'notion-key')
        self.assertEqual(self.redis.store[f'notion_database_id:{UID}'], b'notion-db')

    def test_subscriptions_add_remove_dedupe(self):
        self.seed_redis()
        db.store_zapier_subscribes(UID, HOOK_A)
        db.store_zapier_subscribes(UID, HOOK_C)
        db.remove_zapier_subscribes(UID, HOOK_B)
        self.assertEqual(self.fs.data(UID)['zapier_subscribes'], [HOOK_A, HOOK_C])
        self.assertEqual(self.redis.store[f'zapier_subscribes:{UID}'], {HOOK_A.encode(), HOOK_C.encode()})
        self.assertEqual(db.get_zapier_subscribes(UID), {HOOK_A, HOOK_C})

    def test_remove_before_migration_keeps_other_redis_members(self):
        self.seed_redis()
        db.remove_zapier_subscribes(UID, HOOK_A)
        self.assertEqual(self.fs.data(UID)['zapier_subscribes'], [HOOK_B])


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
            lambda: self.fs.put(UID, {'zapier_user_status': 'enabled', 'zapier_connection_id': 'other', db.REV_FIELD: 1})
        )
        self.assertFalse(db.store_zapier_connection(UID, 'enabled', 'mine', current))
        self.assertEqual(self.fs.data(UID)['zapier_connection_id'], 'other')

    def test_successful_swap_reports_true_even_when_its_mirror_retries(self):
        current = db.get_zapier_connection(UID)
        self.redis.before_script.append(lambda: self.redis.store.__setitem__(f'multion_user_id:{UID}', b'legacy'))
        self.assertTrue(db.store_zapier_connection(UID, 'enabled', 'slot-1', current))
        self.assertEqual(db.get_zapier_connection(UID), (b'enabled', b'slot-1'))
        self.assertEqual(self.fs.data(UID)['multion_user_id'], 'legacy')


class AccountDeletionTests(StoreTestCase):
    """An account in deletion gets no new credential, in Firestore or in the Redis mirror."""

    WRITES = (
        lambda: db.store_notion_crm_connection(UID, 'key', 'db'),
        lambda: db.store_multion_user_id(UID, 'multion'),
        lambda: db.store_zapier_connection(UID, 'enabled', 'slot', (None, None)),
        lambda: db.store_zapier_subscribes(UID, HOOK_A),
    )

    def mark(self, status):
        self.fs.put('deletion/' + UID, {'wipe_status': status})

    def wipe(self):
        """The backend's order: claim the marker, clear Redis, then the document."""
        self.mark('running')
        self.redis.store.clear()
        self.fs.docs.pop(UID, None)

    def test_a_new_credential_is_refused_from_the_request_on(self):
        for mode in ('dual', 'firestore'):
            self.use_mode(mode)
            for status in ('pending_deletion', 'running', 'completed', None):
                self.mark(status)
                for write in self.WRITES:
                    with self.subTest(mode=mode, status=status), self.assertRaises(db.CredentialStoreUnavailable):
                        write()
                self.assertIsNone(self.fs.data(UID))
                self.assertEqual(self.redis.store, {})
            db.store_notion_crm_connection('user-2', 'other', 'db')
            self.assertEqual(db.get_notion_crm_connection('user-2')[0], 'other', 'another account is unaffected')
            self.fs.docs.clear()
            self.redis.store.clear()

    def test_a_cancelled_deletion_keeps_every_connection_and_connects_again(self):
        self.seed_redis()
        db.get_zapier_user_status(UID)
        self.mark('pending_deletion')
        db.remove_zapier_subscribes(UID, HOOK_A)
        self.assertEqual(db.get_notion_crm_connection(UID)[:2], ('notion-key', 'notion-db'))
        self.mark('cancelled')
        self.assertEqual(db.get_zapier_connection(UID), (b'enabled', b'slot-1'))
        self.assertEqual(db.get_zapier_subscribes(UID), {HOOK_B})
        db.store_notion_crm_connection(UID, 'again', 'db')
        self.assertEqual(db.get_notion_crm_connection(UID)[0], 'again')

    def test_a_read_after_the_erasure_adopts_nothing_back(self):
        self.mark('completed')
        self.seed_redis()  # an old revision wrote Redis late
        self.assertIsNone(db.get_notion_crm_connection(UID)[0])
        self.assertIsNone(self.fs.data(UID))

    def test_a_wipe_between_the_commit_and_the_mirror_leaves_no_copy(self):
        self.redis.before_script.append(self.wipe)
        with self.assertRaises(db.CredentialStoreUnavailable):
            db.store_notion_crm_connection(UID, 'key', 'db')
        self.assertEqual(self.redis.store, {})
        self.assertIsNone(self.fs.data(UID))

    def test_a_wipe_during_the_transaction_wins(self):
        self.fs.before_commit.append(self.wipe)
        with self.assertRaises(db.CredentialStoreUnavailable):
            db.store_notion_crm_connection(UID, 'key', 'db')
        self.assertIsNone(self.fs.data(UID))
        self.assertEqual(self.redis.store, {})

    def test_an_unreadable_deletion_state_stores_nothing(self):
        self.fs.fail_reads = True
        with self.assertRaises(db.CredentialStoreUnavailable):
            db.store_notion_crm_connection(UID, 'key', 'db')
        self.assertEqual((self.fs.docs, self.redis.store), ({}, {}))


class FirestoreModeTests(StoreTestCase):
    mode = 'firestore'

    def setUp(self):
        super().setUp()
        self.redis.fail = True  # any Redis use would raise

    def test_firestore_only(self):
        self.assertIsNone(db.get_notion_crm_connection(UID)[0])
        self.assertEqual(db.get_zapier_connection(UID), (None, None))
        self.assertTrue(db.store_zapier_connection(UID, 'enabled', 'slot-1', (None, None)))
        db.store_zapier_subscribes(UID, HOOK_A)
        db.store_notion_crm_connection(UID, 'k', 'notion-db')
        self.assertEqual(db.get_zapier_subscribes(UID), {HOOK_A})
        self.assertEqual(db.get_notion_crm_connection(UID)[0], 'k')
        self.assertEqual(self.redis.calls, [])

    def test_read_error_raises_unavailable(self):
        self.fs.fail_reads = True
        with self.assertRaises(db.CredentialStoreUnavailable):
            db.get_zapier_user_status(UID)


class ClientConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.redis = FakeRedis()
        for patcher in (mock.patch.object(db, 'r', self.redis), mock.patch('builtins.print')):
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

    def test_notion_never_uses_a_mirror_as_a_substitute_for_missing_firestore(self):
        self.redis.store[f'notion_crm_api_key:{UID}'] = b'old-key'
        self.redis.store[f'notion_database_id:{UID}'] = b'old-database'
        for mode in ('dual', 'fence', 'firestore', 'bogus'):
            with self.subTest(mode=mode), mock.patch.object(db, '_get_firestore', return_value=None), mock.patch.dict(
                os.environ, PLUGIN_CREDENTIAL_STORE=mode
            ):
                with self.assertRaises(db.CredentialStoreUnavailable):
                    db.get_notion_crm_connection(UID)
                with self.assertRaises(db.CredentialStoreUnavailable):
                    db.store_notion_crm_connection(UID, 'new-key', 'new-database')
                self.assertEqual(self.redis.calls, [])

    def test_missing_credentials_fail_firestore_mode(self):
        with mock.patch.object(db, '_get_firestore', return_value=None), mock.patch.dict(
            os.environ, {'PLUGIN_CREDENTIAL_STORE': 'firestore'}
        ):
            with self.assertRaises(db.CredentialStoreUnavailable):
                db.get_multion_user_id(UID)

    def test_transient_client_error_reads_fall_back_and_writes_fail_closed(self):
        self.redis.store[f'multion_user_id:{UID}'] = b'm'
        with mock.patch.object(db, '_get_firestore', side_effect=RuntimeError('boom')), mock.patch.dict(
            os.environ, {'PLUGIN_CREDENTIAL_STORE': 'dual'}
        ):
            self.assertEqual(db.get_multion_user_id(UID), 'm')
            with self.assertRaises(db.CredentialStoreUnavailable):
                db.store_multion_user_id(UID, 'm2')
        self.assertEqual(self.redis.store[f'multion_user_id:{UID}'], b'm')

    @unittest.skipUnless(HAS_FIRESTORE, 'google-cloud-firestore not installed')
    def test_client_without_adc_is_cached_as_missing(self):
        from google.auth.exceptions import DefaultCredentialsError

        self._reset_client()
        with mock.patch('google.auth.default', side_effect=DefaultCredentialsError('no adc')) as adc, mock.patch(
            'google.cloud.firestore.Client'
        ) as client:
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


class DesignRoundThreeTests(StoreTestCase):
    """Goal-owner DESIGN changes at 74114ef7 and panel review-20261211t083101-7988."""

    def migrate(self):
        self.seed_redis()
        db.get_zapier_user_status(UID)
        self.assertEqual(self.stamp_rev(), 1)

    def pause_after_first_view(self, hook):
        real = db._redis_view
        hooks = [hook]

        def view(uid):
            result = real(uid)
            if hooks:
                hooks.pop()()
            return result

        patcher = mock.patch.object(db, '_redis_view', view)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_stale_view_cannot_readopt_an_authorization_revoked_meanwhile(self):
        self.migrate()
        # A Redis-only (old revision) reconnect lands; it is not stamped.
        self.redis.store[f'zapier_connection_id:{UID}'] = b'slot-x'

        def writer_b_adopts_and_revokes():
            self.assertTrue(db.store_zapier_connection(UID, 'disabled', 'revoked', (b'enabled', b'slot-x')))
            self.assertEqual(self.redis.store[f'zapier_user_status:{UID}'], b'disabled')

        # Writer A pauses right after reading Redis (inside its transaction);
        # B adopts slot-x, commits and mirrors a revoke; then A resumes.
        self.pause_after_first_view(writer_b_adopts_and_revokes)
        db.store_notion_crm_connection(UID, 'k2', 'notion-db')
        doc = self.fs.data(UID)
        self.assertEqual((doc['zapier_user_status'], doc['zapier_connection_id']), ('disabled', 'revoked'))
        self.assertEqual(doc['notion_crm_api_key'], 'k2')
        self.assertEqual(self.redis.store[f'zapier_user_status:{UID}'], b'disabled')
        self.assertEqual(self.redis.store[f'zapier_connection_id:{UID}'], b'revoked')
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))
        self.use_mode('redis')
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))

    def test_failed_first_mirror_then_legacy_revoke_is_adopted_on_a_fresh_read(self):
        self.seed_redis()  # pre-migration, unstamped: enabled / slot-1
        self.redis.fail_scripts = True
        db.store_notion_crm_connection(UID, 'k2', 'notion-db')  # commits rev 1, first mirror fails
        self.assertTrue(any('event=notion_mirror_deferred' in event for event in self.events()))
        self.redis.fail_scripts = False
        self.assertIsNone(self.stamp_rev())
        # The draining old revision disconnects the user in Redis only.
        self.redis.store[f'zapier_user_status:{UID}'] = b'disabled'
        self.redis.store[f'zapier_connection_id:{UID}'] = b'revoked'
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))
        self.assertEqual(self.fs.data(UID)['notion_crm_api_key'], 'k2', 'our committed write survives')
        self.assertEqual(self.redis.store[f'notion_crm_api_key:{UID}'], b'k2', 'mirror repaired')
        self.assertEqual(self.redis.store[f'zapier_user_status:{UID}'], b'disabled')
        self.assertEqual(self.stamp_rev(), self.fs_rev())

    def test_fenced_rollback_sequence_never_serves_a_revoked_authorization(self):
        self.assertTrue(db.store_zapier_connection(UID, 'enabled', 'slot-1', (None, None)))
        # A dual revoke whose mirror fails before the fence.
        self.redis.fail_scripts = True
        with self.assertRaises(RedisError):
            db.store_zapier_connection(UID, 'disabled', 'revoked', (b'enabled', b'slot-1'))
        self.redis.fail_scripts = False
        # 1. Fence: reads work, credential writes are refused and change nothing.
        self.use_mode('fence')
        before = (dict(self.fs.data(UID)), dict(self.redis.store))
        with self.assertRaises(db.CredentialStoreUnavailable):
            db.store_zapier_connection(UID, 'enabled', 'slot-9', (b'disabled', b'revoked'))
        with self.assertRaises(db.CredentialStoreUnavailable):
            db.store_notion_crm_connection(UID, 'k', 'notion-db')
        self.assertEqual(self.fs.data(UID), before[0])
        self.assertTrue(any('event=write_fenced' in e for e in self.events()))
        # 2. Repair and verify while fenced.
        backfill = load_backfill()
        with mock.patch.object(backfill, '_firestore', lambda: self.fs):
            self.assertEqual(backfill.main(['--repair-mirror', '--project', 'test-project']), 0)
            self.assertEqual(backfill.main(['--check-mirror']), 0)
        # 3. Redis-only serving sees the revoke.
        self.use_mode('redis')
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))
        self.assertEqual(db.get_zapier_user_status(UID), 'disabled')

    def test_lost_value_key_is_restored_from_firestore_not_erased(self):
        self.migrate()
        del self.redis.store[f'notion_crm_api_key:{UID}']  # eviction / incomplete copy; stamp survives
        backfill = load_backfill()
        with mock.patch.object(backfill, '_firestore', lambda: self.fs):
            self.assertEqual(backfill.main(['--check-mirror']), 1)
        self.assertIn('stale=1', ' '.join(self.events()))
        self.assertEqual(db.get_notion_crm_connection(UID)[:2], ('notion-key', 'notion-db'))
        self.assertEqual(self.fs.data(UID)['notion_crm_api_key'], 'notion-key')
        self.assertEqual(self.redis.store[f'notion_crm_api_key:{UID}'], b'notion-key')
        with mock.patch.object(backfill, '_firestore', lambda: self.fs):
            self.assertEqual(backfill.main(['--check-mirror']), 0)

    def test_delayed_mirror_of_rev_n_landing_first_cannot_undo_rev_n1_revoke(self):
        self.assertTrue(db.store_zapier_connection(UID, 'enabled', 'slot-1', (None, None)))

        def writer_n1_revokes():
            # Rev N+1 commits while rev N's mirror is held; N's mirror lands at
            # the start of N+1's mirror call, which then conflicts and reconciles.
            self.assertTrue(db.store_zapier_connection(UID, 'disabled', 'revoked', (b'enabled', b'slot-2')))

        self.redis.pause_next = writer_n1_revokes
        # Rev N rotates the slot; both revisions commit before either mirror runs.
        self.assertTrue(db.store_zapier_connection(UID, 'enabled', 'slot-2', (b'enabled', b'slot-1')))
        doc = self.fs.data(UID)
        self.assertEqual((doc['zapier_user_status'], doc['zapier_connection_id']), ('disabled', 'revoked'))
        self.assertEqual(self.redis.store[f'zapier_user_status:{UID}'], b'disabled')
        self.assertEqual(self.redis.store[f'zapier_connection_id:{UID}'], b'revoked')
        self.assertEqual(self.stamp_rev(), self.fs_rev())
        self.assertTrue(any('event=mirror_conflict' in e for e in self.events()))
        self.assertFalse(any('event=adopt' in e for e in self.events()), "N's mirrored slot is not a legacy write")
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))
        self.use_mode('redis')
        self.assertEqual(db.get_zapier_connection(UID), (b'disabled', b'revoked'))

    def test_empty_value_reads_as_unset(self):
        db.store_multion_user_id(UID, '')
        self.assertIsNone(db.get_multion_user_id(UID))
        self.use_mode('redis')
        self.assertIsNone(db.get_multion_user_id(UID))


def load_backfill():
    scripts = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scripts')
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    sys.modules.pop('backfill_plugin_credentials', None)
    return importlib.import_module('backfill_plugin_credentials')


class BackfillScriptTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.backfill = load_backfill()
        self.seed_redis()
        self.redis.store['unrelated:key'] = b'x'
        self.redis.store['zapier_user_status:user-2'] = b'enabled'

    def test_dry_run_counts_without_writes_or_values(self):
        self.assertEqual(self.backfill.main([]), 0)
        printed = '\n'.join(self.events())
        self.assertIn('users: 2', printed)
        self.assertIn('keys zapier_user_status: 2', printed)
        self.assertNotIn('notion-key', printed)
        self.assertNotIn(UID, printed)
        self.assertEqual(self.fs.docs, {})

    def test_apply_reconciles_each_user_and_is_rerunnable(self):
        self.assertEqual(self.backfill.main(['--apply', '--project', 'test-project']), 0)
        self.assertEqual(self.fs.data(UID)['notion_crm_api_key'], 'notion-key')
        self.assertEqual(self.fs.data('user-2')['zapier_user_status'], 'enabled')
        commits = self.fs.commits
        self.assertEqual(self.backfill.main(['--apply', '--project', 'test-project']), 0)
        self.assertEqual(self.fs.commits, commits)
        with mock.patch.object(self.backfill, '_firestore', lambda: self.fs):
            self.assertEqual(self.backfill.main(['--check-mirror']), 0)

    def test_writing_modes_require_the_matching_project(self):
        with self.assertRaises(SystemExit):
            with mock.patch('sys.stderr'):
                self.backfill.main(['--apply'])
        with self.assertRaises(SystemExit) as caught:
            self.backfill.main(['--apply', '--project', 'based-hardware'])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('target: firestore project=test-project database=(default)', ' '.join(self.events()))
        self.assertEqual(self.fs.docs, {}, 'refused before any write')

    def test_apply_reports_failures(self):
        self.fs.fail_commits = True
        self.assertEqual(self.backfill.main(['--apply', '--limit', '1', '--project', 'test-project']), 1)
        self.assertIn('synced=0 failed=1', self.events()[-1])


def _lua_client():
    url = os.getenv('PLUGIN_CREDS_TEST_REDIS_URL')
    if url:
        return redis.from_url(url)
    if _has_module('fakeredis') and _has_module('lupa'):
        import fakeredis

        return fakeredis.FakeRedis()
    return None


@unittest.skipUnless(_lua_client() is not None, 'needs fakeredis[lua] or PLUGIN_CREDS_TEST_REDIS_URL')
class LuaMirrorTests(unittest.TestCase):
    """The real `_MIRROR_LUA` against a Lua-capable Redis."""

    uid = 'lua-test-user'

    def setUp(self):
        self.client = _lua_client()
        self.keys = [f'{f}:{self.uid}' for f in db.LEGACY_KEY_PREFIXES] + [f'{db.MIRROR_REV_PREFIX}:{self.uid}']
        self.client.delete(*self.keys)
        self.addCleanup(self.client.delete, *self.keys)
        patcher = mock.patch.object(db, 'r', self.client)
        patcher.start()
        self.addCleanup(patcher.stop)

    def state(self, rev, status, hooks):
        return {'zapier_user_status': status, 'zapier_subscribes': hooks, db.REV_FIELD: rev}

    def test_writes_refuses_older_rev_and_refuses_changed_redis(self):
        self.client.set(self.keys[0], 'legacy-notion')
        view = db._redis_view(self.uid)
        self.assertEqual(db._mirror(self.uid, 2, view, self.state(2, 'enabled', [HOOK_A, HOOK_B])), 1)
        self.assertEqual(self.client.get(self.keys[2]), b'enabled')
        self.assertIsNone(self.client.get(self.keys[0]), 'the mirror writes the whole Firestore state')
        self.assertEqual(self.client.smembers(self.keys[5]), {HOOK_A.encode(), HOOK_B.encode()})
        self.assertTrue(self.client.get(self.keys[6]).startswith(b'2:'))

        stale_view = db._redis_view(self.uid)
        self.assertEqual(db._mirror(self.uid, 1, stale_view, self.state(1, 'disabled', [])), 0, 'older rev')
        self.assertEqual(self.client.get(self.keys[2]), b'enabled')

        self.client.set(self.keys[2], 'disabled')  # a Redis-only write after the read
        self.assertEqual(db._mirror(self.uid, 3, stale_view, self.state(3, 'enabled', [])), -1)
        self.assertEqual(self.client.get(self.keys[2]), b'disabled')

        view = db._redis_view(self.uid)
        self.assertEqual(view.changed_fields({db.REV_FIELD: 2}), ['zapier_user_status'])
        self.assertEqual(db._mirror(self.uid, 3, view, self.state(3, 'disabled', [])), 1)
        self.assertEqual(self.client.exists(self.keys[5]), 0)
        self.assertEqual(db._redis_view(self.uid).changed_fields({db.REV_FIELD: 3}), [])


if __name__ == '__main__':
    unittest.main()
