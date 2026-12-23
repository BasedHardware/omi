"""Account opt-out stops audio retries. Only an authenticated policy read can wake a file."""

from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from routers import sync
from tests.unit.test_record_wal_rollover import (
    CID,
    FIRST,
    LATEST,
    ORIGIN,
    ROW_PATH,
    UID,
    client,
    rollover,
    session,
    world,  # noqa: F401
)
from utils.sync.admission_responses import privacy_blocked_response

ACCOUNT = ('users', UID)
HEADER = 'X-Omi-Sync-Disabled'
PATH = '/v2/sync-local-files/privacy-check'
FIELD = 'private_cloud_sync_enabled'


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize('flag', [False, None, 0, ''])
def test_only_explicit_account_optout_tags_the_409(rollover, flag, route):
    rollover.rows[ACCOUNT][FIELD] = flag
    before = deepcopy(rollover.rows)
    response = rollover.post(route=route)
    assert response.status_code == 409
    assert response.json()['code'] == 'record_capture_privacy_blocked'
    assert response.headers.get(HEADER) == ('account' if flag is False else None)
    assert rollover.rows == before


@pytest.mark.parametrize(
    'change', [{'deleted': True}, {FIELD: False}, {'uses_custom_stt': True}, {'sync_merged_into': 'x'}]
)
def test_permanent_denial_is_not_temporary(rollover, change):
    rollover.rows[ACCOUNT][FIELD] = False
    rollover.rows[ROW_PATH].update(change)
    response = rollover.post()
    assert response.status_code == 409
    assert HEADER not in response.headers
    assert HEADER not in privacy_blocked_response(BatchPrivacyBlocked('recording_privacy_changed')).headers


@pytest.fixture
def check(client, rollover, world, monkeypatch):
    monkeypatch.setattr(sync, 'FirestoreStore', lambda _: world.store)

    def run(sid=ORIGIN, cid=CID):
        before = deepcopy(rollover.rows)
        response = client.post(PATH, json={'conversation_id': cid, 'recording_session_id': sid})
        assert rollover.rows == before
        return response

    return run


@pytest.mark.parametrize('sid', [ORIGIN, LATEST])
def test_opt_in_needs_positive_authority_again(rollover, check, sid):
    for flag in (False, None, 1, 'yes', True, False):
        rollover.rows[ACCOUNT][FIELD] = flag
        response = check(sid)
        assert response.status_code == 200
        assert response.json() == {'allowed': flag is True}
    del rollover.rows[ACCOUNT][FIELD]
    assert check(sid).json() == {'allowed': False}


@pytest.mark.parametrize(
    'key, change',
    [
        (ACCOUNT, {'migration_status': 'active'}),
        (ACCOUNT, {'stt_byok_enabled': True}),
        (ROW_PATH, {'is_locked': True}),
        (ROW_PATH, {'sync_merged_into': 'other'}),
        (ROW_PATH, {'deleted': True}),
        (ROW_PATH, {'owner_id': 'other'}),
        (ROW_PATH, {FIELD: False}),
        (FIRST, {'deleted': True}),
        (FIRST, {'client_device_id': 'another'}),
        (FIRST, {'uses_custom_stt': True}),
        (FIRST, {'discarded': True}),
        (session(ORIGIN), {'mapping_conflict': True}),
        (session(ORIGIN), {'uid': 'another'}),
        (session(LATEST), {'conversation_id': 'other'}),
        (session(LATEST), {'uid': 'other'}),
        (session(ORIGIN), {'lifecycle_phase': 'active'}),
        (ROW_PATH, {'external_data': {}}),
        (ROW_PATH, {'external_data': 'invalid'}),
    ],
)
def test_refuse_unsafe_binding(rollover, check, key, change):
    rollover.rows[key].update(change)
    assert check().json() == {'allowed': False}


@pytest.mark.parametrize('key', [ACCOUNT, FIRST, ROW_PATH, session(ORIGIN), session(LATEST)])
def test_missing_rows_stay_parked(rollover, check, key):
    del rollover.rows[key]
    assert check().json() == {'allowed': False}


@pytest.mark.parametrize('cid', ['', 'a/b', '..', 'a' * 257])
def test_no_path_injection(check, cid):
    assert check(cid=cid).status_code == 422


def test_limited_and_retryable(check, monkeypatch):
    monkeypatch.setattr(sync, 'admit_sync_job_poll', lambda uid: False)
    assert check().status_code == 429
    monkeypatch.setattr(sync, 'admit_sync_job_poll', lambda uid: True)

    def unavailable(*args, **kwargs):
        raise TimeoutError('never expose this')

    monkeypatch.setattr(sync, 'FirestoreStore', unavailable)
    response = check()
    assert response.status_code == 503
    assert 'never expose' not in response.text


def test_disabled_account_sparse_miss_then_full_upload_parks(client, rollover, monkeypatch):
    shared = sync.shared_receipt_http
    monkeypatch.setattr(shared, 'limit_capture_query', lambda _: None)
    monkeypatch.setattr(shared.receipts, 'framed_pack', lambda _: True)
    rollover.rows[ACCOUNT][FIELD] = False
    read = Mock(return_value=False)
    monkeypatch.setattr(shared.receipts.users, 'get_user_private_cloud_sync_enabled', read)
    before = deepcopy(rollover.rows)
    descriptor = dict(
        name=rollover.name,
        sha256='a' * 64,
        conversation=CID,
        root='00000000-0000-0000-0000-000000000001',
        hour=1,
        epoch=0,
        first=1,
        count=10,
    )
    sparse = client.post(
        '/v2/capture-receipts/upload',
        params=dict(conversation_id=CID, recording_session_id=ORIGIN),
        headers={'X-Omi-Shared-Receipt': json.dumps(descriptor)},
        files=[('files', (rollover.name, bytes(40), 'application/octet-stream'))],
    )
    read.assert_called_once_with(UID)
    assert sparse.status_code == 409 and sparse.headers['X-Omi-Shared-Receipt'] == 'miss'
    assert HEADER not in sparse.headers
    full = rollover.post()
    assert full.status_code == 409 and full.headers[HEADER] == 'account'
    assert rollover.rows == before
