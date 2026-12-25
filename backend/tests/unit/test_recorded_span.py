"""Clock contract: placement uses evidence, scheduling receives explicit arrival."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from models.recorded_span import RecordedClock, RecordedSpan
from utils.conversations.recorded_time import conversation_span, span_fields, write_span
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

T0 = datetime(2026, 10, 29, tzinfo=timezone.utc)


def test_live_processing_wall_is_not_recording_end():
    row = dict(
        started_at=T0,
        finished_at=T0 + timedelta(hours=5),
        status='in_progress',
        transcript_segments=[{'start': 5, 'end': 20}],
    )
    span = conversation_span(row)
    assert (span.recorded_start, span.recorded_end) == (T0 + timedelta(seconds=5), T0 + timedelta(seconds=20))
    assert span.clock == RecordedClock.legacy
    assert conversation_span(dict(row, transcript_segments=[])).recorded_end == T0


def test_sync_receipt_proves_silent_tail_and_write_stamps_arrival():
    row = dict(
        started_at=T0,
        finished_at=T0 + timedelta(hours=5),
        sync_recorded_end_at=T0 + timedelta(seconds=30),
        sync_content_revision=1,
        transcript_segments=[{'start': 5, 'end': 20}],
    )
    stamped = write_span(row, arrival_at=T0 + timedelta(hours=6))
    assert stamped['recorded_end'] == T0 + timedelta(seconds=30)
    assert stamped['clock'] == RecordedClock.device
    assert stamped['arrival_at'] == T0 + timedelta(hours=6)
    assert write_span(dict(row, **stamped), arrival_at=T0 + timedelta(hours=7))['arrival_at'] == stamped['arrival_at']


def test_lazy_read_is_pure_and_does_not_consult_now():
    row = dict(started_at=T0, finished_at=T0 + timedelta(seconds=30), created_at=T0 + timedelta(hours=4))
    before = deepcopy(row)
    assert span_fields(row)['recorded_end'] == row['finished_at']
    assert row == before
    with pytest.raises(ValueError):
        RecordedSpan(recorded_start=T0, recorded_end=T0 - timedelta(seconds=1), clock='device')


def test_boundary_modules_cannot_read_ambient_wall_clock():
    root = Path(__file__).resolve().parents[2]
    files = [
        'utils/boundary_evidence/boundaries.py',
        'utils/conversations/recorded_time.py',
        'models/conversation_continuity.py',
    ]
    for file in files:
        assert not re.search(r'\b(?:time\.time|datetime\.(?:now|utcnow))\s*\(', (root / file).read_text()), file


def test_missing_capture_timeline_fails_before_acknowledging_held_audio(monkeypatch):
    from utils.sync import live_cap_hold

    hold = live_cap_hold.LiveHeldAudio.__new__(live_cap_hold.LiveHeldAudio)
    receiver = SimpleNamespace(
        _cap_decided_spans=[], host=SimpleNamespace(state=SimpleNamespace(conversation_sample_ranges=[]))
    )
    with pytest.raises(RuntimeError, match='requires recorded capture timeline'):
        hold.observe(receiver, b'\0' * 320, 16000, 0, False)
    assert receiver._cap_decided_spans == []


def test_llm_measurement_is_on_without_revision_reuse_and_has_bounded_labels(monkeypatch, caplog):
    from utils.sync import repeat_work_metrics as metrics

    before = metrics.PHASE_A_CALLS.labels('other', 'completed')._value.get()
    token = metrics._scope.set(('synthetic-user', SimpleNamespace(id='synthetic-conversation')))
    try:
        with caplog.at_level('INFO'):
            metrics.record_llm_call('completed', 'user-controlled-feature')
            metrics.record_survivor_refresh('synthetic-user', 'synthetic-conversation', 'synthetic-episode')
    finally:
        metrics._scope.reset(token)
    assert metrics.PHASE_A_CALLS.labels('other', 'completed')._value.get() == before + 1
    assert 'feature=other' in caplog.text
    assert 'synthetic-user' not in caplog.text and 'synthetic-episode' not in caplog.text


def test_create_never_reads_retired_episode_links_and_writes_no_ghost_row(monkeypatch):
    from database import conversation_recorded_time
    from tests.unit.fixtures import strict_firestore_transaction as strict

    store = StrictFirestore()
    read_paths = []
    original_get = strict.StrictFirestoreDocument.get

    def spy_get(self, *args, **kwargs):
        read_paths.append(self.path)
        return original_get(self, *args, **kwargs)

    monkeypatch.setattr(strict.StrictFirestoreDocument, 'get', spy_get)
    payload = {'id': 'new', 'status': 'in_progress', 'started_at': T0, 'created_at': T0}
    conversation_recorded_time.stamp_for_write(payload)
    assert ('users', 'u', 'conversations', 'new') not in store.rows
    assert conversation_recorded_time.create_if_absent('u', payload, firestore_client=store) == (True, False)
    saved = store.rows[('users', 'u', 'conversations', 'new')]
    assert 'episode_id' not in saved
    assert saved['recorded_start'] == saved['recorded_end'] == T0
    assert saved['clock'] == 'live_capture' and saved['arrival_at'] is not None
    assert conversation_recorded_time.create_if_absent('u', payload, firestore_client=store) == (False, False)
    # The retired Episodes engine's links (SCA-5535) are never consulted.
    assert read_paths and not any('episode_links' in path for path in read_paths)


def test_create_that_arrives_after_the_delete_adds_no_row():
    from database import conversation_recorded_time

    store = StrictFirestore()
    store.rows[('users', 'u', 'deleted_conversations', 'gone')] = {'conversation_id': 'gone'}
    payload = {'id': 'gone', 'status': 'in_progress', 'started_at': T0, 'created_at': T0}
    conversation_recorded_time.stamp_for_write(payload)
    assert conversation_recorded_time.create_if_absent('u', payload, firestore_client=store) == (False, False)
    assert ('users', 'u', 'conversations', 'gone') not in store.rows


@pytest.mark.parametrize('deleted', [False, True])
def test_processing_result_that_arrives_after_the_delete_adds_no_row(monkeypatch, deleted):
    from database import conversations

    store = StrictFirestore()
    monkeypatch.setattr(conversations, 'db', store)
    if deleted:
        store.rows[('users', 'u', 'deleted_conversations', 'c')] = {'conversation_id': 'c'}
    conversations.upsert_conversation_with_lifecycle(
        'u',
        {
            'id': 'c',
            'status': 'completed',
            'started_at': T0,
            'created_at': T0,
            'transcript_segments': [],
            'data_protection_level': 'standard',
        },
    )
    assert (('users', 'u', 'conversations', 'c') in store.rows) is not deleted


def test_conversation_write_paths_never_name_retired_episode_links():
    # Create and processing writes (upsert_conversation_with_lifecycle) used to
    # adopt an episode_links membership; that collection is retired (SCA-5535).
    root = Path(__file__).resolve().parents[2]
    for file in ('database/conversation_recorded_time.py', 'database/conversations.py'):
        assert 'episode_links' not in (root / file).read_text(), file


def test_arrival_cannot_manufacture_a_missing_recorded_origin():
    assert (
        conversation_span({'created_at': T0, 'finished_at': T0 + timedelta(hours=5), 'status': 'in_progress'}) is None
    )


def test_new_import_stamps_real_arrival_instead_of_its_historical_created_date(monkeypatch):
    from database import conversation_recorded_time
    from models.conversation import Conversation

    arrived = T0 + timedelta(days=3)
    monkeypatch.setattr(conversation_recorded_time, 'datetime', SimpleNamespace(now=lambda zone: arrived))
    imported = Conversation(
        id='new-import',
        created_at=T0,
        started_at=T0,
        finished_at=T0 + timedelta(seconds=20),
        structured={},
        source='external_integration',
    )
    assert imported.arrival_at is None
    payload = imported.model_dump()
    conversation_recorded_time.stamp_for_write(payload)
    assert payload['arrival_at'] == arrived
    assert payload['recorded_start'] == T0 and payload['recorded_end'] == T0 + timedelta(seconds=20)
    assert payload['clock'] == 'imported'

    unknown = imported.model_copy(update={'started_at': None, 'finished_at': None}).model_dump()
    conversation_recorded_time.stamp_for_write(unknown)
    assert unknown['recorded_start'] is None and unknown['recorded_end'] is None
    assert unknown['arrival_at'] == arrived and unknown['clock'] == 'imported'


def test_timing_projection_never_serializes_display_fields():
    class Recording:
        started_at = T0
        transcript_segments = [SimpleNamespace(start=3, end=15)]
        status = 'in_progress'

        def model_dump(self):
            raise AssertionError('unrelated display serialization')

    span = conversation_span(Recording())
    assert (span.recorded_start, span.recorded_end) == (T0 + timedelta(seconds=3), T0 + timedelta(seconds=15))


@pytest.mark.parametrize('start,end', [(T0, None), (None, T0), (T0, T0 - timedelta(seconds=1))])
def test_invalid_explicit_span_does_not_fall_back_to_legacy_wall(start, end):
    assert (
        conversation_span(
            dict(recorded_start=start, recorded_end=end, started_at=T0, finished_at=T0 + timedelta(hours=3))
        )
        is None
    )
