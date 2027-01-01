"""The notes of a synced conversation follow the same card read, through the callback and its legacy copy."""

import time
from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from database import batch_privacy_cert, conversations as conversations_db
from database.conversations_v3_fence import ProcessingPersistenceFenced
from tests.unit import test_recording_intervals_unknown as copies
from tests.unit.test_recording_retry import CARD, CUTS, NOW, builder, client, cut, settings  # noqa: F401
from utils.conversations import lifecycle, media_disclosure, recording_intervals
from utils.conversations.summary_delivery import PROCESS_CONTEXT
from utils.enrichment import callback, outbox
from utils.enrichment.retry_reason import FirstSummaryCallbackPending
from utils.sync import go_finalization, legacy_segment_core as legacy, processing_hold

ENTRIES = {'callback': (callback, 'enrich_conversation'), 'legacy': (legacy, '_reprocess_conversation_after_update')}


@pytest.fixture(params=ENTRIES)
def notes(request, client, builder, monkeypatch):  # noqa: F811
    """One delivery for a stored conversation. ``during`` runs while the notes are written."""
    module, name = ENTRIES[request.param]
    client.rows[CARD].update(v3_derived=False, status='processing', tile_state=None, v3_process_failed=False)
    seen = SimpleNamespace(
        calls=0, saved=0, during=lambda: None, builder=builder, rows=client.rows, complete=Mock(), hold=Mock()
    )
    seen.load = lambda: deepcopy(client.rows[CARD])

    def process(**kwargs):
        seen.calls += 1
        seen.during()
        if kwargs.get('before_persist'):
            kwargs['before_persist'](kwargs['conversation'])
        seen.saved += 1
        return SimpleNamespace(discarded=False, structured={'title': 'Plan', 'overview': 'Notes'})

    def deliver(context=None):
        token = PROCESS_CONTEXT.set(context)
        try:
            return getattr(module, name)('u', 'card', 'en')
        finally:
            PROCESS_CONTEXT.reset(token)

    permit = MagicMock(denied=None)
    monkeypatch.setattr(module, 'process_conversation', process)
    monkeypatch.setattr(module, 'claim_from_snapshot', lambda *args: True)
    monkeypatch.setattr(module, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(batch_privacy_cert, 'authorize_precall', lambda *args: permit)
    monkeypatch.setattr(go_finalization, 'callback_source', lambda *args, **kwargs: (seen.load(), False))
    monkeypatch.setattr(go_finalization, 'notes_for_processing', lambda *args: nullcontext())
    monkeypatch.setattr(lifecycle, 'complete', seen.complete)
    monkeypatch.setattr(conversations_db, 'complete_sync_processing_hold', seen.hold)
    monkeypatch.setattr(processing_hold, 'admission', lambda *args, **kwargs: ('ready', None))
    seen.deliver = deliver
    return seen


def test_a_whole_card_gets_its_notes(notes):
    context = {}
    assert notes.deliver(context).structured['overview'] == 'Notes'
    assert (notes.calls, notes.saved) == (1, 1) and context == {}
    notes.complete.assert_not_called()


@pytest.mark.parametrize('held', [False, True])
@pytest.mark.parametrize('during', [False, True])
@pytest.mark.parametrize('how', CUTS)
def test_a_changed_card_is_closed_without_notes(notes, client, how, during, held):  # noqa: F811
    if during:
        notes.during = lambda: cut(client, how)
    else:
        cut(client, how)
    context = {'sync_hold': True} if held else {}
    assert notes.deliver(context) is None
    assert notes.calls == during and notes.saved == 0
    assert context['hold_skipped'] and 'defer_reason' not in context
    notes.complete.assert_called_once_with('u', 'card')
    assert [call.args[-1] for call in notes.hold.call_args_list] == [None] * held
    assert not notes.rows[CARD]['v3_process_failed']


def test_a_changed_card_is_closed_without_a_delivery_context(notes, client):  # noqa: F811
    cut(client)
    assert notes.deliver() is None
    assert notes.calls == 0
    notes.complete.assert_called_once_with('u', 'card')


@pytest.mark.parametrize('during', [False, True])
def test_a_failed_read_keeps_the_obligation(notes, during):
    fail = lambda: setattr(notes.builder, 'unreadable', True)
    if during:
        notes.during = fail
    else:
        fail()
    context = {}
    assert notes.deliver(context) is None
    assert context['defer_reason'] == 'card_unreadable' and 'hold_skipped' not in context
    assert 0 < context['defer_until'] - time.time() <= outbox.LIVE_DEFER_SECONDS
    with pytest.raises(FirstSummaryCallbackPending):
        notes.deliver()
    assert notes.saved == 0
    notes.complete.assert_not_called()
    notes.hold.assert_not_called()

    notes.builder.unreadable, notes.during = False, lambda: None
    assert notes.deliver({}).structured['overview'] == 'Notes'


def test_a_card_that_stays_unreadable_is_asked_for_hourly():
    context = {'defer_reason': 'card_unreadable', 'defer_until': 1120.0}
    assert outbox.custody_defer_until(context, 1000.0, 1000.0) == 1120.0
    stuck = 1000.0 + outbox.STUCK_DEFER_GRACE_SECONDS
    assert outbox.custody_defer_until(context, 1000.0, stuck) == stuck + outbox.STUCK_DEFER_POLL_SECONDS


def test_another_fence_is_not_a_card_refusal(notes):
    def during():
        raise ProcessingPersistenceFenced('v3_processing_not_completed')

    notes.during = during
    with pytest.raises(ProcessingPersistenceFenced):
        notes.deliver({})
    notes.complete.assert_not_called()


def test_a_recording_keeps_its_short_path(notes, client, monkeypatch):  # noqa: F811
    client.rows[CARD].update(recording=True, status='completed')
    monkeypatch.setattr(media_disclosure, 'read_card', Mock(side_effect=AssertionError('no notes, no read')))
    context = {}
    assert notes.deliver(context) is None
    assert notes.calls == 1 and context == {'hold_skipped': True}


@pytest.mark.parametrize('held', [False, True])
@pytest.mark.parametrize('created_later', [False, True])
def test_a_synced_card_is_read_with_its_own_creation_time(
    notes, client, monkeypatch, created_later, held  # noqa: F811
):
    row = client.rows[CARD]
    row.pop('v3_recording_ids')
    row.pop('v3_derived')
    row.update(
        # A stand-in title is replaced on the way to the notes.
        structured={'title': 'Stand-in', 'overview': '', 'title_provenance': 'server_minimum'},
        user_title=None,
        summary_retryable=False,
        created_at=NOW,
        finished_at=row['started_at'] + timedelta(seconds=9),
    )
    row['transcript_segments'][0]['speaker_id_scope'] = 'sync:wal-1'
    span = {'started_at': row['started_at'], 'finished_at': row['finished_at']}
    other = {
        **span,
        'deleted_spans': [{'start': span['started_at'], 'end': span['finished_at'], 'conversation_id': 'part'}],
        'transcript_segments': [{**row['transcript_segments'][0], 'speaker_id_scope': 'socket:0'}],
    }
    reader = copies.Client([copies.Doc('live', other)], marker=copies.PERSON)
    evidence = recording_intervals.evidence
    monkeypatch.setattr(recording_intervals, 'evidence', lambda uid, rows, **_: evidence(uid, rows, client=reader))
    snapshot = SimpleNamespace(
        id='card',
        exists=True,
        create_time=copies.AT + timedelta(hours=created_later),
        update_time=NOW,
        to_dict=lambda: deepcopy(row),
    )
    monkeypatch.setattr(conversations_db, 'db', MagicMock())  # No photos.
    context = {'sync_hold': True} if held else {}
    source = conversations_db.get_conversation('u', 'card', source_snapshot=snapshot, defer_home_title=held)
    notes.load = lambda: source
    notes.deliver(context)
    assert notes.calls == notes.saved == (not created_later)
    assert notes.complete.called is created_later
