"""Account erasure and DSAR export cover the plugins service's user credentials (SCA-8468)."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import fakeredis
import pytest

from database import plugin_user_state, user_data_deletion

UID = 'synthetic-uid'
OTHER = 'other-uid'


class FakeRedis:
    def __init__(self, log):
        self.strings, self.sets, self.log = {}, {}, log

    def delete(self, *keys):
        self.log.append(('redis.delete', keys))
        for key in keys:
            self.strings.pop(key, None)
            self.sets.pop(key, None)

    def mget(self, keys):
        return [self.strings.get(key) for key in keys]

    def smembers(self, key):
        return set(self.sets.get(key, ()))


class FakeDocs:
    def __init__(self, docs, log):
        self.docs, self.log = docs, log

    def document(self, doc_id):
        def delete():
            self.log.append(('firestore.delete', doc_id))
            self.docs.pop(doc_id, None)

        def get():
            data = self.docs.get(doc_id)
            return SimpleNamespace(exists=data is not None, to_dict=lambda: data)

        return SimpleNamespace(delete=delete, get=get)


def _stores(monkeypatch):
    log = []
    redis = FakeRedis(log)
    monkeypatch.setattr(plugin_user_state.redis_db, 'r', redis)
    monkeypatch.setattr(plugin_user_state.redis_db, 'request_deadline_redis_client', lambda: redis)
    docs = {}
    plugin_docs = FakeDocs(docs, log)
    data_plane = MagicMock(name='data_plane')
    other = data_plane.collection.return_value
    data_plane.collection.side_effect = lambda name: plugin_docs if name == 'plugin_user_state' else other
    return redis, docs, data_plane, log


def test_export_selects_bounded_redis_client(monkeypatch):
    redis = FakeRedis([])
    selected_while_bounded = []

    def request_deadline_redis_client():
        selected_while_bounded.append(plugin_user_state.redis_db._BOUNDED_REDIS.get())
        return redis

    monkeypatch.setattr(plugin_user_state.redis_db, 'request_deadline_redis_client', request_deadline_redis_client)
    data_plane = MagicMock()
    data_plane.collection.return_value.document.return_value.get.return_value.exists = False

    assert plugin_user_state.export_plugin_user_state(UID, data_plane) == {}
    assert selected_while_bounded == [True]


def _seed(redis, docs, uid):
    docs[uid] = {'notion_crm_api_key': 'secret_x', 'zapier_subscribes': ['https://hooks.zapier.com/1'], 'rev': 3}
    for field in plugin_user_state.SCALAR_FIELDS:
        redis.strings[f'{field}:{uid}'] = b'value'
    redis.sets[f'zapier_subscribes:{uid}'] = {b'https://hooks.zapier.com/1'}
    redis.strings[f'plugin_credential_rev:{uid}'] = b'3:digest'
    for record in ('notion_crm_refused', 'notion_crm_skipped', 'notion_crm_deliveries', 'zapier_delivered'):
        redis.sets[f'{record}:{uid}'] = {b'conversation-1'}


def _wipe(monkeypatch, data_plane):
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda _uid: None)
    monkeypatch.setattr(user_data_deletion, '_creator_owned_apps', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: data_plane)
    monkeypatch.setattr(user_data_deletion, 'read_preserved_plugin_app_ids', lambda *_a, **_kw: frozenset())
    monkeypatch.setattr(user_data_deletion, 'purge_finalization_jobs', lambda *_a, **_kw: None)
    client = MagicMock(name='client')
    user_ref = client.collection.return_value.document.return_value
    user_ref.get.return_value.exists = False
    user_ref.collections.return_value = []
    return user_data_deletion.purge_user_subtree(UID, client, MagicMock())


def test_account_wipe_erases_plugin_credentials_in_both_stores(monkeypatch):
    redis, docs, data_plane, log = _stores(monkeypatch)
    _seed(redis, docs, UID)
    _seed(redis, docs, OTHER)

    assert _wipe(monkeypatch, data_plane)['status'] == 'ok'

    assert UID not in docs
    assert not any(key.endswith(f':{UID}') for key in (*redis.strings, *redis.sets))
    # Redis goes first: the plugins service adopts Redis-only values into a missing doc.
    mine = [
        op for op, target in log if target == UID or (isinstance(target, tuple) and f'multion_user_id:{UID}' in target)
    ]
    assert mine == ['redis.delete', 'firestore.delete']
    # Another account's state is untouched.
    assert OTHER in docs and f'notion_crm_api_key:{OTHER}' in redis.strings


def test_repeated_wipe_settles_only_the_deleted_users_counted_installs(monkeypatch):
    redis = fakeredis.FakeRedis()
    db = plugin_user_state.redis_db
    monkeypatch.setattr(db, 'r', redis)
    data_plane = MagicMock()
    assert db.enable_app(UID, 'shared', counted=True)
    assert db.enable_app(OTHER, 'shared', counted=True)
    assert db.enable_app(UID, 'preview', counted=False)
    assert redis.get('plugins:shared:installs') == b'2'
    assert redis.sismember('plugins:shared:counted_installs', UID)

    for _ in range(2):
        assert _wipe(monkeypatch, data_plane)['status'] == 'ok'
        assert db.get_enabled_apps(UID) == []
        assert redis.smembers('plugins:shared:counted_installs') == {OTHER.encode()}
        assert redis.get('plugins:shared:installs') == b'1'
        assert redis.get('plugins:preview:installs') is None
        assert db.is_app_enabled(OTHER, 'shared')


def test_account_wipe_retries_when_plugin_credential_erasure_fails(monkeypatch):
    redis, docs, data_plane, _log = _stores(monkeypatch)
    _seed(redis, docs, UID)
    redis.delete = MagicMock(side_effect=ConnectionError('redis down'))

    with pytest.raises(ConnectionError, match='redis down'):
        _wipe(monkeypatch, data_plane)
    assert UID in docs


def test_export_merges_stores_and_never_returns_credentials_in_clear(monkeypatch):
    redis, docs, data_plane, _log = _stores(monkeypatch)
    # Pre-backfill: Redis alone holds the Multion id; Firestore wins where both hold a field.
    redis.strings[f'multion_user_id:{UID}'] = b'multion-1'
    redis.strings[f'notion_database_id:{UID}'] = b'stale-db'
    docs[UID] = {
        'notion_crm_api_key': 'secret_x',
        'notion_database_id': 'db-1',
        'zapier_user_status': 'enabled',
        'zapier_subscribes': ['https://hooks.zapier.com/1', 'https://hooks.zapier.com/2'],
        'rev': 4,
        'redis_before_digests': ['internal'],
    }

    exported = plugin_user_state.export_plugin_user_state(UID, data_plane)

    assert exported == {
        'notion_crm_api_key': plugin_user_state.REDACTED,
        'notion_database_id': 'db-1',
        'zapier_user_status': 'enabled',
        'multion_user_id': 'multion-1',
        'zapier_subscribes': [plugin_user_state.REDACTED] * 2,
    }


def test_export_of_account_without_plugins_is_empty(monkeypatch):
    _redis, _docs, data_plane, _log = _stores(monkeypatch)
    assert plugin_user_state.export_plugin_user_state(UID, data_plane) == {}
