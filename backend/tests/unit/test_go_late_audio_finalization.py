"""Go words do not prove that the live archive is empty."""

from datetime import datetime, timedelta, timezone

import pytest

from config import listen_reconnect
from config.capture_retention import RETAINED_AT
from database import server_batch_audio
from database.go_conversation_purge import GO_SESSION_BINDING
from models.conversation_enums import ConversationStatus
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_conversation_smart_merge_finalizer import harness, _Conversation, _finalize  # noqa: F401
from utils.conversations import finalizer

GO_ONLY = {
    GO_SESSION_BINDING: 'bss_upload',
    'record_lane_owner': 'batch_live_v1',
    'record_audio_closed': True,
    'server_batch_only': True,
    'server_batch_audio_received': False,
    'private_cloud_sync_enabled': True,
    'has_content': True,
    'status': 'processing',
    listen_reconnect.FIELD: {'version': 1, 'phase': 'active', 'token': 'live', 'drained': False},
}


@pytest.mark.asyncio
@pytest.mark.parametrize('initial', [ConversationStatus.processing, ConversationStatus.completed])
@pytest.mark.parametrize(
    'change, finishes',
    [
        ({}, True),
        ({GO_SESSION_BINDING: None}, False),
        ({'uses_custom_stt': True, 'record_upload_revision': 1}, True),
        ({'server_batch_audio_start': 1.0, 'server_batch_audio_end': 9.0, 'has_content': False}, False),
        ({'record_upload_revision': 1}, False),
        ({'record_wal_handoff_present': True}, False),
        ({'record_upload_failed': True}, False),
        ({'record_upload_sessions': {'token': {'pod': 'p'}}}, False),
        ({'record_audio_partial': {'generation': 1}}, False),
        ({RETAINED_AT: None}, False),
    ],
    ids=[
        'go only',
        'no go session',
        'custom speech',
        'live audio bounds',
        'accepted pusher upload',
        'phone file handed to record',
        'failed upload',
        'open upload',
        'partial audio',
        'held for a paused account',
    ],
)
async def test_go_only_row_owes_no_live_registration(harness, monkeypatch, initial, change, finishes):  # noqa: F811
    _worker(harness, monkeypatch, initial, change)
    calls, _ = harness
    refused = finalizer.RECORD_REGISTER_REFUSED._value.get()
    if finishes:
        assert await _finalize() is finalizer.ConversationFinalizationDisposition.completed
        assert finalizer.lifecycle_service.complete_finalization_fanout in calls
    else:
        with pytest.raises(finalizer.ConversationFinalizationError):
            await _finalize()
    assert finalizer.RECORD_REGISTER_REFUSED._value.get() == refused + (not finishes)


@pytest.mark.asyncio
@pytest.mark.parametrize('initial', [ConversationStatus.processing, ConversationStatus.completed])
async def test_go_words_wait_for_the_recording_to_close(harness, monkeypatch, initial):  # noqa: F811
    """The finish can arrive a second before the close. Four tries in that second used to fail the recording for good."""
    _, paid, registrations, waits = _worker(harness, monkeypatch, initial, {'record_audio_closed': None}, record=True)
    _, row = harness
    missing = finalizer.RECORD_LIVE_AUDIO_MISSING._value.get()
    assert await _finalize() is finalizer.ConversationFinalizationDisposition.deferred
    assert waits == [True] and not paid
    row['record_audio_closed'] = True
    for _ in range(2):  # A repeated delivery must not pay again.
        assert await _finalize() is finalizer.ConversationFinalizationDisposition.completed
    assert waits == [True] and not registrations
    assert finalizer.RECORD_LIVE_AUDIO_MISSING._value.get() == missing
    assert paid == [True] * (initial is ConversationStatus.processing)  # A finished row has its notes already.


@pytest.mark.asyncio
@pytest.mark.parametrize('initial', [ConversationStatus.processing, ConversationStatus.completed])
@pytest.mark.parametrize('missing', ['close', 'producer', 'both'])
async def test_go_words_survive_missing_close_or_producer(harness, monkeypatch, initial, missing):  # noqa: F811
    now = datetime.now(timezone.utc)
    change = {}
    if missing != 'producer':
        change['record_audio_closed'] = False
    if missing == 'close':
        change[listen_reconnect.FIELD] = {
            **GO_ONLY[listen_reconnect.FIELD],
            'lease_expires_at': now - timedelta(minutes=1),
        }
    else:
        change[listen_reconnect.FIELD] = None
    store, paid, registrations, waits = _worker(harness, monkeypatch, initial, change, record=True)
    _, row = harness
    missing_count = finalizer.RECORD_LIVE_AUDIO_MISSING._value.get()
    for minutes in (0, 14):
        store.rows[JOB]['live_archive_wait_started_at'] = now - timedelta(minutes=minutes)
        assert await _finalize() is finalizer.ConversationFinalizationDisposition.deferred
    assert waits == [True, True] and not paid and not registrations
    assert not store.rows[ROW].get('server_batch_audio_closed')
    store.rows[JOB]['live_archive_wait_started_at'] = now - timedelta(minutes=15)
    assert await _finalize() is finalizer.ConversationFinalizationDisposition.completed
    assert store.rows[ROW]['server_batch_audio_closed'] is True
    assert not store.rows[ROW]['server_batch_audio_received']
    assert store.rows[ROW]['record_audio_closed'] == row['record_audio_closed']
    token = 'live' if missing == 'close' else None
    assert not server_batch_audio.note_server_batch_audio('u', 'n', 1, 58, producer_token=token, firestore_client=store)
    assert not server_batch_audio.note_server_batch_audio_received(
        'u', 'n', producer_token=token, firestore_client=store
    )
    row.update(store.rows[ROW], status='completed')
    assert await _finalize() is finalizer.ConversationFinalizationDisposition.completed
    assert paid == [True] * (initial is ConversationStatus.processing)
    assert not registrations
    assert finalizer.RECORD_LIVE_AUDIO_MISSING._value.get() == missing_count + 1


@pytest.mark.asyncio
@pytest.mark.parametrize('race', ['stamp', 'received', 'upload', 'lease', 'close', 'reclaim', 'unbound'])
async def test_go_timeout_rechecks_the_live_window(harness, monkeypatch, race):  # noqa: F811
    change = {listen_reconnect.FIELD: None, 'record_audio_closed': False}
    store, paid, registrations, waits = _worker(
        harness, monkeypatch, ConversationStatus.processing, change, record=True
    )
    now = datetime.now(timezone.utc)
    store.rows[JOB]['live_archive_wait_started_at'] = now - timedelta(minutes=16)
    # Admission still sees the old snapshot. Only the transaction sees the concurrent change.
    if race == 'stamp':
        assert server_batch_audio.note_server_batch_audio('u', 'n', 1, 58, firestore_client=store)
    elif race == 'received':
        assert server_batch_audio.note_server_batch_audio_received('u', 'n', firestore_client=store)
    elif race == 'upload':
        store.rows[ROW]['record_upload_revision'] = 1
    elif race == 'lease':
        store.rows[ROW][listen_reconnect.FIELD] = {
            **GO_ONLY[listen_reconnect.FIELD],
            'lease_expires_at': now + timedelta(minutes=1),
        }
    elif race == 'close':
        store.rows[ROW].update(GO_ONLY)
    elif race == 'reclaim':
        store.rows[JOB]['lease_epoch'] += 1
    else:
        store.rows[ROW].pop(GO_SESSION_BINDING)
    missing = finalizer.RECORD_LIVE_AUDIO_MISSING._value.get()
    assert await _finalize() is finalizer.ConversationFinalizationDisposition.deferred
    assert waits == [True] and not paid and not registrations
    assert not store.rows[ROW].get('server_batch_audio_closed')
    assert finalizer.RECORD_LIVE_AUDIO_MISSING._value.get() == missing


LATE = {'server_batch_audio_received': True, 'record_upload_revision': 1}
ROW = ('users', 'u', 'conversations', 'n')
JOB = ('conversation_finalization_jobs', 'job')


@pytest.mark.asyncio
@pytest.mark.parametrize('initial', [ConversationStatus.processing, ConversationStatus.completed])
@pytest.mark.parametrize('scenario', ['stamp_first', 'wait_first', 'timeout', 'silent', 'stamp_during_timeout'])
async def test_first_window(harness, monkeypatch, initial, scenario):  # noqa: F811
    store, paid, registrations, waits = _worker(harness, monkeypatch, initial, LATE, record=True)
    _, row = harness
    trigger = (
        finalizer.ProcessingTrigger.SILENT_BACKFILL if scenario == 'silent' else finalizer.ProcessingTrigger.CAPTURE_END
    )

    def stamp():
        return server_batch_audio.note_server_batch_audio(
            'u', 'n', 1, 58, producer_token='live', firestore_client=store
        )

    missing = finalizer.RECORD_LIVE_AUDIO_MISSING._value.get()
    if scenario != 'stamp_first':
        assert await _finalize(trigger) is finalizer.ConversationFinalizationDisposition.deferred
        assert waits == [True] and not paid and not registrations
    if scenario in {'timeout', 'stamp_during_timeout'}:
        store.rows[JOB]['live_archive_wait_started_at'] = datetime.now(timezone.utc) - timedelta(minutes=16)
    if scenario != 'timeout':
        assert stamp() is True
        if scenario == 'stamp_during_timeout':
            # The admission snapshot still has no bounds. The close transaction must observe them.
            row.pop('server_batch_audio_start', None)
            row.pop('server_batch_audio_end', None)
            assert await _finalize(trigger) is finalizer.ConversationFinalizationDisposition.deferred
            assert not paid and not registrations
        assert store.rows[ROW]['status'] == initial.value
        assert store.rows[ROW]['finished_at'] == row['finished_at']
        assert (
            server_batch_audio.note_server_batch_audio('u', 'n', 58, 95, producer_token='live', firestore_client=store)
            == 'finalized'
        )
        row.update(store.rows[ROW])
    outcome = await _finalize(trigger)
    assert outcome.value == ('fenced' if scenario == 'silent' else 'completed')
    assert len(paid) == int(initial == ConversationStatus.processing and scenario != 'silent')
    assert finalizer.RECORD_LIVE_AUDIO_MISSING._value.get() == missing + (scenario == 'timeout')
    if scenario == 'timeout':
        assert not registrations and stamp() is False
        assert store.rows[ROW]['server_batch_audio_received']
        assert store.rows[ROW]['server_batch_audio_closed']
        assert 'server_batch_audio_start' not in store.rows[ROW]
    else:
        assert len(registrations) == 1 and registrations[0]['server_batch_audio_end'] == 58


def _worker(harness, monkeypatch, initial, change, *, record=False):
    _, row = harness
    row.update({**GO_ONLY, 'status': initial.value, **change})
    row['transcript_segments'] = ['words from Go']
    row['finished_at'] = datetime.fromtimestamp(95, timezone.utc)
    store = StrictFirestore(
        {
            ROW: dict(row),
            JOB: dict(
                uid='u',
                conversation_id='n',
                finalization_revision=1,
                status='leased',
                dispatch_generation=1,
                lease_epoch=1,
            ),
        }
    )
    monkeypatch.setattr(server_batch_audio, 'get_firestore_client', lambda: store)
    paid, registrations, waits = [], [], []
    if record:

        def register(_, data):
            registrations.append(data)
            return True

        monkeypatch.setattr(finalizer, 'register_recording', register)
    conversation = _Conversation()
    conversation.status = initial
    conversation.discarded = False
    conversation.transcript_segments = ['words from Go']
    conversation.photos = []
    conversation.model_dump = lambda: {'id': 'n', 'status': conversation.status, 'discarded': False}
    monkeypatch.setattr(finalizer, 'deserialize_conversation', lambda _: conversation)
    original = finalizer.run_blocking

    async def no_wait(*args, **kwargs):
        return 'not_applicable'

    async def absorbed(*args, **kwargs):
        return True

    async def run(executor, function, *args, **kwargs):
        if function is finalizer.process_conversation:
            paid.append(True)
            kwargs['before_persist'](conversation)
            conversation.status = ConversationStatus.completed
            row['status'] = 'completed'
            kwargs['persistence_observer'](True)
            return conversation
        if function is finalizer.finalization_jobs_db.mark_finalization_retryable:
            assert kwargs == {'count_attempt': False}
            assert args[-1] == finalizer.finalization_jobs_db.LIVE_ARCHIVE_UNCOMMITTED
            waits.append(True)
            return True
        if function is finalizer.finalization_jobs_db.get_finalization_job:
            return store.rows[JOB]
        if function is finalizer._live_archive_bounds:
            return None
        if function is server_batch_audio.close_missing_window:
            return function(*args, **kwargs)
        if function is finalizer.register_recording:
            return function(*args, **kwargs)  # The real registrar refuses before it opens a store.
        return await original(executor, function, *args, **kwargs)

    monkeypatch.setattr(finalizer, 'await_meeting_evidence', no_wait)
    monkeypatch.setattr(finalizer, 'warm_rollout_cohorts', no_wait)
    monkeypatch.setattr(finalizer, 'smart_merge_step', absorbed)
    monkeypatch.setattr(finalizer, 'trigger_external_integrations', no_wait)
    monkeypatch.setattr(finalizer, 'schedule_person_voice_learning_retry', lambda *_: None)
    monkeypatch.setattr(finalizer, 'run_blocking', run)
    return store, paid, registrations, waits


def test_in_progress_row_keeps_its_registration():
    row = {'id': 'n', **GO_ONLY, 'status': 'in_progress'}
    assert finalizer._record_registration_required(row)  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize('status', ['processing', 'completed'])
def test_failed_first_frame_mark_cannot_commit_live_audio_later(monkeypatch, status):
    """The exemption's proof: after the row leaves in_progress, the live archive's writes are refused."""
    path = ('users', 'u', 'conversations', 'n')
    held = {'id': 'n', **GO_ONLY, 'status': 'in_progress'}  # The mark failed, so received is still false.
    store = StrictFirestore({path: dict(held)})
    store.rows[path]['status'] = status
    before = dict(store.rows[path])
    assert not finalizer._record_registration_required(before)  # pyright: ignore[reportPrivateUsage]
    late = dict(firestore_client=store, producer_token='live')
    assert server_batch_audio.note_server_batch_audio('u', 'n', 1.0, 9.0, **late) is False
    assert server_batch_audio.note_server_batch_audio_received('u', 'n', **late) is False
    assert server_batch_audio.note_server_batch_audio('u', 'n', 1.0, 9.0, firestore_client=store) is False
    assert store.rows[path] == before
    # The same commit succeeds while the row is in progress, so the refusal above is the status fence.
    store.rows[path] = dict(held)
    assert server_batch_audio.note_server_batch_audio('u', 'n', 1.0, 9.0, **late) is True
    assert store.rows[path]['server_batch_audio_received'] is True
    assert finalizer._record_registration_required({**store.rows[path], 'status': status})


@pytest.mark.parametrize(
    'change,job_change',
    [
        ({'deleted': True}, {}),
        ({'discarded': True}, {}),
        ({'is_locked': True}, {}),
        ({'uses_custom_stt': True}, {}),
        ({'private_cloud_sync_enabled': False}, {}),
        ({'server_batch_audio_closed': True}, {}),
        ({'server_batch_audio_start': 1}, {}),
        ({listen_reconnect.FIELD: {'version': 1, 'phase': 'active', 'token': 'other'}}, {}),
        ({}, {'status': 'completed'}),
        ({}, {'status': 'dead_letter'}),
        ({}, {'finalization_revision': 2}),
        ({}, {'conversation_id': 'other'}),
        ({}, {'uid': 'other'}),
    ],
)
def test_late_first_stamp_refuses_unowned_or_terminal_window(change, job_change):
    row = {**GO_ONLY, **LATE, 'finalization_job_id': 'job', 'finalization_revision': 1, **change}
    job = {'status': 'queued', 'uid': 'u', 'conversation_id': 'n', 'finalization_revision': 1, **job_change}
    store = StrictFirestore({ROW: dict(row), JOB: job})
    assert (
        server_batch_audio.note_server_batch_audio('u', 'n', 1, 58, producer_token='live', firestore_client=store)
        is False
    )
    assert store.rows[ROW] == row
