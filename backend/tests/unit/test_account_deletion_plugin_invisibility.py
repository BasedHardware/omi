"""Unit tests for PR B: hiding and fencing kept plugins_data records of deleted creators.

Verifies post-deletion invisibility, unusability, 503 vs 403 behavior on transient verify_api_key
errors, unchanged live-recording audio_bytes startup, and evidence-immutability write fences.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import HTTPException
import pytest

from database import apps as apps_db
from database import persona_sources, webhook_health
from routers import apps as apps_router
from routers import conversations as conversations_router
from tests.unit.test_oauth_token_async_boundaries import _loaded_oauth_router
from utils import app_integrations
from utils import apps as apps_utils
from utils.retrieval.tools import app_tools

UID = 'synthetic-deleted-creator'
OTHER_UID = 'synthetic-other-user'


def _patch_map(monkeypatch, target, mapping):
    for name, value in mapping.items():
        monkeypatch.setattr(target, name, value)


class _FakeSnapshot:
    def __init__(self, doc_id: str, data):
        self.id = doc_id
        self._data = dict(data) if data is not None else None
        self.exists = self._data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _TransactionalFakeFirestore:
    """In-memory Firestore fake supporting transactional get/update/set."""

    _supports_transactions = True

    def __init__(self) -> None:
        self.docs: dict[tuple[str, str], dict] = {}

    def transaction(self):
        return _FakeTransaction(self)

    def collection(self, name: str):
        return _FakeCollection(self, name)


class _FakeTransaction:
    def __init__(self, store: _TransactionalFakeFirestore) -> None:
        self._store = store
        self._max_attempts = 1
        self._read_only = False
        self._id = b'fake-txn'

    def _begin(self, retry_id=None):
        return None

    def _commit(self):
        return None

    def _rollback(self):
        return None

    def _clean_up(self):
        return None

    @property
    def in_progress(self) -> bool:
        return True

    def get(self, ref):
        return ref.get(transaction=self)

    def set(self, ref, data, merge: bool = False):
        ref.set(data, merge=merge)

    def update(self, ref, data):
        ref.update(data)

    def create(self, ref, data):
        ref.set(data, merge=False)

    def delete(self, ref):
        ref.delete()


class _FakeCollection:
    def __init__(self, store: _TransactionalFakeFirestore, name: str) -> None:
        self._store = store
        self._name = name

    def document(self, doc_id: str):
        return _FakeDocumentRef(self._store, self._name, doc_id)


class _FakeDocumentRef:
    def __init__(self, store: _TransactionalFakeFirestore, collection: str, doc_id: str) -> None:
        self._store = store
        self._collection = collection
        self.id = doc_id

    def get(self, transaction=None):
        return _FakeSnapshot(self.id, self._store.docs.get((self._collection, self.id)))

    def set(self, data, merge: bool = False):
        key = (self._collection, self.id)
        if merge and key in self._store.docs:
            self._store.docs[key] = {**self._store.docs[key], **dict(data)}
        else:
            self._store.docs[key] = dict(data)

    def update(self, data):
        key = (self._collection, self.id)
        existing = self._store.docs.get(key)
        if existing is None:
            raise RuntimeError('missing doc')
        self._store.docs[key] = {**existing, **dict(data)}

    def delete(self):
        self._store.docs.pop((self._collection, self.id), None)


def test_ownerless_app_visibility_for_signed_out_visitors(monkeypatch):
    """Only approved public records are visible to signed-out callers."""
    monkeypatch.setattr(apps_utils, 'is_tester', lambda _u: False)
    monkeypatch.setattr(apps_utils, 'can_tester_access_app', lambda _u, _a: False)

    public_unapproved = {'id': 'pub-unapproved', 'uid': None, 'private': False, 'approved': False}
    public_approved = {'id': 'pub-approved', 'uid': None, 'private': False, 'approved': True}
    private_ownerless = {'id': 'priv-ownerless', 'uid': None, 'private': True, 'approved': False}

    assert apps_utils.marketplace_record_for_viewer(public_unapproved, None) is None
    assert apps_utils.marketplace_record_for_viewer(public_approved, None) == public_approved
    assert apps_utils.marketplace_record_for_viewer(private_ownerless, None) is None
    # Signed-in non-tester also cannot see an ownerless private doc.
    assert apps_utils.marketplace_record_for_viewer(private_ownerless, OTHER_UID) is None


def test_verify_api_key_rejects_deleted_creator_and_returns_503_on_transient_error(monkeypatch):
    active_app = {'id': 'active-app', 'uid': OTHER_UID, 'private': False, 'approved': True}
    deleted_app = {'id': 'kept-app', 'uid': UID, 'private': True, 'approved': False}
    db_reads: list[str] = []

    def _fake_db_read(aid: str):
        db_reads.append(aid)
        return {'active-app': active_app, 'kept-app': deleted_app}.get(aid)

    _patch_map(
        monkeypatch,
        apps_utils,
        {
            'get_api_key_by_hash_db': lambda aid, _h: {'id': 'k1'} if aid in ('active-app', 'kept-app') else None,
            'get_app_cache_by_id': lambda aid: active_app if aid == 'active-app' else None,
            'get_app_by_id_db': _fake_db_read,
            'account_deletion_blocks_user_work': lambda u, **kwargs: u == UID,
        },
    )

    # 1) Invalid key returns False with zero extra app reads.
    assert apps_utils.verify_api_key('unknown-app', 'sk_bad') is False
    assert db_reads == []

    # 2) Valid key on Redis-cached active app succeeds with zero Firestore app reads.
    assert apps_utils.verify_api_key('active-app', 'sk_good') is True
    assert db_reads == []

    # 3) Valid key on cache-miss confirmed deleted creator returns False (403 Invalid API key at callers).
    assert apps_utils.verify_api_key('kept-app', 'sk_good') is False
    assert db_reads == ['kept-app']

    # 4) Transient deletion-authority outage raises HTTP 503 (never false 403 Invalid API key).
    monkeypatch.setattr(
        apps_utils,
        'account_deletion_blocks_user_work',
        lambda _u: (_ for _ in ()).throw(RuntimeError('firestore timeout')),
    )
    with pytest.raises(HTTPException) as auth_exc:
        apps_utils.verify_api_key('active-app', 'sk_good')
    assert auth_exc.value.status_code == 503

    # 5) Transient Firestore app read error on cache miss also raises HTTP 503.
    monkeypatch.setattr(apps_utils, 'get_app_cache_by_id', lambda _aid: None)
    monkeypatch.setattr(
        apps_utils,
        'get_app_by_id_db',
        lambda _aid: (_ for _ in ()).throw(RuntimeError('firestore unavailable')),
    )
    with pytest.raises(HTTPException) as db_exc:
        apps_utils.verify_api_key('active-app', 'sk_good')
    assert db_exc.value.status_code == 503


def test_audio_bytes_startup_unchanged_and_send_path_blocks_deleted_creator(monkeypatch):
    """is_audio_bytes_app_enabled keeps the lightweight count query; send path already filters deleted creators."""
    count_calls: list[list[str]] = []

    def _forbid(*_a, **_kw):
        raise AssertionError('startup audio_bytes check must not call get_available_apps or deletion authority')

    _patch_map(
        monkeypatch,
        apps_utils,
        {
            'get_enabled_apps': lambda _u: ['kept-audio-app'],
            'get_audio_apps_count': lambda ids: (count_calls.append(list(ids)), 1)[1],
            'get_available_apps': _forbid,
            'account_deletion_blocks_user_work': _forbid,
        },
    )
    monkeypatch.setattr(apps_utils.app_state, 'get_app_grants', lambda uid, ids: {})
    assert apps_utils.is_audio_bytes_app_enabled(OTHER_UID) is True
    assert count_calls.pop() == ['kept-audio-app']
    monkeypatch.setattr(apps_utils.app_state, 'get_app_grants', lambda uid, ids: {'kept-audio-app': set()})
    assert apps_utils.is_audio_bytes_app_enabled(OTHER_UID) is False
    monkeypatch.setattr(
        apps_utils.app_state,
        'get_app_grants',
        lambda uid, ids: {'kept-audio-app': {'capability:external_integration', 'trigger:audio_bytes'}},
    )
    assert apps_utils.is_audio_bytes_app_enabled(OTHER_UID) is True
    assert count_calls == [['kept-audio-app']]

    # At the actual send boundary (_async_trigger_realtime_audio_bytes), get_available_apps(enabled_only=True)
    # already runs active_app_creator_records and drops any kept app whose creator is deletion-blocked.
    kept_audio_app = {
        'id': 'kept-audio-app',
        'uid': UID,
        'name': 'Kept Audio App',
        'description': 'd',
        'category': 'other',
        'capabilities': ['external_integration'],
        'private': False,
        'approved': True,
        'external_integration': {'triggers_on': 'audio_bytes', 'webhook_url': 'https://example.com/hook'},
    }
    monkeypatch.undo()
    _patch_map(
        monkeypatch,
        apps_utils,
        {
            'get_memory_cache': lambda: SimpleNamespace(get_or_fetch=lambda _k, fn, ttl=30: fn()),
            'get_enabled_apps': lambda _u: ['kept-audio-app'],
            'get_public_approved_apps_cached_db': lambda: [kept_audio_app],
            'current_app_records': lambda ids: [kept_audio_app],
            'get_apps_installs_count': lambda ids: {},
            'get_private_apps': lambda _u: [],
            'get_public_unapproved_apps': lambda _u: [],
            'get_apps_for_tester_db': lambda _u: [],
            'account_deletion_blocks_user_work': lambda u, **kwargs: u == UID,
            'is_tester': lambda _u: False,
        },
    )

    async def _passthrough(_exec, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    post_spy = MagicMock()
    _patch_map(
        monkeypatch,
        app_integrations,
        {
            'run_blocking': _passthrough,
            'get_pinned_delivery_client': lambda: SimpleNamespace(post=post_spy),
            'get_pinned_keepalive_client': lambda _host='': SimpleNamespace(post=post_spy),
        },
    )
    result = asyncio.run(app_integrations._async_trigger_realtime_audio_bytes(OTHER_UID, 16000, bytearray(b'\x00\x01')))
    assert result == {}
    post_spy.assert_not_called()


def test_kept_record_is_invisible_and_unusable_across_product_surfaces(monkeypatch):
    deleted_app = {
        'id': 'kept-app-1',
        'uid': UID,
        'name': 'Kept Private App',
        'description': 'secret',
        'category': 'other',
        'capabilities': ['chat', 'external_integration'],
        'private': True,
        'approved': False,
        'disabled': False,
        'external_integration': {
            'app_home_url': 'https://example.com',
            'mcp_server_url': 'https://mcp.example.com',
            'mcp_oauth_tokens': {'client_id': 'c', 'redirect_uri': 'https://cb', 'token_endpoint': 'https://tok'},
        },
        'chat_tools': [
            {
                'name': 'secret_tool',
                'description': 'secret tool',
                'endpoint': 'https://example.com/tool',
            }
        ],
    }
    deleted_persona = {
        'id': 'kept-persona-1',
        'uid': UID,
        'name': 'Deleted User Persona',
        'username': 'deletedhandle',
        'persona_prompt': 'CONFIDENTIAL PROMPT',
        'private': True,
        'approved': False,
        'capabilities': ['persona'],
        'category': 'personality-emulation',
    }

    _patch_map(
        monkeypatch,
        apps_utils,
        {
            'account_deletion_blocks_user_work': lambda u, **kwargs: u == UID,
            'is_tester': lambda _u: True,
            'can_tester_access_app': lambda _u, _a: True,
            'get_tester_allowed_app_ids': lambda _u: {'kept-app-1'},
            'get_app_cache_by_id': lambda aid: deleted_app if aid == 'kept-app-1' else None,
            'get_app_by_id_db': lambda aid: deleted_app if aid == 'kept-app-1' else None,
            'get_persona_by_uid_db': lambda u: deleted_persona if u == UID else None,
            'get_persona_by_username_db': lambda _u: deleted_persona,
        },
    )

    assert apps_utils.get_available_app_by_id('kept-app-1', OTHER_UID) is None
    assert apps_utils.get_available_app_by_id('kept-app-1', UID) is None
    assert apps_utils.get_available_app_by_id('kept-app-1', None) is None
    assert apps_utils.get_persona_by_uid(UID) is None

    async def _passthrough(_exec, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def _fake_twitter_profile(_h: str):
        return SimpleNamespace(
            name='n', profile='h', rest_id='1', avatar='a', desc='d', friends=0, sub_count=0, id='1', status='ok'
        )

    prompt_called = MagicMock(return_value='leaked')
    _patch_map(
        monkeypatch,
        apps_router,
        {
            'get_app_by_id_db': lambda aid: deleted_app if aid == 'kept-app-1' else None,
            'get_app_reviews': lambda _aid: {'u1': {'uid': 'u1', 'score': 5, 'review': 'should not show'}},
            'require_generated_compute': lambda *_a: None,
            'generate_persona_intro_message': prompt_called,
            'run_blocking': _passthrough,
            'consume_mcp_oauth_state': lambda _s: ('kept-app-1', UID),
            'get_twitter_profile': _fake_twitter_profile,
            'get_user_persona_by_uid': lambda _u: None,
            'get_persona_by_twitter_handle_db': lambda _h: deleted_persona,
        },
    )
    assert apps_router.app_reviews('kept-app-1') == []
    assert apps_router.get_twitter_initial_message('deletedhandle', uid=OTHER_UID) == {'message': ''}
    prompt_called.assert_not_called()
    profile_resp = asyncio.run(apps_router.get_twitter_profile_data('deletedhandle', uid=OTHER_UID))
    assert profile_resp.get('persona_id') is None
    assert profile_resp.get('persona_username') is None
    assert asyncio.run(apps_router.mcp_oauth_callback(code='c', state='s')).status_code == 404

    _patch_map(
        monkeypatch,
        app_tools,
        {
            'get_enabled_apps': lambda _u: ['kept-app-1'],
            'get_app_by_id_db': lambda aid: deleted_app if aid == 'kept-app-1' else None,
        },
    )
    assert app_tools.load_app_tools(OTHER_UID) == []

    with pytest.raises(HTTPException) as reprocess_exc:
        _patch_map(
            monkeypatch,
            __import__('database.apps', fromlist=['get_app_by_id_db']),
            {'get_app_by_id_db': lambda _a: deleted_app},
        )
        conversations_router._validate_reprocess_app_selection(OTHER_UID, 'kept-app-1')
    assert reprocess_exc.value.status_code == 404

    with _loaded_oauth_router() as (oauth_mod, _fb, _apps_db):
        oauth_mod.get_available_app_by_id = apps_utils.get_available_app_by_id
        with pytest.raises(HTTPException) as auth_exc:
            oauth_mod.oauth_authorize(MagicMock(), app_id='kept-app-1')
        assert auth_exc.value.status_code == 404
        with pytest.raises(HTTPException) as tok_exc:
            asyncio.run(
                oauth_mod.oauth_token(
                    firebase_id_token='tok',
                    app_id='kept-app-1',
                    state=None,
                    csrf_token='csrf',
                    oauth_csrf_cookie='csrf',
                )
            )
        assert tok_exc.value.status_code == 404


def test_admin_routes_and_verify_ownership_honor_deletion_fence(monkeypatch):
    deleted_app = {'id': 'kept-app-1', 'uid': UID, 'name': 'Kept', 'private': False, 'approved': False}
    deleted_persona = {'id': 'kept-persona-1', 'uid': UID, 'name': 'Kept P', 'username': 'keptuser', 'private': True}
    active_app = {'id': 'active-app-1', 'uid': OTHER_UID, 'name': 'Active', 'private': False, 'approved': False}

    async def _passthrough(_exec, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    _patch_map(monkeypatch, apps_utils, {'account_deletion_blocks_user_work': lambda u, **_kw: u == UID})
    _patch_map(
        monkeypatch,
        apps_router,
        {
            'has_valid_admin_key': lambda _k: True,
            'get_unapproved_public_apps_db': lambda **_kw: [deleted_app, active_app],
            'get_app_by_id_db': lambda aid: deleted_app if aid == 'kept-app-1' else None,
            'get_persona_by_id_db': lambda pid: deleted_persona if pid == 'kept-persona-1' else None,
            'get_personas_by_username_db': lambda _u: [deleted_persona],
            'run_blocking': _passthrough,
            'get_user_from_uid': lambda _u: {'uid': OTHER_UID},
            'auth': SimpleNamespace(
                get_user=lambda _u: SimpleNamespace(provider_data=[SimpleNamespace(provider_id='google.com')])
            ),
            'consume_mcp_oauth_state': lambda _s: ('kept-app-1', OTHER_UID),
        },
    )
    monkeypatch.setattr(apps_utils, 'active_creator_ids', lambda owners: owners - {UID})
    mod_store = _TransactionalFakeFirestore()
    mod_store.docs[('account_deletions', UID)] = {'wipe_status': 'completed'}
    mod_store.docs[('plugins_data', 'kept-app-1')] = dict(deleted_app)
    mod_store.docs[('plugins_data', 'kept-persona-1')] = dict(deleted_persona)
    _patch_map(monkeypatch, apps_db, {'get_firestore_client': lambda: mod_store})

    unapproved = apps_router.get_unapproved_public_apps(response=MagicMock(), secret_key='adm')
    assert [a['id'] for a in unapproved] == ['active-app-1']

    for call in (
        lambda: apps_router.set_app_popular('kept-app-1', value=True, secret_key='adm'),
        lambda: apps_router.approve_app('kept-app-1', UID, SimpleNamespace(method='POST'), secret_key='adm'),
        lambda: apps_router.reject_app('kept-app-1', UID, SimpleNamespace(method='POST'), secret_key='adm'),
        lambda: apps_router.delete_persona('kept-persona-1', secret_key='adm'),
        lambda: apps_router.get_personas('keptuser', secret_key='adm'),
    ):
        with pytest.raises(HTTPException) as exc_info:
            call()
        assert exc_info.value.status_code == 404
    assert ('plugins_data', 'kept-persona-1') in mod_store.docs
    assert 'is_popular' not in mod_store.docs[('plugins_data', 'kept-app-1')]
    assert mod_store.docs[('plugins_data', 'kept-app-1')]['approved'] is False

    # _apply_discovered_tools re-checks creator deletion fresh before writing.
    update_spy = MagicMock()
    monkeypatch.setattr(apps_router, 'update_app_in_db', update_spy)
    with pytest.raises(HTTPException) as tools_exc:
        asyncio.run(apps_router._apply_discovered_tools(deleted_app, {'id': 'kept-app-1', 'chat_tools': []}))
    assert tools_exc.value.status_code == 404
    update_spy.assert_not_called()

    with pytest.raises(HTTPException) as verify_exc:
        asyncio.run(
            apps_router.verify_twitter_ownership_tweet(
                username='other', handle='other', uid=OTHER_UID, persona_id='kept-persona-1'
            )
        )
    assert verify_exc.value.status_code == 404
    assert asyncio.run(apps_router.mcp_oauth_callback(code='c', state='s')).status_code == 404


def test_reclaimed_persona_lookups_split_plane_and_background_writers(monkeypatch, caplog):
    fake_db = MagicMock()
    older_deleted_doc = SimpleNamespace(
        id='01OLD_DELETED',
        to_dict=lambda: {'uid': UID, 'username': 'keptuser', 'name': 'Deleted'},
    )
    newer_active_doc = SimpleNamespace(
        id='02NEW_ACTIVE',
        to_dict=lambda: {'uid': OTHER_UID, 'username': 'keptuser', 'name': 'Reclaimed'},
    )
    fake_db.collection.return_value.where.return_value.limit.return_value.get.return_value = [
        older_deleted_doc,
        newer_active_doc,
    ]
    _patch_map(
        monkeypatch,
        apps_db,
        {'db': fake_db, 'account_deletion_blocks_user_work': lambda u, **_kw: u == UID},
    )
    assert apps_db.persona_username_owners_db('keptuser') == {OTHER_UID}
    assert apps_db.get_persona_by_username_db('keptuser')['uid'] == OTHER_UID
    assert apps_db.get_persona_by_twitter_handle_db('keptuser')['id'] == '02NEW_ACTIVE'
    assert apps_db.get_persona_by_username_twitter_handle_db('keptuser', 'keptuser')['id'] == '02NEW_ACTIVE'

    from google.cloud import firestore as gcp_firestore

    class _FakeComputeClient(gcp_firestore.Client):
        def __init__(self) -> None:
            pass

    data_plane_marker_client = _TransactionalFakeFirestore()
    _patch_map(
        monkeypatch,
        apps_db,
        {
            'account_deletion_firestore_client': lambda: data_plane_marker_client,
            'account_deletion_blocks_user_work': lambda u, *, firestore_client=None, fresh=False: (
                u == UID and firestore_client is data_plane_marker_client and fresh is True
            ),
        },
    )
    assert apps_db.is_creator_deletion_blocked_for_write(UID, client=_FakeComputeClient()) is True
    assert apps_db.is_creator_deletion_blocked_for_write(OTHER_UID, client=_FakeComputeClient()) is False
    # Lazy Firestore proxy unwraps to get_firestore_client() before split-plane check.
    monkeypatch.setattr(apps_db, 'get_firestore_client', lambda: _FakeComputeClient())
    assert apps_db.is_creator_deletion_blocked_for_write(UID, client=apps_db.db) is True

    store = _TransactionalFakeFirestore()
    store.docs[('account_deletions', UID)] = {'wipe_status': 'completed'}
    store.docs[('plugins_data', 'kept-persona-1')] = {
        'id': 'kept-persona-1',
        'uid': UID,
        'description': 'original',
        'capabilities': ['persona'],
    }
    store.docs[('plugins_data', 'kept-app-1')] = {
        'id': 'kept-app-1',
        'uid': UID,
        'external_integration': {
            'mcp_oauth_tokens': {'access_token': 'a1', 'refresh_token': 'r1', 'code_verifier': 'v1'}
        },
    }
    monkeypatch.setattr(persona_sources, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(apps_db, 'get_firestore_client', lambda: store)
    assert persona_sources._save('kept-persona-1', UID, lambda _c: {'description': 'mutated'}) is None
    assert store.docs[('plugins_data', 'kept-persona-1')]['description'] == 'original'

    committed, tokens = apps_db.commit_mcp_oauth_token_refresh(
        'kept-app-1',
        expected_refresh_token='r1',
        refreshed_tokens={'access_token': 'new', 'refresh_token': 'r2'},
        expected_uid=UID,
        firestore_client=store,
    )
    assert (committed, tokens) == (False, None)
    assert (
        store.docs[('plugins_data', 'kept-app-1')]['external_integration']['mcp_oauth_tokens']['refresh_token'] == 'r1'
    )
    assert (
        apps_db.complete_mcp_oauth_authorization(
            'kept-app-1',
            UID,
            {'code_verifier': 'v1', 'access_token': 'new'},
            'https://mcp.example.com',
            [],
            firestore_client=store,
        )
        is False
    )
    assert apps_db.mark_mcp_sign_in_required('kept-app-1', UID, 'a1', 'r1', firestore_client=store) is False
    assert apps_db.set_mcp_code_verifier('kept-app-1', 'v2', firestore_client=store) is False
    assert (
        apps_db.save_verified_twitter_persona(
            UID, 'new-persona-1', {'uid': UID, 'capabilities': ['persona']}, create=True
        )
        is False
    )
    assert ('plugins_data', 'new-persona-1') not in store.docs
    assert apps_db.save_verified_twitter_persona(UID, 'kept-persona-1', {'twitter': {'handle': 'h'}}) is False
    assert 'twitter' not in store.docs[('plugins_data', 'kept-persona-1')]

    _patch_map(monkeypatch, webhook_health, {'db': store})
    with caplog.at_level('INFO', logger='database.webhook_health'):
        webhook_health.disable_app_in_firestore('kept-app-1', 'timeout', 72)
    assert 'disabled' not in store.docs[('plugins_data', 'kept-app-1')]
    wh_logs = '\n'.join(r.getMessage() for r in caplog.records if r.name == 'database.webhook_health')
    assert 'owner_hash=' in wh_logs
    assert 'kept-app-1' not in wh_logs
    assert UID not in wh_logs
