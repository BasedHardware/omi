"""SCA-10339: an enrichment delivery for a v3 recording source settles with no empty-output strike.

Before, ``process_conversation``'s recording short path returned an empty structure with no model call, and the
consumer counted it as three empty first summaries per recording (about 108k blocks a day on backend-integration).
The settle runs where ``process_conversation`` would, after every gate the full run passes.
"""

from unittest.mock import MagicMock, Mock

import pytest

from tests.unit.test_sync_pending_live_bridge import live_row, pending  # noqa: F401
from utils.conversations.summary_delivery import PROCESS_CONTEXT
from utils.enrichment import callback, recording_source

RECORDING = {'id': 'c', 'recording': True, 'status': 'completed', 'transcript_segments': []}


@pytest.fixture
def spies(monkeypatch):
    spies = type('Spies', (), {'complete': Mock(return_value=True), 'changed': Mock()})()
    monkeypatch.setattr(recording_source.lifecycle_service, 'complete', spies.complete)
    monkeypatch.setattr(recording_source.v3_triggers, 'changed', spies.changed)
    monkeypatch.delenv('ENRICHMENT_RECORDING_SOURCE_SETTLE_ENABLED', raising=False)
    return spies


def test_a_settled_recording_makes_one_attempt_and_no_strike(spies):
    context = {'owner': 'o'}
    assert recording_source.settle_if_recording('u', 'c', RECORDING, context) is True
    assert context['hold_skipped'] is True, 'the consumer treats hold_skipped as settled: no empty-output strike'
    spies.changed.assert_called_once_with('u', 'c', source='finalize', manual_end=False)
    spies.complete.assert_not_called()  # already completed: the status edge is closed


def test_a_recording_still_closing_its_status_edge_completes_then_wakes_once(spies):
    recording_source.settle_if_recording('u', 'c', {**RECORDING, 'status': 'processing'}, {})
    spies.complete.assert_called_once_with('u', 'c')
    spies.changed.assert_called_once_with('u', 'c', source='finalize', manual_end=False)


def test_a_recording_whose_status_edge_is_not_won_wakes_nobody(spies):
    spies.complete.return_value = False
    recording_source.settle_if_recording('u', 'c', {**RECORDING, 'status': 'processing'}, {})
    spies.changed.assert_not_called()


@pytest.mark.parametrize(
    'row',
    [
        {**RECORDING, 'v3_derived': True},  # a derived conversation owes its summary
        {'id': 'c', 'status': 'completed'},  # an ordinary conversation
        {**RECORDING, 'status': 'in_progress'},  # an open recording keeps its current handling
    ],
)
def test_derived_ordinary_and_open_rows_never_take_the_branch(spies, row):
    context = {}
    assert recording_source.settle_if_recording('u', 'c', row, context) is False
    assert context == {}
    spies.complete.assert_not_called()
    spies.changed.assert_not_called()


@pytest.mark.parametrize('off', ['false', 'off', '0'])
def test_the_kill_switch_restores_the_full_run(spies, monkeypatch, off):
    monkeypatch.setenv('ENRICHMENT_RECORDING_SOURCE_SETTLE_ENABLED', off)
    assert recording_source.settle_if_recording('u', 'c', RECORDING, {}) is False


def test_a_recording_with_a_bound_live_finalizer_still_defers_and_is_not_completed(
    monkeypatch, pending, spies
):  # noqa: F811
    # A recording row owned by a processing finalization job: the live-finalizer gate answers first.
    store, _, _, _ = pending
    store.rows[('users', 'u', 'conversations', 'live')].update(
        live_row('processing'), recording=True, sync_live_target=True, finalization_job_id='job'
    )
    process = MagicMock()
    monkeypatch.setattr(callback, 'process_conversation', process)
    context = {}
    token = PROCESS_CONTEXT.set(context)
    try:
        callback.enrich_conversation('u', 'live', 'en')
    finally:
        PROCESS_CONTEXT.reset(token)
    assert context['defer_reason'] == 'open_live_target'
    assert 'hold_skipped' not in context
    process.assert_not_called()
    spies.complete.assert_not_called()
    spies.changed.assert_not_called()
