"""Account opt-out stops audio retries. Only an authenticated policy read can wake a file."""

from copy import deepcopy
from datetime import datetime, timezone
from time import monotonic
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from config.record_wal_duplicate import MERGE_TARGET_FIELD, ORIGINAL_FIELD, RETAINED_DONORS_FIELD, SETTLED_FIELD
from routers import sync
from utils.sync import resume_policy as policy
from tests.unit.test_record_wal_handoff import CID, UID, ROW_PATH, world  # noqa: F401

ORIGIN = 'first'
LATEST = 'second'
FIRST = ('users', UID, 'conversations', ORIGIN)


def session(key):
    return ('users', UID, 'recording_sessions', key)


@pytest.fixture
def rollover(world):
    rows = world.client.rows
    for sid, cid in ((ORIGIN, ORIGIN), (LATEST, CID)):
        rows[session(sid)] = dict(uid=UID, recording_session_id=sid, conversation_id=cid, lifecycle_phase='completed')
        rows[('users', UID, 'conversations', cid)] = dict(
            rows[ROW_PATH],
            id=cid,
            client_device_id='android_12345678',
            finished_at=datetime.now(timezone.utc),
            external_data=dict(recording_origin_id=ORIGIN, recording_session_id=sid),
        )
    return SimpleNamespace(rows=rows)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(sync, 'admit_sync_job_poll', lambda _: True)
    app = FastAPI()
    app.include_router(sync.router)
    app.dependency_overrides[sync.auth.get_current_user_uid] = lambda: UID
    with TestClient(app) as http:
        yield http


ACCOUNT = ('users', UID)
PATH = '/v2/sync-local-files/privacy-check'
FIELD = 'private_cloud_sync_enabled'


@pytest.fixture
def check(client, rollover, world, monkeypatch):
    from database import batch_pipeline_reads
    from database.batch_pipeline_store import FirestoreTransaction
    from tests.unit.test_record_wal_handoff import NS

    def snapshot(store, body, budget, **kwargs):
        assert not kwargs['write']
        budget.deadline = min(budget.deadline, monotonic() + 2.9)
        view = FirestoreTransaction(store.client, NS, store.client.transaction(), read_budget=budget)
        result = body(view)
        assert not (view.writes or view.patches or view.external)
        return result

    monkeypatch.setattr(batch_pipeline_reads, '_snapshot', snapshot)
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

    from database import batch_pipeline_reads
    from database.batch_pipeline_store import FirestoreTransaction
    from tests.unit.test_record_wal_handoff import NS

    def snapshot(store, body, budget, **kwargs):
        assert not kwargs['write']
        budget.deadline = min(budget.deadline, monotonic() + 2.9)
        view = FirestoreTransaction(store.client, NS, store.client.transaction(), read_budget=budget)
        result = body(view)
        assert not (view.writes or view.patches or view.external)
        return result

    monkeypatch.setattr(batch_pipeline_reads, '_snapshot', snapshot)
    monkeypatch.setattr(sync, 'FirestoreStore', unavailable)
    response = check()
    assert response.status_code == 503
    assert 'never expose' not in response.text
