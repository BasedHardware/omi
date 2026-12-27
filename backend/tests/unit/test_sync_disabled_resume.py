"""Account opt-out stops audio retries. Only an authenticated policy read can wake a file."""

from copy import deepcopy
from datetime import datetime, timezone
import json
import socket
from unittest.mock import Mock

import pytest

from config.record_wal_duplicate import MERGE_TARGET_FIELD, ORIGINAL_FIELD, RETAINED_DONORS_FIELD, SETTLED_FIELD
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from routers import sync
from utils.sync import resume_policy as policy
from tests.support.late_rollover_borders import Collection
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

    def run(sid=ORIGIN, cid=CID, **extra):
        before = deepcopy(rollover.rows)
        response = client.post(PATH, json={'conversation_id': cid, 'recording_session_id': sid, **extra})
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


RESULTS = ('allowed', 'allowed_unset', 'unset', 'refused')
NO_REASON = {'no_stored_reason': True}


def counted(action):
    def read():
        return {result: policy.resume_checks.labels(result)._value.get() for result in RESULTS}

    before = read()
    action()
    return {result: value - before[result] for result, value in read().items() if value != before[result]}


@pytest.mark.parametrize('handoff', ['false', 'true'])
def test_the_upload_it_allows_beside_a_saved_original_is_accepted(rollover, check, monkeypatch, handoff):
    # Production pins the general handoff off (runtime_env.yaml); the code default is on.
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', handoff)
    # Optional Redis memos fail open.
    monkeypatch.setattr(socket.socket, 'connect', Mock(side_effect=ConnectionRefusedError))
    rollover.rows[ROW_PATH][ORIGINAL_FIELD] = 1
    assert check().json() == {'allowed': True}
    response = rollover.post()
    assert (response.status_code, response.json()['status']) == (202, 'completed'), response.text


@pytest.mark.parametrize('key', [FIRST, ROW_PATH])
def test_one_saved_original_does_not_park_its_siblings(rollover, check, key):
    rollover.rows[key][ORIGINAL_FIELD] = 1
    assert check().json() == {'allowed': True}


@pytest.mark.parametrize('custody', [SETTLED_FIELD, RETAINED_DONORS_FIELD, MERGE_TARGET_FIELD])
def test_other_custody_still_refuses(rollover, check, custody):
    rollover.rows[ROW_PATH].update({ORIGINAL_FIELD: 1, custody: 'held'})
    assert check().json() == {'allowed': False}


@pytest.mark.parametrize('sid', [ORIGIN, LATEST])
def test_a_never_chosen_setting_is_on_only_for_a_park_without_a_stored_reason(rollover, check, sid):
    del rollover.rows[ACCOUNT][FIELD]
    for extra in ({}, {'no_stored_reason': False}):
        assert check(sid, **extra).json() == {'allowed': False}
        assert counted(lambda: check(sid, **extra)) == {'unset': 1}
    assert check(sid, **NO_REASON).json() == {'allowed': True}
    assert counted(lambda: check(sid, **NO_REASON)) == {'allowed_unset': 1}


@pytest.mark.parametrize('flag', [None, False, 0, '', 1, 'yes'])
def test_no_other_account_value_is_ever_read_as_on(rollover, check, flag):
    rollover.rows[ACCOUNT][FIELD] = flag
    for extra in ({}, NO_REASON):
        assert check(**extra).json() == {'allowed': False}
        assert counted(lambda: check(**extra)) == {'refused': 1}


@pytest.mark.parametrize(
    'key, change',
    [
        (ROW_PATH, {FIELD: False}),
        (ROW_PATH, {FIELD: None}),
        (FIRST, {FIELD: False}),
        (ROW_PATH, {'deleted': True}),
        (ROW_PATH, {'is_locked': True}),
        (ACCOUNT, {'stt_byok_enabled': True}),
        (ACCOUNT, {'uses_custom_stt': True}),
        (ACCOUNT, {'migration_status': 'active'}),
    ],
)
def test_a_never_chosen_setting_relaxes_nothing_else(rollover, check, key, change):
    del rollover.rows[ACCOUNT][FIELD]
    rollover.rows[key].update(change)
    assert check(**NO_REASON).json() == {'allowed': False}


@pytest.mark.parametrize('missing', [ACCOUNT, FIRST, ROW_PATH, session(ORIGIN), session(LATEST)])
def test_an_erased_account_is_not_a_never_chosen_one(rollover, check, missing):
    del rollover.rows[ACCOUNT][FIELD]
    del rollover.rows[missing]
    assert check(**NO_REASON).json() == {'allowed': False}


def test_an_erased_account_that_came_back_owns_none_of_the_old_recordings(rollover, check):
    for key in [key for key in rollover.rows if key[:2] == ACCOUNT]:
        del rollover.rows[key]
    rollover.rows[ACCOUNT] = {'signup_platform': 'ios'}
    assert check(**NO_REASON).json() == {'allowed': False}


def test_turning_sync_off_after_a_file_was_reopened_stops_it_again(rollover, check):
    del rollover.rows[ACCOUNT][FIELD]
    assert check(**NO_REASON).json() == {'allowed': True}
    rollover.rows[ACCOUNT][FIELD] = False
    before = deepcopy(rollover.rows)
    response = rollover.post()
    assert response.status_code == 409 and response.headers[HEADER] == 'account'
    assert response.json()['code'] == 'record_capture_privacy_blocked'
    assert rollover.rows == before
    assert check(**NO_REASON).json() == {'allowed': False}


@pytest.mark.parametrize('value', ['true', 1, None])
def test_the_new_field_must_be_a_real_boolean(check, value):
    assert check(no_stored_reason=value).status_code == 422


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


@pytest.fixture
def interval_reads(world, monkeypatch):
    database = world.client
    reads = []
    monkeypatch.setattr(database, 'collection', lambda name: Collection(database, (name,)))
    monkeypatch.setattr(database, 'on_query', lambda query: reads.append(query.name), raising=False)
    return reads


def _at(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


def test_legacy_file_without_card_needs_a_completed_binding(check, client, rollover, interval_reads):
    first = rollover.rows[FIRST]
    first.update(created_at=_at(100), started_at=_at(100), finished_at=_at(200), record_sealed_at=201)
    body = {'recording_session_id': ORIGIN, **NO_REASON, 'audio_start_ms': 102000, 'audio_end_ms': 198000}
    for invalid in (None, True, '190000', 0, 102000):
        assert client.post(PATH, json={**body, 'audio_end_ms': invalid}).status_code == 422
    assert client.post(PATH, json={'recording_session_id': ORIGIN, **NO_REASON}).status_code == 422
    assert client.post(PATH, json={'recording_session_id': ORIGIN}).status_code == 422
    for invalid in ('', None, 'a/b'):
        assert client.post(PATH, json={**body, 'conversation_id': invalid}).status_code == 422
    assert client.post(PATH, json=body).json() == {'allowed': True}
    for key in ('deleted_spans', 'send_blocked_spans', 'deleted', 'v3_audio_erased', 'v3_audio_purge_pending'):
        rollover.rows[FIRST][key] = True
        assert client.post(PATH, json=body).json() == {'allowed': False}
        del rollover.rows[FIRST][key]
    rollover.rows[ACCOUNT][FIELD] = False
    assert client.post(PATH, json=body).json() == {'allowed': False}
    rollover.rows[ACCOUNT][FIELD] = True
    rollover.rows[session(ORIGIN)]['uid'] = 'someone-else'
    assert client.post(PATH, json=body).status_code == 503
    del rollover.rows[session(ORIGIN)]
    assert client.post(PATH, json=body).status_code == 503


@pytest.mark.parametrize('later', ['live', 'deleted', 'missing', 'cut', 'locked', 'disabled'])
def test_session_id_cannot_authorize_a_later_card(check, client, rollover, later, interval_reads):
    first = rollover.rows[FIRST]
    first.update(created_at=_at(100), started_at=_at(100), finished_at=_at(200), record_sealed_at=201)
    other = rollover.rows[ROW_PATH]
    other.update(
        started_at=datetime.fromtimestamp(200, timezone.utc), finished_at=datetime.fromtimestamp(300, timezone.utc)
    )
    if later == 'missing':
        del rollover.rows[ROW_PATH]
    elif later != 'live':
        other.update(
            {
                'deleted': later == 'deleted',
                'deleted_spans': later == 'cut',
                'is_locked': later == 'locked',
                FIELD: later != 'disabled',
            }
        )
    body = {'recording_session_id': ORIGIN, **NO_REASON}
    for left, right in [(99000, 102000), (100000, 120000), (150000, 200000), (190000, 210000), (210000, 220000)]:
        response = client.post(PATH, json={**body, 'audio_start_ms': left, 'audio_end_ms': right})
        assert response.status_code == 503 and 'allowed' not in response.json()
    first.pop('finished_at')
    assert client.post(PATH, json={**body, 'audio_start_ms': 110000, 'audio_end_ms': 120000}).status_code == 503


@pytest.mark.parametrize('neighbour', ['live', 'cut', 'open', 'unindexed', 'deleted', 'erased', 'unknown', 'merged'])
def test_overstated_first_end_cannot_release_audio_from_a_neighbour(check, client, rollover, interval_reads, neighbour):
    rollover.rows[FIRST].update(created_at=_at(100), started_at=_at(100), finished_at=_at(5000), record_sealed_at=5001)
    other = rollover.rows[ROW_PATH]
    other.update(created_at=_at(2000), started_at=_at(2000), finished_at=_at(3000))
    if neighbour == 'cut':
        other['deleted_spans'] = [{'start': _at(2100), 'end': _at(2200)}]
    elif neighbour == 'open':
        del other['finished_at']
    elif neighbour == 'unindexed':
        del other['created_at']
    elif neighbour == 'deleted':
        other['deleted'] = True
    elif neighbour in ('erased', 'unknown', 'merged'):
        del rollover.rows[ROW_PATH]
        marker = {'deleted_at': _at(4000)}
        if neighbour != 'unknown':
            marker['started_at'] = _at(3001 if neighbour == 'merged' else 2000)
        if neighbour == 'merged':
            marker['has_merged_sources'] = True
        rollover.rows[('users', UID, 'deleted_conversations', CID)] = marker
    before = deepcopy(rollover.rows)
    response = client.post(
        PATH, json={'recording_session_id': ORIGIN, **NO_REASON, 'audio_start_ms': 2100000, 'audio_end_ms': 2200000}
    )
    assert response.status_code == 503 and 'allowed' not in response.json()
    assert rollover.rows == before and interval_reads[0] == 'conversations'
    if neighbour in ('erased', 'unknown', 'merged'):
        assert interval_reads[-1] == 'deleted_conversations'


@pytest.mark.parametrize('marker', [False, True])
def test_clock_margin_counts_boundary_contact_and_ignores_other_owners(check, client, rollover, interval_reads, marker):
    rollover.rows[FIRST].update(created_at=_at(100), started_at=_at(100), finished_at=_at(5000), record_sealed_at=5001)
    del rollover.rows[ROW_PATH]
    body = {'recording_session_id': ORIGIN, **NO_REASON, 'audio_start_ms': 2100000, 'audio_end_ms': 2200000}
    collection = 'deleted_conversations' if marker else 'conversations'
    rollover.rows[('users', 'other', collection, CID)] = dict(
        created_at=_at(2100), started_at=_at(2100), finished_at=_at(2200), deleted_at=_at(2300)
    )
    for left, right, expected in [(2801, 3000, 200), (2800, 3000, 503), (1400, 1500, 503)]:
        rollover.rows[('users', UID, collection, CID)] = dict(
            created_at=_at(left), started_at=_at(left), finished_at=_at(right), deleted_at=_at(right)
        )
        response = client.post(PATH, json=body)
        assert response.status_code == expected
        assert response.json().get('allowed') is (True if expected == 200 else None)


@pytest.mark.parametrize('blocked', ['read_error', 'cards_full', 'markers_full'])
def test_incomplete_interval_evidence_keeps_the_file_parked(check, client, rollover, interval_reads, world, blocked):
    rollover.rows[FIRST].update(created_at=_at(100), started_at=_at(100), finished_at=_at(5000), record_sealed_at=5001)
    del rollover.rows[ROW_PATH]
    body = {'recording_session_id': ORIGIN, **NO_REASON, 'audio_start_ms': 2100000, 'audio_end_ms': 2200000}
    assert client.post(PATH, json=body).json() == {'allowed': True}
    if blocked == 'read_error':
        world.client.on_query = Mock(side_effect=TimeoutError)
    elif blocked == 'cards_full':
        for i in range(policy.record_resume_reads.NEARBY_LIMIT - 1):
            rollover.rows[('users', UID, 'conversations', str(i))] = dict(started_at=_at(200), finished_at=_at(300))
    else:
        for i in range(policy.late_rollover_reads.DELETION_PAGE):
            rollover.rows[('users', UID, 'deleted_conversations', str(i))] = dict(
                started_at=_at(4000), deleted_at=_at(4100)
            )
    response = client.post(PATH, json=body)
    assert response.status_code == 503 and 'allowed' not in response.json()


@pytest.mark.parametrize(
    'state,expected',
    [
        ({'status': 'in_progress', 'record_audio_closed': False}, 503),
        ({'status': 'in_progress', 'record_lane_owner': None}, 503),
        ({'status': 'completed', 'record_audio_closed': False}, 503),
        ({'status': 'completed', 'record_audio_closed': None}, 503),
        ({'status': 'completed', 'record_audio_closed': True}, 503),
        ({'status': 'completed', 'record_audio_closed': False, 'record_lane_owner': None}, 503),
        ({'status': 'completed', 'record_audio_closed': False, 'record_lane_owner': 'batch_sync_v1'}, 503),
        ({'status': 'completed', 'record_audio_closed': True, 'record_sealed_at': 2300}, 503),
        ({'status': 'completed', 'record_audio_closed': True, 'record_sealed_at': 1499}, 200),
    ],
)
def test_open_rollover_created_with_an_early_end_is_not_proof_of_separation(
    check, client, rollover, interval_reads, state, expected
):
    rollover.rows[FIRST].update(created_at=_at(100), started_at=_at(100), finished_at=_at(5000), record_sealed_at=5001)
    # Listen stamps all three times at creation. The live audio can still extend into the file.
    rollover.rows[ROW_PATH].update(created_at=_at(1000), started_at=_at(1000), finished_at=_at(1000), **state)
    body = {'recording_session_id': ORIGIN, **NO_REASON, 'audio_start_ms': 2100000, 'audio_end_ms': 2200000}
    response = client.post(PATH, json=body)
    assert response.status_code == expected
    assert response.json().get('allowed') is (True if expected == 200 else None)


@pytest.mark.parametrize(
    'field', ['record_sealed_at', 'server_batch_audio_end', 'recorded_end', 'sync_recorded_end_at', 'last_speech_at']
)
@pytest.mark.parametrize('end', [1500, _at(2200), None, 'unknown', False])
def test_any_late_or_unknown_end_holds_the_group(check, client, rollover, interval_reads, field, end):
    rollover.rows[FIRST].update(created_at=_at(100), started_at=_at(100), finished_at=_at(5000), record_sealed_at=5001)
    other = rollover.rows[ROW_PATH]
    other.update(created_at=_at(1000), started_at=_at(1000), finished_at=_at(1000), record_sealed_at=1100)
    body = {'recording_session_id': ORIGIN, **NO_REASON, 'audio_start_ms': 2100000, 'audio_end_ms': 2200000}
    assert client.post(PATH, json=body).json() == {'allowed': True}
    other[field] = end
    response = client.post(PATH, json=body)
    assert response.status_code == 503 and 'allowed' not in response.json()


def test_missing_lane_does_not_override_an_open_audio_flag(check, client, rollover, interval_reads):
    rollover.rows[FIRST].update(created_at=_at(100), started_at=_at(100), finished_at=_at(5000), record_sealed_at=5001)
    other = rollover.rows[ROW_PATH]
    del other['record_lane_owner']
    other.update(created_at=_at(1000), started_at=_at(1000), finished_at=_at(1000), record_audio_closed=False)
    body = {'recording_session_id': ORIGIN, **NO_REASON, 'audio_start_ms': 2100000, 'audio_end_ms': 2200000}
    assert client.post(PATH, json=body).status_code == 503
    del rollover.rows[ROW_PATH]
    rollover.rows[FIRST]['status'] = 'in_progress'
    assert client.post(PATH, json=body).status_code == 503


@pytest.mark.parametrize('which', [FIRST, ROW_PATH])
@pytest.mark.parametrize(
    'patch',
    [
        'repair_hold',
        {'record_upload_sessions': {'pending': {}}},
        {'record_upload_failed': True},
        {'record_audio_partial': True},
        {'record_seal_refused_at': 1120},
        {policy.RETAINED_AT: None},
        {'record_sealed_at': float('nan')},
        {'record_sealed_at': 999},
        {},
    ],
)
def test_only_a_current_seal_can_authorize_a_retry(check, client, rollover, interval_reads, which, patch, monkeypatch):
    rollover.rows[FIRST].update(created_at=_at(100), started_at=_at(100), finished_at=_at(5000), record_sealed_at=5001)
    rollover.rows[ROW_PATH].update(
        created_at=_at(1000), started_at=_at(1000), finished_at=_at(1000), record_sealed_at=1100
    )
    body = {'recording_session_id': ORIGIN, **NO_REASON, 'audio_start_ms': 2100000, 'audio_end_ms': 2200000}
    assert client.post(PATH, json=body).json() == {'allowed': True}
    row = rollover.rows[which]
    if patch == 'repair_hold':
        monkeypatch.setenv('RECORD_REPAIR_HOLD_REVISION', 'test')
        manifest = dict(version=1, revision='test', paths=['/'.join(which)])
        monkeypatch.setenv('RECORD_REPAIR_HOLD_MANIFEST_JSON', json.dumps(manifest))
    elif patch:
        row.update(patch)
    else:
        for key in ('record_lane_owner', 'record_audio_closed', 'record_sealed_at'):
            row.pop(key)
    response = client.post(PATH, json=body)
    assert response.status_code == 503 and 'allowed' not in response.json()
