"""One final conversation wait, one bounded series. Synthetic recording/session/queue state only."""

import threading
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from database.quiet_check_retirement import quiet_check_id
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument, _field_mask
from tests.unit.test_missing_record_job_retry import SESSION, stalled  # noqa: F401
from tests.unit.test_record_wal_handoff import CID, ROW_PATH, UID, world  # noqa: F401
from utils.batch_pipeline import live_upload
from utils.executor_marks import holds_provider_permit
from utils.executors import ExecutorSaturatedError, db_executor
from utils.sync import fsr_metadata, record_job_wait as wait, upload_response_attribution as attribution

NOW = datetime.now(timezone.utc)
OLD = NOW - timedelta(days=2)
FUTURE = NOW + timedelta(hours=1)
SESSION_PATH = ('users', UID, 'recording_sessions', SESSION)
CHECK_PATH = ('conversation_finalization_jobs', quiet_check_id(UID, CID))


def counts():
    return {
        sample.labels['branch']: sample.value
        for family in wait.COUNTER.collect()
        for sample in family.samples
        if sample.name.endswith('_total')
    }


@pytest.fixture
def recording(stalled, monkeypatch):
    monkeypatch.setenv('LISTEN_QUIET_FINALIZATION_ENABLED', 'true')
    monkeypatch.setenv('LISTEN_BATCH_RECONNECT_ENABLED', 'true')
    monkeypatch.setattr(wait, 'submit_with_context', lambda executor, fn, probe: fn(probe))
    rows = stalled.client.rows
    rows[ROW_PATH].update(
        created_at=OLD,
        has_content=True,
        server_batch_audio_start=10,
        server_batch_audio_end=20,
        server_batch_audio_received=True,
    )
    rows[SESSION_PATH]['lease_expires_at'] = OLD
    rows[CHECK_PATH] = {'kind': 'listen_quiet_check', 'status': 'waiting_quiet', 'reconcile_after_at': FUTURE}

    # Preserve the strict transaction fixture. Only the two non-transactional telemetry masks are new.
    get = StrictFirestoreDocument.get

    def projected(ref, *args, **kwargs):
        fields = kwargs.get('field_paths')
        if fields != wait._RECORD_FIELDS:
            return get(ref, *args, **kwargs)
        assert kwargs['retry'] is None and kwargs['timeout'] <= 2
        snap = get(ref)
        snap._data = _field_mask(snap.to_dict(), fields)
        return snap

    def batch(refs, *, field_paths, timeout, retry):
        assert field_paths == wait._CHECK_FIELDS and timeout <= 2 and retry is None
        assert len(refs) <= 2
        for ref in reversed(refs):
            snap = get(ref)
            if snap.exists:
                snap._data = _field_mask(snap.to_dict(), field_paths)
            yield snap

    monkeypatch.setattr(StrictFirestoreDocument, 'get', projected)
    monkeypatch.setattr(stalled.client, 'get_all', batch)
    return stalled


@pytest.mark.parametrize(
    'row, session, check, branch',
    [
        (
            {'listen_batch_producer': {'version': 1, 'phase': 'active', 'drained': False, 'lease_expires_at': FUTURE}},
            {'lease_expires_at': FUTURE},
            None,
            'still_recording',
        ),
        (
            {
                'user_title': 'private',
                'listen_batch_producer': {
                    'version': 1,
                    'phase': 'ended',
                    'drained': True,
                    'deadline_at': OLD,
                },
            },
            {},
            {'status': 'quiet_done'},
            'check_retired',
        ),
        ({}, {}, None, 'check_disabled_or_missed'),
        ({}, {}, {'reconcile_after_at': OLD}, 'check_disabled_or_missed'),
        ({'user_title': 'private'}, {}, {'status': 'quiet_done'}, 'protected_edit'),
        ({'has_content': False, 'server_batch_audio_end': None}, {}, None, 'empty_first_window'),
        ({'has_content': False}, {'capture_end': {'pending_wals': 1}}, {}, 'phone_files_or_review'),
        ({'closed_batch_lease_review_at': OLD}, {}, {'status': 'quiet_done'}, 'phone_files_or_review'),
        ({}, {'lease_expires_at': None}, {}, 'active_or_unknown_lease'),
        ({}, {'lease_expires_at': FUTURE}, {}, 'active_or_unknown_lease'),
        ({}, {}, {}, 'over_24h_unexplained'),
        ({'created_at': NOW - timedelta(hours=5)}, {}, {}, 'unclassified'),
    ],
)
async def test_final_retry_counted_once(recording, row, session, check, branch):
    rows = recording.client.rows
    rows[ROW_PATH].update(row)
    rows[SESSION_PATH].update(session)
    if check is None:
        del rows[CHECK_PATH]
    else:
        rows[CHECK_PATH].update(check)
    before = deepcopy(rows)
    expected = counts()
    result = await recording.upload(
        audio_end_seconds=OLD.timestamp(), recording_session_id=SESSION, before_coverage=AsyncMock()
    )
    assert attribution.attribute(result) == ('503', 'record_jobs_missing', 'conversation', 'off')
    assert counts() == expected
    original = result.body, result.raw_headers.copy()
    observation = attribution.begin('/v2/sync-local-files')
    observation.finish(result)
    observation.finish(result)
    expected[branch] += 1
    assert counts() == expected
    assert (result.body, result.raw_headers) == original and rows == before


async def test_session_moves_before_or_after_the_decision(recording):
    expected = counts()
    pending = await recording.upload(audio_end_seconds=OLD.timestamp(), recording_session_id=SESSION)
    assert attribution.attribute(pending)[:3] == ('503', 'record_jobs_missing', 'conversation')
    recording.client.rows[SESSION_PATH]['conversation_id'] = 'another'
    attribution.begin('/v2/sync-local-files').finish(pending)
    expected['active_or_unknown_lease'] += 1
    assert counts() == expected
    conflict = await recording.upload(audio_end_seconds=OLD.timestamp(), recording_session_id=SESSION)
    assert conflict.status_code == 409
    attribution.begin('/v2/sync-local-files').finish(conflict)
    assert counts() == expected


async def test_projected_fresh_wait_and_disabled_check(recording, monkeypatch):
    original = live_upload.registered_record_response

    async def projected(**kwargs):
        row = kwargs['loaded_conversation']
        kwargs['loaded_conversation'] = {key: row[key] for key in fsr_metadata.PROVENANCE_FIELDS if key in row}
        return await original(**kwargs)

    monkeypatch.setattr(live_upload, 'registered_record_response', projected)
    monkeypatch.setenv('LISTEN_QUIET_FINALIZATION_ENABLED', 'false')
    result = await recording.upload(recording_session_id=SESSION, before_coverage=AsyncMock())
    assert attribution.attribute(result)[:3] == ('503', 'record_jobs_missing', 'conversation')
    before = counts()
    attribution.begin('/v2/capture-receipts/upload').finish(result)
    before['check_disabled_or_missed'] += 1
    assert counts() == before


async def test_unreadable_metadata_never_changes_answer_or_counts_as_old(recording, monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError('unavailable')

    result = await recording.upload(audio_end_seconds=OLD.timestamp(), recording_session_id=SESSION)
    monkeypatch.setattr(recording.client, 'get_all', unavailable)
    before = counts()
    attribution.begin('/v2/sync-local-files').finish(result)
    before['unclassified'] += 1
    assert counts() == before
    assert attribution.attribute(result) == ('503', 'record_jobs_missing', 'conversation', 'off')


@pytest.mark.parametrize(
    'status, reason, branch',
    [
        (503, 'record_jobs_missing', 'pending_open'),
        (503, 'record_jobs_missing', 'pending_closed'),
        (503, 'record_jobs_missing', '-'),
        (409, 'record_capture_conflict', 'record_jobs_missing'),
        (503, 'reservation_pending', 'conversation'),
    ],
)
async def test_other_final_answers_are_excluded(recording, status, reason, branch):
    result = await recording.upload(audio_end_seconds=OLD.timestamp(), recording_session_id=SESSION)
    result.status_code = status
    attribution.receipt.mark(result, reason=reason, branch=branch)
    before = counts()
    attribution.begin('/v2/sync-local-files').finish(result)
    assert counts() == before


class SlowStore:
    """Its reads wait until they are let go, and then fail."""

    def __init__(self):
        self.reads, self.let_go = threading.Semaphore(0), threading.Event()

    def collection(self, _name):
        self.reads.release()
        self.let_go.wait(10)
        raise RuntimeError('unavailable')

    def answer(self):
        return SimpleNamespace(wait_probe=wait.Probe(self, UID, CID, NOW, None, False))


def _settled(expected):
    """The counts once the reads that still ran are over."""
    for _ in range(200):
        if counts() == expected:
            break
        threading.Event().wait(0.01)
    return counts() == expected


def test_a_slow_store_takes_two_threads_from_the_uploads_and_no_more():
    store, expected = SlowStore(), counts()
    try:
        for _ in range(96):
            wait.observe(store.answer())
        assert db_executor.submit(lambda: 'ran').result(timeout=5) == 'ran'
        assert store.reads.acquire(timeout=5) and store.reads.acquire(timeout=5)
        expected['not_looked'] += 94
        assert counts() == expected and not store.reads.acquire(blocking=False)
    finally:
        store.let_go.set()

    # Both places are free again after an error in the read.
    expected['unclassified'] += 2
    assert _settled(expected)
    for _ in range(2):
        wait.observe(store.answer())
    expected['unclassified'] += 2
    assert _settled(expected)


def test_a_refused_task_gives_its_place_back(monkeypatch):
    def full(*_):
        raise ExecutorSaturatedError('full')

    expected = counts()
    with monkeypatch.context() as patch:
        patch.setattr(wait, 'submit_with_context', full)
        for _ in range(3):
            wait.observe(SlowStore().answer())
    expected['not_looked'] += 3
    assert counts() == expected

    store = SlowStore()
    store.let_go.set()
    wait.observe(store.answer())
    expected['unclassified'] += 1
    assert _settled(expected)


def test_the_read_does_not_hold_up_a_privacy_change():
    assert not holds_provider_permit(wait._observe)


def test_only_closed_branches_and_metadata():
    assert wait.COUNTER._labelnames == ('branch',)
    assert set(counts()) == {
        'still_recording',
        'check_retired',
        'check_disabled_or_missed',
        'protected_edit',
        'empty_first_window',
        'phone_files_or_review',
        'active_or_unknown_lease',
        'over_24h_unexplained',
        'unclassified',
        'not_looked',
    }
    for field in wait._CHECK_FIELDS + wait._RECORD_FIELDS:
        assert not any(token in field for token in ('transcript', 'title', 'structured', 'path', 'token', 'files'))
