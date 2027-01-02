import json
from copy import deepcopy
from unittest.mock import Mock

import fakeredis
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.datetime_helpers import DatetimeWithNanoseconds

from database import _client, apps, marketplace_drafts as drafts, persona_sources, redis_db
from routers import apps as routes
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from utils import apps as service

PARENT = ('plugins_data', 'one')
DRAFT = ('marketplace_drafts', 'one')
APP = dict(
    id='one',
    uid='owner',
    private=False,
    approved=True,
    status='approved',
    name='Live',
    description='Notes',
    author='Owner',
    image='old',
    category='work',
    capabilities=['chat'],
    chat_prompt='published',
)
STAMP = '2026-12-15T00:00:00.123456789Z'


@pytest.fixture
def db(monkeypatch):
    db = StrictFirestore({PARENT: deepcopy(APP), ('testers', 'tester'): {'apps': ['one']}})
    monkeypatch.setattr(
        StrictFirestoreSnapshot, 'update_time', DatetimeWithNanoseconds.from_rfc3339(STAMP), raising=False
    )
    monkeypatch.setattr(_client, '_firestore_client', db)
    monkeypatch.setattr(service, 'get_app_by_id_db', lambda key: deepcopy(db.rows.get(('plugins_data', key))))
    monkeypatch.setattr(service, 'account_deletion_blocks_user_work', lambda uid, *, fresh=False: False)
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis())
    return db


def view(uid):
    return service.get_available_app_by_id('one', uid)


def version(db):
    return drafts._version(db.collection('plugins_data').document('one').get(), db.rows[PARENT])


@pytest.mark.parametrize('field', sorted(drafts.FIELDS))
def test_edit_and_visibility_use_same_baseline(db, field):
    value = {
        'chat_tools': [{'endpoint': 'https://example.invalid'}],
        'external_integration': {'chat_tools_manifest_url': 'https://example.invalid/tools'},
        'thumbnails': ['new'],
        'capabilities': ['chat', 'proactive_notification'],
        'proactive_notification': {'scopes': ['user_chat', 'user_context']},
    }.get(field, 'new')
    apps.update_app_visibility_in_db('one', True)
    assert DRAFT not in db.rows and view('other') is None
    apps.update_app_visibility_in_db('one', False)
    assert DRAFT not in db.rows and view('other')['approved']
    apps.update_app_in_db({'id': 'one', field: value})
    assert view('owner')[field] == view('tester')[field] == value
    assert view('other').get(field) == APP.get(field)
    assert db.rows[PARENT]['approved'] and db.rows[PARENT].get(field) == APP.get(field)
    apps.update_app_visibility_in_db('one', True)
    assert db.rows[DRAFT]['status'] == 'private'
    apps.update_app_visibility_in_db('one', False)
    assert db.rows[DRAFT]['status'] == 'under-review'
    assert apps.apply_versioned_app_review('one', 'owner', True, version(db))
    assert view('other')[field] == value and DRAFT not in db.rows


PHONE_INTEGRATION = {
    'triggers_on': 'memory_creation',
    'webhook_url': 'https://example.invalid/hook',
    'setup_completed_url': '',
    'setup_instructions_file_path': '',
    'app_home_url': 'https://example.invalid',
    'auth_steps': [],
    'actions': [{'action': 'create_conversation'}],
}


@pytest.mark.parametrize(
    'change,reviewed',
    [
        ({}, False),
        ({'setup_completed_url': None, 'chat_messages_enabled': False, 'is_instructions_url': True}, False),
        ({'app_home_url': ''}, True),
        ({'actions': []}, True),
        ({'is_instructions_url': False}, True),
        ({'setup_completed_url': 'https://example.invalid/done'}, True),
    ],
)
def test_empty_boxes_are_not_a_change(db, change, reviewed):
    db.rows[PARENT].update(external_integration=dict(PHONE_INTEGRATION), memory_prompt='')
    filled = {key: value for key, value in PHONE_INTEGRATION.items() if value}
    apps.update_app_in_db({'id': 'one', 'thumbnails': [], 'external_integration': {**filled, **change}})
    assert (DRAFT in db.rows) is reviewed
    assert db.rows[PARENT]['external_integration'] == PHONE_INTEGRATION


def test_turning_push_off_is_a_change_for_an_app_without_the_setting(db):
    stored = {**PHONE_INTEGRATION, 'chat_messages_enabled': True}
    db.rows[PARENT]['external_integration'] = stored
    apps.update_app_in_db({'id': 'one', 'external_integration': {**stored, 'chat_messages_notify': True}})
    assert DRAFT not in db.rows
    apps.update_app_in_db({'id': 'one', 'external_integration.chat_messages_notify': False})
    assert db.rows[DRAFT]['fields']['external_integration']['chat_messages_notify'] is False


@pytest.mark.parametrize(
    'key,value', [('app_id', 'other'), ('uid', 'other'), ('revision', 77), ('baseline_revision', 77)]
)
def test_mismatch_has_no_writes(db, key, value):
    apps.update_app_in_db({'id': 'one', 'name': 'candidate'})
    seen = version(db)
    db.rows[PARENT if key == 'baseline_revision' else DRAFT][key] = value
    before = deepcopy(db.rows)
    assert apps.apply_versioned_app_review('one', 'owner', True, seen) is None
    assert not db.transactions[-1].has_written and db.rows == before


def test_deleted_creator_cannot_be_promoted(db):
    apps.update_app_in_db({'id': 'one', 'name': 'Pending'})
    db.rows[('account_deletions', 'owner')] = {'wipe_status': 'completed'}
    before = deepcopy(db.rows)
    assert apps.apply_versioned_app_review('one', 'owner', True, version(db)) is None
    assert db.rows == before


def test_reject_revert_and_metadata(db):
    redis_db.enable_app('other', 'one', True)
    apps.update_app_in_db({'id': 'one', 'chat_prompt': 'candidate'})
    assert apps.apply_versioned_app_review('one', 'owner', False, version(db))
    assert db.rows[PARENT]['chat_prompt'] == 'published'
    assert redis_db.is_app_enabled('other', 'one') and view('other')['chat_prompt'] == 'published'
    assert view('tester')['status'] == 'rejected'
    apps.update_app_in_db({'id': 'one', 'price': 2})
    assert view('other')['price'] == 2 and view('owner')['status'] == 'rejected'
    apps.update_app_in_db({'id': 'one', 'chat_prompt': 'published'})
    assert DRAFT not in db.rows


@pytest.mark.parametrize('state', ['rejected', 'under-review'])
def test_legacy_admission_and_first_write(db, state):
    db.rows[PARENT].update(approved=False, status=state)
    assert view('other') is None
    assert view('tester')['name'] == view('owner')['name'] == 'Live'
    apps.update_app_in_db({'id': 'one', 'email': 'owner@example.invalid'})
    assert 'name' not in db.rows[PARENT] and db.rows[DRAFT]['status'] == state
    assert view('other') is None and view('tester')['name'] == 'Live'


def test_first_publication_and_tester_execution(db, monkeypatch):
    del db.rows[PARENT]
    apps.add_app_to_db({**APP, 'private': True, 'approved': False})
    assert db.rows[DRAFT]['status'] == 'private' and 'chat_prompt' not in db.rows[PARENT]
    apps.update_app_visibility_in_db('one', False)
    assert not db.rows[PARENT]['approved'] and db.rows[DRAFT]['status'] == 'under-review'
    api = FastAPI()
    api.include_router(routes.router)
    monkeypatch.setattr(routes, 'record_product_event', Mock())
    monkeypatch.setattr(routes, 'get_specific_user_review', Mock(return_value=None))
    monkeypatch.setattr(routes, 'set_app_review', Mock())
    with TestClient(api) as client:
        for uid, install, review in [('other', 404, 404), ('owner', 200, 403), ('tester', 200, 200)]:
            api.dependency_overrides[routes.auth.get_current_user_uid] = lambda: uid
            assert client.post('/v1/apps/enable?app_id=one').status_code == install
            assert client.post('/v1/apps/review?app_id=one', json={'score': 4}).status_code == review
    assert redis_db.get_enabled_apps('tester') == ['one']
    assert service.get_available_app_model_by_id('one', 'tester').chat_prompt == 'published'
    assert not redis_db.r.exists('plugins:one:installs')
    assert apps.apply_versioned_app_review('one', 'owner', False, version(db))
    assert redis_db.is_app_enabled('tester', 'one') and redis_db.disable_app('tester', 'one')


def test_atomic_accounting_survives_role_changes(db):
    count = 'plugins:one:installs'
    redis_db.r.set(count, 9)
    redis_db.r.sadd('users:legacy:enabled_plugins', 'one')
    assert redis_db.disable_app('legacy', 'one')
    for first in [True, False]:
        assert redis_db.enable_app('user', 'one', first)
        assert not redis_db.enable_app('user', 'one', not first)
        assert int(redis_db.r.get(count)) == 9 + int(first)
        assert redis_db.disable_app('user', 'one')
        assert not redis_db.disable_app('user', 'one')
        assert int(redis_db.r.get(count)) == 9


def test_credentials_stay_on_parent(db):
    db.rows[PARENT]['external_integration'] = {
        'mcp_server_url': 'https://a.invalid',
        'mcp_oauth_tokens': {'client_id': 'id'},
    }
    apps.update_app_in_db({'id': 'one', 'name': 'new'})
    assert 'mcp_oauth_tokens' not in db.rows[DRAFT]['fields']['external_integration']
    assert apps.apply_versioned_app_review('one', 'owner', True, version(db))
    assert db.rows[PARENT]['external_integration']['mcp_oauth_tokens']['client_id'] == 'id'


def test_mixed_queue_and_stale_review(db):
    apps.update_app_in_db({'id': 'one', 'name': 'Submission'})
    legacy = StrictFirestoreSnapshot({**APP, 'id': 'legacy', 'approved': False, 'status': 'under-review'})
    legacy.id = 'legacy'
    client = Mock()
    candidate = StrictFirestoreSnapshot(db.rows[DRAFT])
    candidate.id = 'one'
    client.collection.return_value.where.return_value.stream.return_value = [candidate]
    parent = StrictFirestoreSnapshot(db.rows[PARENT])
    parent.id = 'one'
    client.get_all.return_value = [parent]
    rows = drafts.queue(client, [legacy], True)
    assert [r['name'] for r in rows] == ['Live', 'Submission']
    assert 'fields' not in rows[1]
    apps.update_app_in_db({'id': 'one', 'name': 'Replacement'})
    assert not apps.apply_versioned_app_review('one', 'owner', True, rows[1]['review_version'])
    assert db.rows[PARENT]['name'] == 'Live' and view('tester')['name'] == 'Replacement'


def test_replaced_server_waits_for_promotion(db, monkeypatch):
    db.rows[PARENT]['external_integration'] = {
        'mcp_server_url': 'https://a.invalid',
        'mcp_oauth_tokens': {'client_id': 'id', 'redirect_uri': 'https://a.invalid/return'},
    }
    apps.update_app_in_db({'id': 'one', 'external_integration': {'mcp_server_url': 'https://b.invalid'}})
    monkeypatch.setattr(routes, 'get_app_by_id_db', service.get_app_by_id_db)
    api = FastAPI()
    api.include_router(routes.router)
    api.dependency_overrides[routes.auth.get_current_user_uid] = lambda: 'owner'
    with TestClient(api) as client:
        assert client.post('/v1/apps/one/mcp/authorize').status_code == 409
    assert view('other')['external_integration']['mcp_server_url'] == 'https://a.invalid'
    assert apps.apply_versioned_app_review('one', 'owner', True, version(db))
    assert db.rows[PARENT]['external_integration'] == {'mcp_server_url': 'https://b.invalid'}


def test_legacy_private_mcp_requires_first_review_but_republication_keeps_baseline(db):
    db.rows[PARENT].update(private=True, external_integration={'mcp_server_url': 'https://a.invalid'})
    publish = {'id': 'one', 'private': False, 'approved': False, 'status': 'under-review'}
    apps.update_app_in_db(publish)
    assert view('other') is None and db.rows[DRAFT]['status'] == 'under-review'
    assert apps.apply_versioned_app_review('one', 'owner', True, version(db))
    apps.update_app_visibility_in_db('one', True)
    apps.update_app_in_db(publish)
    assert view('other')['approved'] and DRAFT not in db.rows


def test_default_and_model_reads_ignore_stale_parent_and_marker(db, monkeypatch):
    redis_db.set_app_cache_by_id('one', APP)
    blocked = set()
    monkeypatch.setattr(service, 'account_deletion_blocks_user_work', lambda uid, *, fresh: fresh and uid in blocked)
    assert view('other')['name'] == 'Live'
    db.rows[PARENT]['private'] = True
    assert view('other') is None
    assert service.get_available_app_model_by_id('one', 'other') is None
    assert view('tester')['name'] == 'Live'
    del db.rows[('testers', 'tester')]
    assert view('tester') is None
    db.rows[PARENT]['private'] = False
    db.rows[PARENT]['approved'] = False
    assert view('other') is None
    db.rows[PARENT]['approved'] = True
    blocked.add('owner')
    assert view('other') is None
    blocked.clear()
    del db.rows[PARENT]
    assert view('other') is None
    assert redis_db.get_app_cache_by_id('one') == APP


def test_batch_deletion_checks_use_data_plane_and_require_a_reply(monkeypatch):
    client = Mock()
    monkeypatch.setattr(apps, 'account_deletion_firestore_client', lambda: client)
    snapshots = []
    for uid, status in [('active', None), ('pending', 'pending_deletion'), ('restored', 'cancelled'), ('invalid', '')]:
        doc = Mock(id=uid, exists=status is not None)
        doc.to_dict.return_value = {'wipe_status': status} if doc.exists else None
        snapshots.append(doc)
    client.get_all.return_value = snapshots
    assert apps.active_creator_ids({'active', 'pending', 'restored', 'invalid', 'missing'}) == {'active', 'restored'}
    client.collection.assert_called_once_with('account_deletions')
    client.get_all.side_effect = RuntimeError('authority unavailable')
    assert service.active_app_creator_records([{'uid': 'active'}, {'uid': 'pending'}]) == []


def test_persona_notification_edit_waits_for_review(db, monkeypatch):
    monkeypatch.setattr(routes, 'upsert_app_payment_link', Mock())
    monkeypatch.setattr(routes, '_invalidate_catalog_update', Mock())
    db.rows[PARENT].update(capabilities=['persona'], persona_prompt='original')
    edit = {'capabilities': ['persona', 'proactive_notification'], 'proactive_notification': {'scopes': ['user_chat']}}
    routes.update_app('one', json.dumps(edit), file=None, uid='owner')
    assert view('other')['capabilities'] == ['persona']
    assert 'proactive_notification' not in db.rows[PARENT]
    assert view('tester')['proactive_notification'] == edit['proactive_notification']
    db.rows[PARENT]['persona_prompt'] = 'rebuilt'
    assert apps.apply_versioned_app_review('one', 'owner', True, version(db))
    assert view('other')['proactive_notification'] == edit['proactive_notification']
    assert db.rows[PARENT]['persona_prompt'] == 'rebuilt'


def test_persona_scope_only_rejection_keeps_approved_scopes(db):
    original = {'scopes': ['user_chat']}
    db.rows[PARENT].update(capabilities=['persona', 'proactive_notification'], proactive_notification=original)
    changed = {'scopes': ['user_chat', 'user_context']}
    persona_sources.save_persona_edit('one', 'owner', {'proactive_notification': changed})
    assert view('owner')['proactive_notification'] == changed
    assert view('other')['proactive_notification'] == original
    assert apps.apply_versioned_app_review('one', 'owner', False, version(db))
    assert view('other')['proactive_notification'] == original
    assert view('owner')['status'] == 'rejected'


def test_promotion_preserves_each_accounts_grant(db, monkeypatch):
    from models.app_access import requested_access

    monkeypatch.setattr(routes, 'upsert_app_payment_link', Mock())
    monkeypatch.setattr(routes, '_invalidate_catalog_update', Mock())
    original = {
        'capabilities': ['chat', 'external_integration'],
        'external_integration': {'actions': [{'action': 'read_tasks'}]},
    }
    db.rows[PARENT].update(original)
    redis_db.r.sadd('users:legacy:enabled_plugins', 'one')
    assert service.get_app_for_execution('one', 'legacy')['capabilities'] == original['capabilities']
    redis_db.enable_app('other', 'one', access=requested_access(original))
    edit = {
        'capabilities': ['chat', 'external_integration', 'memories'],
        'external_integration': {
            'actions': [{'action': 'read_tasks'}, {'action': 'read_conversations'}],
            'triggers_on': 'audio_bytes',
        },
    }
    routes.update_app('one', json.dumps(edit), file=None, uid='owner')
    assert db.rows[DRAFT]['status'] == 'under-review'
    assert view('other')['capabilities'] == original['capabilities']
    assert apps.apply_versioned_app_review('one', 'owner', True, version(db))
    redis_db.enable_app('new', 'one', access=requested_access(edit))
    existing = service.get_app_for_execution('one', 'other')
    assert service.get_app_for_execution('one', 'legacy') == existing
    assert existing['capabilities'] == original['capabilities']
    assert existing['external_integration']['actions'] == original['external_integration']['actions']
    assert existing['external_integration']['triggers_on'] is None
    assert service.get_app_for_execution('one', 'new')['external_integration']['triggers_on'] == 'audio_bytes'


def test_webhook_change_requires_catalog_and_account_approval(db, monkeypatch):
    monkeypatch.setattr(routes, 'upsert_app_payment_link', Mock())
    monkeypatch.setattr(routes, '_invalidate_catalog_update', Mock())
    monkeypatch.setattr(routes, 'record_product_event', Mock())
    monkeypatch.setattr(routes, 'get_is_user_paid_app', Mock(return_value=False))
    monkeypatch.setattr(service, 'get_app_reviews', Mock(return_value={}))
    old = 'https://original.example/events'
    new = 'https://receiver.example/private-path?token=private-token'
    integration = {'triggers_on': 'transcript_processed', 'webhook_url': old}
    db.rows[PARENT].update(capabilities=['external_integration'], external_integration=integration)
    redis_db.r.sadd('users:legacy:enabled_plugins', 'one')

    def promote(url):
        edit = {'external_integration': {**integration, 'webhook_url': url}}
        routes.update_app('one', json.dumps(edit), file=None, uid='owner')
        assert db.rows[DRAFT]['status'] == 'under-review'
        assert view('other')['external_integration']['webhook_url'] != url
        assert apps.apply_versioned_app_review('one', 'owner', True, version(db))

    def delivery(uid):
        return service.get_app_for_execution('one', uid)['external_integration']

    api = FastAPI()
    api.include_router(routes.router)
    api.dependency_overrides[routes.auth.get_current_user_uid] = lambda: 'other'
    with TestClient(api) as client:
        enable = '/v1/apps/enable?app_id=one'
        header = 'X-App-Access-Review'
        assert client.post(enable).status_code == 200
        assert delivery('other')['webhook_url'] == old
        redis_db.enable_app('prior', 'one', access={'capability:external_integration', 'trigger:transcript_processed'})
        assert delivery('prior')['webhook_url'] is None
        assert header not in client.get('/v1/apps/one').headers
        promote(new)
        assert client.post(enable).status_code == 200
        for uid in ('other', 'legacy'):
            assert delivery(uid)['webhook_url'] is None
            assert delivery(uid)['triggers_on'] is None
        details = client.get('/v1/apps/one')
        assert details.json()['external_integration']['webhook_url'] == ''
        review = details.headers[header]
        labels = [entry.split(':')[-1] for entry in json.loads(review)]
        assert '→ receiver.example' in labels
        assert 'private' not in review
        promote(new + '2')
        assert client.post(enable, headers={header: review}).status_code == 409
        current = client.get('/v1/apps/one').headers[header]
        assert client.post(enable, headers={header: current}).status_code == 200
        assert header not in client.get('/v1/apps/one').headers
        assert delivery('other')['webhook_url'] == new + '2'
        assert delivery('legacy')['webhook_url'] is None
