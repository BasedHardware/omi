"""A kept sync piece held for notes shows on Home as Processing, not as a hidden fragment.

Shape from prod 2026-11-18: a phone-WAL piece of an open batch-only live capture.
Its server-minimum title and moving finished_at kept it under the settling hold
for as long as the capture lasted, so Home showed neither row.
"""

from datetime import datetime, timedelta, timezone

import pytest

from database import conversations as conversations_db
from utils.conversations import home_step
from utils.conversations.fragment_visibility import (
    SETTLING_MAX_HOLD_SECONDS,
    held_for_notes,
    is_settling_fragment,
)

NOW = datetime.now(timezone.utc)


def piece(id='piece', **updates):
    row = {
        'id': id,
        'status': 'completed',
        'source': 'omi',
        'discarded': False,
        'created_at': NOW - timedelta(minutes=18),
        'started_at': NOW - timedelta(minutes=18),
        'finished_at': NOW - timedelta(seconds=20),
        'structured': {'title': "Yo, what's up?", 'overview': '', 'title_provenance': 'server_minimum'},
        'sync_relevance': 'keep',
        'has_content': True,
        'sync_content_revision': 40,
        'sync_processing_hold': {
            'held': True,
            'pending_since': (NOW - timedelta(minutes=18)).timestamp(),
            'last_content_at': (NOW - timedelta(seconds=15)).timestamp(),
        },
        'sync_bridge_pending': {'target_id': 'live', 'expires_at': (NOW - timedelta(minutes=8)).timestamp()},
    }
    row.update(updates)
    return row


def released(row):
    return {**row, 'sync_processing_hold': {'held': False}, 'sync_bridge_pending': None}


def test_the_held_piece_is_a_processing_row_on_the_legacy_home_list():
    row = piece()
    assert held_for_notes(row)
    assert not is_settling_fragment(row, show_held=True)
    assert conversations_db.is_visible_conversation(row, presentation=True, show_held=True)
    assert home_step.classify(row, show_held=True) == home_step.WRITING_NOTES


def go_piece(**updates):
    """Go Batch's own row after its first text (batchconv completeFirstText): a debt, no hold and no hint."""
    row = released(piece())
    del row['sync_relevance'], row['sync_processing_hold'], row['sync_bridge_pending']
    pending = NOW.timestamp()
    row.update(sync_batch_session_id='piece', summary_first_pending_at=pending, summary_due_at=pending + 72 * 3600)
    return {**row, **updates}


def test_a_go_upload_stays_on_the_legacy_home_list_after_its_first_text():
    before = go_piece(status='processing', has_content=False, summary_due_at=None)
    assert conversations_db.is_visible_conversation(before, presentation=True, show_held=True)
    row = go_piece()
    assert conversations_db.is_visible_conversation(row, presentation=True, show_held=True)
    assert home_step.classify(row, show_held=True) == home_step.WRITING_NOTES
    assert not conversations_db.is_visible_conversation(row, presentation=True)  # other readers wait, as before


@pytest.mark.parametrize(
    'change',
    [
        {'summary_due_at': None},
        {'sync_batch_session_id': 'another-row'},
        {'sync_relevance': 'review'},
        {'has_content': False},
        {'recording': True},
        {'summary_completed_at': NOW},
        {'finished_at': NOW - timedelta(seconds=SETTLING_MAX_HOLD_SECONDS)},
    ],
)
def test_a_go_row_that_waits_for_nothing_is_not_held(change):
    assert not held_for_notes(go_piece(**change))


def test_every_other_reader_keeps_the_settling_hold():
    row = piece()
    assert is_settling_fragment(row)
    assert not conversations_db.is_visible_conversation(row, presentation=True)
    assert home_step.classify(row) == home_step.NOISE


@pytest.mark.parametrize('layer', [{'recording': True}, {'v3_derived': True}])
def test_v3_layer_rows_never_qualify(layer):
    row = piece(**layer)
    assert not held_for_notes(row)
    assert is_settling_fragment(row, show_held=True)


def test_without_a_hold_the_stand_in_still_waits_off_home():
    assert is_settling_fragment(released(piece()))


@pytest.mark.parametrize(
    'waiting',
    [
        {'sync_bridge_pending': None},
        {'sync_processing_hold': {'held': False}},
    ],
)
def test_either_the_quiet_hold_or_the_live_bridge_is_enough(waiting):
    row = piece(**waiting)
    assert held_for_notes(row) and home_step.classify(row, show_held=True) == home_step.WRITING_NOTES


@pytest.mark.parametrize(
    'filler',
    [
        {'sync_relevance': 'review'},
        {'has_content': False},
        {'summary_blocked_reason': 'content_below_floor'},
        {'relevance_decision': {'verdict': 'keep', 'decided_by': 'rule', 'reason': 'content_below_floor'}},
        {'relevance_decision': {'verdict': 'discard', 'decided_by': 'rule', 'reason': 'filler_only'}},
        {'relevance_decision': {'verdict': 'discard', 'decided_by': 'model', 'reason': 'low_signal'}},
        {'discarded': True},
        {'summary_blocked_reason': 'local_only'},
        {'deleted': True, 'sync_merged_into': 'live'},
    ],
)
def test_filler_blocked_and_merged_pieces_stay_off_home(filler):
    row = piece(**filler)
    assert not held_for_notes(row)
    assert not conversations_db.is_visible_conversation(row, presentation=True, show_held=True)


def test_the_open_bridge_window_still_hides_the_piece():
    row = piece(sync_bridge_pending={'target_id': 'live', 'expires_at': (NOW + timedelta(minutes=5)).timestamp()})
    assert held_for_notes(row)
    assert not conversations_db.is_visible_conversation(row, presentation=True, show_held=True)


def test_a_lost_obligation_cannot_keep_the_row_processing():
    stale = (NOW - timedelta(seconds=SETTLING_MAX_HOLD_SECONDS)).timestamp()
    row = piece(
        finished_at=NOW - timedelta(seconds=SETTLING_MAX_HOLD_SECONDS),
        sync_processing_hold={'held': True, 'last_content_at': stale},
    )
    assert not held_for_notes(row)
    assert home_step.classify(row, show_held=True) == home_step.NOISE


def test_arrival_clock_wins_over_an_old_recorded_end():
    # Offline backlog: recorded hours ago, uploaded and held now.
    row = piece(finished_at=NOW - timedelta(hours=6))
    assert held_for_notes(row) and home_step.classify(row, show_held=True) == home_step.WRITING_NOTES
    assert home_step.classify(row) == home_step.NOISE


def test_landed_notes_are_ready_even_while_the_bridge_field_remains():
    row = piece(structured={'title': 'Planning the launch', 'overview': 'We set the date.'})
    assert home_step.classify(row, show_held=True) == home_step.READY


@pytest.mark.parametrize('landed', [{'summary_completed_at': NOW.timestamp()}, {'summary_output_present': True}])
def test_a_landed_summary_with_a_stale_bridge_is_not_writing_notes(landed):
    # A standalone run leaves sync_bridge_pending in place; only assignment pops it.
    row = piece(summary_title_provenance='server_minimum', sync_processing_hold={'held': False}, **landed)
    assert row['structured']['title_provenance'] == 'server_minimum' and row['sync_bridge_pending']['target_id']
    assert not held_for_notes(row)
    assert home_step.classify(row, show_held=True) == home_step.classify(row) == home_step.READY


def test_a_v3_gate_redis_miss_reads_as_legacy_for_the_cache_window(monkeypatch):
    # Known limit: capable_cached fails closed and caches False for READ_CACHE_SECONDS.
    # The live route reads the same gate, so the app shows legacy Home in that window too.
    from config import conversations_v3
    from utils.conversations.v3 import client_capability
    from utils.conversations import beta_client_marker as client_gate

    class _Down:
        def exists(self, *_):
            raise ConnectionError('redis down')

    monkeypatch.delenv('CONVERSATIONS_V3', raising=False)
    monkeypatch.delenv('CONVERSATIONS_V3_STAGE', raising=False)
    monkeypatch.setattr(client_capability, '_read_cache', {})
    monkeypatch.setattr(client_capability.redis_db, 'r', _Down())
    monkeypatch.setattr(client_gate, '_seen_cache', {})
    monkeypatch.setattr(client_gate, 'client_seen', lambda uid: True)
    monkeypatch.setattr(conversations_v3, 'in_rollout_cohort', lambda uid, name: False)
    assert conversations_v3.conversations_v3_enabled('u') is False
    assert client_capability._read_cache['u'][0] is False
