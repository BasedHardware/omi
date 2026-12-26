"""Historical tier (T1+): the merge builder keeps the marker, and the DB writer records an open-time summary."""

import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

from datetime import datetime, timedelta, timezone

import pytest

import utils.conversations.merge_conversations as merge
import utils.notifications
from database import conversations as db
from models.conversation import Conversation
from tests.unit.test_merge_audio_chunk_copy_failure import _FakeBucket, _install
from tests.unit.test_summary_persistence import writer  # noqa: F401  (fixture)


def _source(cid, minutes, **updates):
    now = datetime.now(timezone.utc)
    row = {
        'id': cid,
        'created_at': now - timedelta(minutes=minutes),
        'started_at': now - timedelta(minutes=minutes),
        'finished_at': now - timedelta(minutes=minutes - 1),
        'language': 'en',
        'source': 'omi',
        'transcript_segments': [],
    }
    row.update(updates)
    return row


def _merged(monkeypatch, sources):
    monkeypatch.setattr(
        merge.conversations_db, 'get_conversation', lambda _uid, cid: next(c for c in sources if c['id'] == cid)
    )
    _install(monkeypatch, chunks_by_conv={}, bucket=_FakeBucket())
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *_a, **_k: [])
    monkeypatch.setattr(merge, 'is_audio_merge_dispatch_enabled', lambda: False)
    monkeypatch.setattr(merge.lifecycle_service, 'complete', lambda *_a, **_k: None)
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', lambda *_a, **_k: None)
    monkeypatch.setattr(utils.notifications, 'send_merge_completed_message', lambda *_a, **_k: None)
    created = {}
    monkeypatch.setattr(
        merge.lifecycle_service, 'create_processing_conversation', lambda uid, data: created.update(data=data)
    )
    merge.perform_merge_async('u1', [s['id'] for s in sources], reprocess=False)
    return created['data']


def test_merging_a_historical_source_keeps_the_merged_row_historical(monkeypatch, no_regional_merge_routes):
    data = _merged(monkeypatch, [_source('old', 2, processing_tier='historical'), _source('recent', 1)])
    assert data['processing_tier'] == 'historical'


def test_merging_ordinary_sources_stays_ordinary(monkeypatch, no_regional_merge_routes):
    data = _merged(monkeypatch, [_source('a', 2), _source('b', 1)])
    assert data.get('processing_tier') is None


def test_merging_a_placed_card_keeps_its_run_id_so_undo_counts_the_result(monkeypatch, no_regional_merge_routes):
    placed = _source('placed', 2, processing_tier='historical', recovery_run_id='pilot-1')
    data = _merged(monkeypatch, [placed, _source('recent', 1)])
    assert data['recovery_run_id'] == 'pilot-1' and data['external_data']['merge_metadata']
    assert 'recovery_run_id' not in _merged(monkeypatch, [_source('a', 2), _source('b', 1)])


def test_a_merged_row_lists_every_conversation_it_holds_through_earlier_merges(monkeypatch, no_regional_merge_routes):
    before = {'merge_metadata': {'source_conversation_ids': ['a', 'b']}}
    first = _source('c', 3, external_data=before)  # merged before the list was stored
    second = _merged(monkeypatch, [first, _source('d', 2)])
    third = _merged(monkeypatch, [{**second, 'id': 'e'}, _source('f', 1)])

    assert second['merged_source_ids'] == ['c', 'd', 'a', 'b']
    assert third['merged_source_ids'] == ['e', 'f', 'c', 'd', 'a', 'b']
    # Apps and webhooks get the model, so they learn no more ids than before.
    assert third['external_data']['merge_metadata']['source_conversation_ids'] == ['e', 'f']
    assert 'merged_source_ids' not in Conversation(**third).model_dump()


def test_the_list_of_merged_conversations_is_capped_and_keeps_the_direct_sources(monkeypatch, no_regional_merge_routes):
    long = _source('c', 2, merged_source_ids=[f'old-{n}' for n in range(500)])
    ids = _merged(monkeypatch, [long, _source('d', 1)])['merged_source_ids']
    assert len(ids) == 200 and ids[:3] == ['c', 'd', 'old-0']


def _historical_existing(writer):
    writer.document.update(
        processing_tier='historical',
        terminal_no_derived_effects=True,
        summary_blocked_reason='historical_on_open',
        summary_output_present=False,
    )
    for name in ('summary_due_at', 'summary_title_provenance'):
        writer.document.pop(name, None)


def _payload(overview):
    return {
        'id': 'c',
        'status': 'completed',
        'sync_content_revision': 3,
        'data_protection_level': 'standard',
        'processing_tier': 'historical',
        'terminal_no_derived_effects': True,
        'structured': {'title': 'Planning the garden', 'overview': overview},
    }


def test_an_open_time_summary_is_recorded_as_delivered(writer):
    _historical_existing(writer)
    assert db.persist_processing_result_with_lifecycle('u', _payload('We chose what to plant.'))
    committed = writer.commits[-1]
    assert committed['summary_completed_at'] and committed['summary_title_provenance'] == 'generated'
    assert committed['summary_blocked_reason'] is None and committed.get('summary_due_at') is None


def test_an_empty_historical_write_keeps_its_open_time_block(writer):
    _historical_existing(writer)
    assert db.persist_processing_result_with_lifecycle('u', _payload(''))
    committed = writer.commits[-1]
    assert committed['summary_blocked_reason'] == 'historical_on_open'
    assert not committed.get('summary_completed_at')


@pytest.mark.parametrize('after', ['ordinary_join', 'opened'])
def test_late_automatic_idle_result_cannot_restore_deferred_policy(writer, after):
    writer.document['idle_backlog'] = {'conversation_id': 'c', 'opened_at': 12} if after == 'opened' else None
    stale = dict(_payload(''), _idle_automatic=True, deferred=True)
    assert not db.persist_processing_result_with_lifecycle('u', stale)
    assert writer.commits == [None]  # The read-only transaction commits without a document mutation.


@pytest.mark.parametrize('reason', ['placement_undone', 'below_word_minimum'])
@pytest.mark.parametrize('method', ['lifecycle', 'upsert'])
def test_in_flight_idle_title_persist_preserves_home_visibility(writer, reason, method):
    """An automatic idle title pass loaded before --undo (or the Home gate) must not re-list the hidden card."""
    writer.document.update(
        idle_backlog={'conversation_id': 'c', 'mode': 'title_emoji', 'overview': True},
        home_hidden=True,
        home_hidden_reason=reason,
        home_list_visible=False,
        structured={'title': 'Stand-in', 'title_provenance': 'server_minimum'},
    )
    stale = dict(
        _payload('Generated overview.'),
        _idle_automatic=True,
        home_hidden=False,
        home_hidden_reason=None,
        recording=None,
    )
    if method == 'lifecycle':
        assert db.persist_processing_result_with_lifecycle('u', stale)
    else:
        db.upsert_conversation_with_lifecycle('u', stale)
    committed = writer.commits[-1]
    assert 'home_hidden' not in committed and 'home_hidden_reason' not in committed
    assert committed['home_list_visible'] is False
    assert (writer.document['home_hidden'], writer.document['home_hidden_reason']) == (True, reason)
    assert writer.document['home_list_visible'] is False
