"""Compact Home rows require explicit evidence before skipping copy checks."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from tests.unit.test_recording_intervals_unknown import AT, Client, Doc, card, record
from utils.conversations import media_disclosure as media, recording_intervals as intervals
from utils.conversations.v3 import Conflict


@pytest.mark.parametrize(
    'fields,needed',
    [
        ({}, True),
        ({'has_sync_speech': None}, True),
        ({'has_sync_speech': 0}, True),
        ({'has_sync_speech': True}, True),
        ({'has_sync_speech': False}, True),
        ({'has_sync_speech': False, 'has_sync_speech_revision': None}, False),
        ({'has_sync_speech': False, 'has_sync_speech_revision': 1, 'sync_content_revision': 1}, False),
        ({'has_sync_speech': False, 'has_sync_speech_revision': True, 'sync_content_revision': 1}, True),
        ({'has_sync_speech': False, 'has_sync_speech_revision': 1, 'sync_content_revision': 2}, True),
        ({'has_sync_speech': False, 'sync_content_revision': 1}, True),
        ({'has_sync_speech': False, 'has_sync_speech_revision': None, 'sync_live_target': False}, True),
    ],
)
def test_compact_probes(fields, needed):
    row = dict(id='card', v3_recording_ids=['source'], started_at=AT, **fields)
    assert intervals.has_sync(row) is needed
    assert media.disclosure_probes_needed([row]) == (True, needed)
    client = Client([])
    assert intervals.evidence('owner', [row], cards=True, client=client) == {}
    assert client.reads == (2 if needed else 0)


def test_legacy_projection_keeps_its_read_path():
    row = {'id': 'legacy'}
    client = Client([])
    assert intervals.has_sync(row)
    assert media.disclosure_probes_needed([row]) == (False, False)
    assert intervals.evidence('owner', [row], cards=True, client=client) == {}
    assert client.reads == 0


@pytest.mark.parametrize('failure', ['incomplete', 'retryable'])
def test_uncertain_shared_sources_force_a_fresh_read(monkeypatch, failure):
    client = Mock()
    monkeypatch.setattr(media, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(media, 'deleted_ids', Mock(return_value=set()))
    shared = intervals.Sources(client, None)
    setattr(shared, failure, True)
    read = Mock(return_value={})
    monkeypatch.setattr(intervals, 'evidence', read)
    full = card()
    compact = dict(full, sync_content_revision=1)
    compact.pop('transcript_segments')
    reload = Mock(return_value=[full])
    media.visible_cards('owner', [compact], owner=True, load=reload, budget=Mock(), copy_sources=shared)
    with pytest.raises(media.CardUnreadable):
        media.read_card('owner', 'card', full, owner=True, for_notes=True, copy_sources=shared)
    reload.assert_called_once_with(['card'])
    read.assert_called_once()
    assert read.call_args.args[1] == [full]


def test_unread_source_retries_once_for_equal_windows_and_holds_both(monkeypatch):
    client = Client([Doc('lost', record())], changed={'lost'})
    monkeypatch.setattr(intervals, 'get_firestore_client', lambda: client)
    now = datetime.now(timezone.utc)
    rows = {key: dict(card(), id=key, v3_pending=True, v3_pending_since=now) for key in ('first', 'second')}
    sources, held = intervals.builder_evidence('owner', list(rows.values()), {}, rows, derive=False)
    assert held == {'first', 'second'}
    assert all(source is not None and source.incomplete and source.retryable for source in sources.values())
    # Two probes for the pass and two for the shared retry, previously six.
    assert client.reads == 4


def test_overflow_coalesces_scans_and_fences_loss_of_coverage(monkeypatch):
    old = AT - timedelta(days=7)
    client = Client([Doc(str(i), dict(started_at=old)) for i in range(65)])
    stream = client.stream
    monkeypatch.setattr(client, 'stream', lambda transaction=None, **kw: stream(**kw))
    rows = [
        dict(
            card(),
            id=str(i),
            started_at=AT + timedelta(days=2 * i),
            finished_at=AT + timedelta(days=2 * i + 1, seconds=-60),
        )
        for i in range(9)
    ]
    probe = {}
    sources = intervals.evidence('owner', rows, client=client, versions=probe)
    # Two probes and eight scans cover nine disjoint windows, even on a sparse page.
    assert sources is not None and not sources.incomplete and client.reads == 10
    assert len(probe['windows']) == 9 and probe['covered'] == 8
    assert probe['pages'] == 15 and not probe['probes'] and not probe['near']
    # One extra page for every scan exceeds the shared allowance during commit.
    client.window = [Doc(str(i), dict(started_at=AT)) for i in range(129)]
    with pytest.raises(Conflict, match='source_changed'):
        intervals.check_builder_evidence('owner', {'card': {'_v3_evidence': probe}}, client, Mock())


def test_notes_identity_and_level_migration_preserve_sync_revision(monkeypatch):
    from database import conversations as conversations_db

    existing = {
        'id': 'card-1',
        'data_protection_level': 'standard',
        'sync_content_revision': 3,
        'sync_live_target': True,
        'record_lane_owner': 'batch_live_v1',
        'visibility': 'private',
        'status': 'completed',
    }
    segments = [{'id': 's1', 'text': 'hello', 'start': 0.0, 'end': 1.0, 'speaker_id': 0}]

    # F2: _stage_notes_identity encode callback must preserve sync_content_revision and live metadata.
    captured = {}

    def fake_stage(transaction, user_ref, write_data, current, *, decode_segments, decode_receipt, encode):
        captured.update(encode({'transcript_segments': segments}, 'owner', 'standard'))

    monkeypatch.setattr(conversations_db, 'stage_notes_identity', fake_stage)
    getattr(conversations_db, '_stage_notes_identity')(Mock(), Mock(), dict(existing), existing)
    assert captured['has_sync_speech'] is False
    assert captured['has_sync_speech_revision'] == 3

    # F3: migrate_conversations_level_batch must pass conversation_state=current.
    prepared = getattr(conversations_db, '_prepare_conversation_for_write')(
        {'data_protection_level': 'enhanced', 'transcript_segments': segments},
        'owner',
        'enhanced',
        conversation_id='card-1',
        conversation_state=existing,
    )
    assert prepared['has_sync_speech'] is False
    assert prepared['has_sync_speech_revision'] == 3
