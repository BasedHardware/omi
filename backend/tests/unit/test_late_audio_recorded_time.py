"""Recorded-time regressions: upload clocks cannot own audio or live timers."""

from datetime import datetime, timedelta, timezone
import pytest
from config import recorded_time as flags
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_sync_cross_job_assignment import chunk, intake
from utils.conversations.recorded_time import is_late, recorded_span
from utils.sync import late_audio
from utils.observability.recording_stt import RecordingSTT

T0 = datetime(2026, 10, 29, 1, 4, tzinfo=timezone.utc)
NOW = T0 + timedelta(hours=4)


def test_recorded_end_ignores_four_hour_upload_delay():
    span = recorded_span(T0, [{'start': 0, 'end': 20}, {'start': 30, 'end': 40}])
    assert span == (T0, T0 + timedelta(seconds=40))
    assert is_late(span, NOW)
    assert (
        recorded_span(T0, [{'start': 0, 'end': float('nan')}, {'start': 0, 'end': 2, 'audio_alignment': 'unplaced'}])
        is None
    )


@pytest.mark.parametrize('switch', ['LATE_AUDIO_SYNC_INTAKE_ENABLED'])
def test_switches_ship_on_and_roll_back(monkeypatch, switch):
    fn = {
        'LATE_AUDIO_SYNC_INTAKE_ENABLED': flags.late_audio_intake_enabled,
    }[switch]
    monkeypatch.delenv(switch, raising=False)
    assert fn()
    monkeypatch.setenv(switch, 'false')
    assert not fn()


def test_old_chunks_ignore_different_current_live_stamps_and_merge(monkeypatch):
    monkeypatch.delenv('LATE_AUDIO_SYNC_INTAKE_ENABLED', raising=False)
    store = StrictFirestore()
    for i in range(2):
        live = chunk(f'live-{i}', NOW.timestamp() + i * 60)
        live.update(status='in_progress', created_at=NOW)
        store.rows[('users', 'u', 'conversations', live['id'])] = live
    first, _, _ = intake(store, chunk('old-1', T0.timestamp()), target_id='live-0')
    second, created, _ = intake(store, chunk('old-2', T0.timestamp() + 30), target_id='live-1')
    assert first['id'] == second['id'] == 'old-1'
    assert not created
    assert second['finished_at'] == T0 + timedelta(seconds=39.5)
    assert second['started_at'] == T0
    assert len(second['transcript_segments']) == 2
    assert all(store.rows[('users', 'u', 'conversations', f'live-{i}')]['started_at'] >= NOW for i in range(2))


def test_late_listen_batches_use_real_temporal_assignment_and_retry_enrichment(monkeypatch):
    store = StrictFirestore()
    marks = []
    monkeypatch.setattr(
        late_audio.lifecycle, 'ingest_sync_conversation', lambda uid, incoming, **kw: intake(store, incoming)
    )
    monkeypatch.setattr(late_audio.outbox, 'mark', lambda *a, **k: marks.append((a, k)))
    row = {
        'id': 'live-generation',
        'source': 'omi',
        'started_at': T0,
        'client_device_id': 'pendant',
        'data_protection_level': 'standard',
    }
    a = [
        {
            'id': 'a',
            'start': 0.0,
            'end': 20.0,
            'text': 'We agreed to meet on Friday to review the release plan.',
            'speaker_id': 0,
        }
    ]
    b = [
        {
            'id': 'b',
            'start': 30.0,
            'end': 40.0,
            'text': 'Please bring the completed checklist for the team to review.',
            'speaker_id': 0,
        }
    ]
    first = late_audio.ingest_late_transcript('u', row, a)
    second = late_audio.ingest_late_transcript('u', dict(row, id='next-live-generation'), b)
    retry = late_audio.ingest_late_transcript('u', row, a)
    assert first['id'] == second['id'] == retry['id']
    assert second['finished_at'] == T0 + timedelta(seconds=40)
    assert len(second['transcript_segments']) == len(retry['transcript_segments']) == 2
    assert len(marks) == 3
    assert not second['sync_live_target']


@pytest.fixture(scope='module')
def transcript_module():
    from routers.listen import transcripts

    return transcripts


def test_listen_persistence_uses_late_intake_before_live_writes(monkeypatch, transcript_module):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from models.conversation import Conversation
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment
    from routers.listen.transcripts import TranscriptProcessor

    store = StrictFirestore()
    monkeypatch.setattr(
        transcript_module.conversations_db,
        'get_conversation',
        lambda uid, cid, **kw: dict(store.rows[('users', uid, 'conversations', cid)]),
    )
    monkeypatch.setattr(
        late_audio.lifecycle, 'ingest_sync_conversation', lambda uid, incoming, **kw: intake(store, incoming)
    )
    monkeypatch.setattr(late_audio.outbox, 'mark', lambda *a, **kw: None)
    processor = TranscriptProcessor.__new__(TranscriptProcessor)

    async def call(fn, *a, **kw):
        return fn(*a, **kw)

    processor.host = SimpleNamespace(
        request=SimpleNamespace(uid='u'),
        state=SimpleNamespace(capture_timeline_v2=False),
        persistence=SimpleNamespace(call=call),
    )
    processor.host.state.current_conversation_id = 'socket-live'
    processor.host.recording_stt = RecordingSTT(processor.host)
    processor.cache = SimpleNamespace(protection_level='standard')
    original = Conversation(
        id='socket-live',
        created_at=NOW,
        started_at=T0,
        finished_at=NOW,
        source='omi',
        structured=Structured(title=''),
        transcript_segments=[],
    )
    segment = TranscriptSegment(
        id='late-word',
        start=0,
        end=20,
        text='We agreed on Friday to review the test results together.',
        speaker_id=0,
        is_user=False,
    )
    saved, _, _ = asyncio.run(processor._update_live_conversation(original, [segment], [], NOW, T0))
    assert saved.id != 'socket-live'
    assert processor.host.recording_stt.uncertain and not processor.host.recording_stt.words
    assert saved.started_at == T0 and saved.finished_at == T0 + timedelta(seconds=20)
    processor._deliver_segments = AsyncMock()
    asyncio.run(processor._deliver_live_updates(saved, saved.transcript_segments, [], [segment], original.id))
    processor._deliver_segments.assert_not_called()


@pytest.mark.parametrize('empty', [False, True])
def test_sync_target_processing_end_never_extends_recorded_extent_or_search(empty):
    store = StrictFirestore()
    target = chunk('target', T0.timestamp())
    target.update(status='in_progress', created_at=NOW, finished_at=NOW)
    if empty:
        target['transcript_segments'] = []
    store.rows[('users', 'u', 'conversations', 'target')] = target
    # A later sync recording inside the bogus upload-time extent must stay out.
    future = chunk('unrelated', (T0 + timedelta(hours=2)).timestamp())
    future.update(sync_content_revision=1)
    store.rows[('users', 'u', 'conversations', 'unrelated')] = future
    result, _, _ = intake(store, chunk('offline', T0.timestamp() + 30), target_id='target')
    assert result['id'] == ('offline' if empty else 'target')
    assert result['finished_at'] == T0 + timedelta(seconds=39.5)
    assert len(result['transcript_segments']) == (1 if empty else 2)
    assert not store.rows[('users', 'u', 'conversations', 'unrelated')].get('deleted')
    assert 'unrelated' not in result['sync_merged_from']


def test_recorded_audio_tail_survives_later_append_and_retry():
    store = StrictFirestore()
    first = chunk('a', T0.timestamp())
    first['finished_at'] = T0 + timedelta(seconds=70)  # audio continues after last recognized word
    assert intake(store, first)[0]['finished_at'] == T0 + timedelta(seconds=70)
    second = chunk('b', T0.timestamp() + 30)
    result = intake(store, second)[0]
    assert result['finished_at'] == result['sync_recorded_end_at'] == T0 + timedelta(seconds=70)
    assert intake(store, second)[0]['finished_at'] == T0 + timedelta(seconds=70)


def test_sync_extent_rollback_restores_live_target_wall_clock(monkeypatch):
    monkeypatch.setenv('LATE_AUDIO_SYNC_INTAKE_ENABLED', 'false')
    store = StrictFirestore()
    target = chunk('target', T0.timestamp())
    target.update(status='in_progress', finished_at=NOW)
    store.rows[('users', 'u', 'conversations', 'target')] = target
    result, _, _ = intake(store, chunk('offline', T0.timestamp() + 30), target_id='target')
    assert result['finished_at'] == NOW


def test_wal_for_empty_upload_socket_joins_already_transcribed_recording():
    store = StrictFirestore()
    first, _, _ = intake(store, chunk('transcribed', T0.timestamp()))
    socket = chunk('socket', T0.timestamp())
    socket.update(status='in_progress', created_at=NOW, finished_at=NOW, transcript_segments=[])
    store.rows[('users', 'u', 'conversations', 'socket')] = socket
    row, created, _ = intake(store, chunk('wal', T0.timestamp() + 30), target_id='socket')
    assert row['id'] == first['id'] and not created
    assert len(row['transcript_segments']) == 2
    assert row['finished_at'] == T0 + timedelta(seconds=39.5)
    assert store.rows[('users', 'u', 'conversations', 'socket')]['transcript_segments'] == []


def test_stale_capture_origin_cannot_bind_old_wal_to_new_live_speech():
    store = StrictFirestore()
    target = chunk('live', T0.timestamp())
    target.update(status='in_progress', created_at=NOW, finished_at=NOW + timedelta(seconds=10))
    target['transcript_segments'][0].update(start=4 * 3600, end=4 * 3600 + 10)
    store.rows[('users', 'u', 'conversations', 'live')] = target
    result, _, _ = intake(store, chunk('old', T0.timestamp() + 30), target_id='live')
    assert result['id'] == 'old'
    assert result['finished_at'] == T0 + timedelta(seconds=39.5)
    assert store.rows[('users', 'u', 'conversations', 'live')]['transcript_segments'] == target['transcript_segments']


def test_late_words_become_one_line_across_batches_and_a_retry_adds_nothing(monkeypatch):
    store = StrictFirestore()
    monkeypatch.setattr(
        late_audio.lifecycle, 'ingest_sync_conversation', lambda uid, incoming, **kw: intake(store, incoming)
    )
    monkeypatch.setattr(late_audio.outbox, 'mark', lambda *a, **k: None)
    row = {
        'id': 'live',
        'source': 'omi',
        'started_at': T0,
        'client_device_id': 'pendant',
        'data_protection_level': 'standard',
    }

    def word(id_, text, start):
        return {
            'id': id_,
            'text': text,
            'start': start,
            'end': start + 0.2,
            'speaker': 'SPEAKER_00',
            'speaker_id': 1,
            'stt_provider': 'soniox',
            'speaker_id_scope': 'sock:1',
        }

    first = [word('a', 'some', 0.0), word('b', 'orange', 0.5)]
    late_audio.ingest_late_transcript('u', row, first)
    assigned = late_audio.ingest_late_transcript('u', row, [word('c', 'spot.', 1.0)])
    assert [s['text'] for s in assigned['transcript_segments']] == ['some orange spot.']
    retried = late_audio.ingest_late_transcript('u', row, first)
    assert [s['text'] for s in retried['transcript_segments']] == ['some orange spot.']


def test_late_transcript_user_managed_anchor_is_terminal_not_retried(monkeypatch, transcript_module):
    """The live socket must ack a user-managed anchor instead of replaying it."""
    import asyncio
    from types import SimpleNamespace
    from models.conversation import Conversation
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment
    from routers.listen.transcripts import (
        LateTranscriptReplyError,
        LateTranscriptSuperseded,
        TranscriptProcessor,
    )
    from utils.sync.assignment_errors import SyncAssignmentSuperseded

    def guarded(uid, incoming, **kw):
        raise SyncAssignmentSuperseded('sync anchor is user managed')

    monkeypatch.setattr(late_audio.lifecycle, 'ingest_sync_conversation', guarded)
    processor = TranscriptProcessor.__new__(TranscriptProcessor)

    async def call(fn, *a, **kw):
        return fn(*a, **kw)

    processor.host = SimpleNamespace(
        request=SimpleNamespace(uid='u'),
        state=SimpleNamespace(capture_timeline_v2=False, current_conversation_id='socket-live'),
        persistence=SimpleNamespace(call=call),
    )
    processor.host.recording_stt = RecordingSTT(processor.host)
    processor.cache = SimpleNamespace(protection_level='standard')
    original = Conversation(
        id='socket-live',
        created_at=NOW,
        started_at=T0,
        finished_at=NOW,
        source='omi',
        structured=Structured(title=''),
        transcript_segments=[],
    )
    segment = TranscriptSegment(
        id='late-word',
        start=0,
        end=20,
        text='We agreed on Friday to review the test results together.',
        speaker_id=0,
        is_user=False,
    )

    with pytest.raises(LateTranscriptSuperseded) as raised:
        asyncio.run(processor._update_live_conversation(original, [segment], [], NOW, T0))

    # Subclass of the existing terminal handler: callers drop the batch instead
    # of backing off and replaying the same user-authority guard.
    assert isinstance(raised.value, LateTranscriptReplyError)
    assert processor.host.recording_stt.lost
