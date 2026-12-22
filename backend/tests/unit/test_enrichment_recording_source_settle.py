"""SCA-10339: an enrichment delivery for a v3 recording source settles up front, with no empty-output strike.

Before, ``process_conversation``'s recording short path returned an empty structure with no model call, and the
consumer counted it as three empty first summaries per recording (about 108k blocks a day on backend-integration).
"""

from unittest.mock import Mock

import pytest

from utils.enrichment import callback, recording_source
from utils.sync import go_finalization
from utils.conversations.summary_delivery import PROCESS_CONTEXT

RECORDING = {'id': 'c', 'recording': True, 'status': 'completed', 'transcript_segments': []}


@pytest.fixture
def run(monkeypatch):
    """Drive enrich_conversation on a stored row; return (call, spies)."""
    spies = type(
        'Spies',
        (),
        {
            'process': Mock(side_effect=AssertionError('process_conversation must not run')),
            'complete': Mock(return_value=True),
            'changed': Mock(),
        },
    )()
    monkeypatch.setattr(callback, 'process_conversation', spies.process)
    monkeypatch.setattr(recording_source.lifecycle_service, 'complete', spies.complete)
    monkeypatch.setattr(recording_source.v3_triggers, 'changed', spies.changed)
    monkeypatch.delenv('ENRICHMENT_RECORDING_SOURCE_SETTLE_ENABLED', raising=False)

    def call(row, context=None):
        monkeypatch.setattr(go_finalization, 'hold_source', lambda uid, cid, force: (dict(row), False, lambda r: r))
        token = PROCESS_CONTEXT.set(context)
        try:
            return callback.enrich_conversation('u', 'c', 'en')
        finally:
            PROCESS_CONTEXT.reset(token)

    return call, spies


def test_a_settled_recording_makes_one_attempt_and_no_strike(run):
    call, spies = run
    context = {'owner': 'o'}
    assert call(RECORDING, context) is None
    assert context['hold_skipped'] is True, 'the consumer treats hold_skipped as settled: no empty-output strike'
    spies.process.assert_not_called()
    spies.changed.assert_called_once_with('u', 'c', source='finalize', manual_end=False)
    spies.complete.assert_not_called()  # already completed: the status edge is closed


def test_a_recording_still_closing_its_status_edge_completes_then_wakes_once(run):
    call, spies = run
    call({**RECORDING, 'status': 'processing'}, {})
    spies.complete.assert_called_once_with('u', 'c')
    spies.changed.assert_called_once_with('u', 'c', source='finalize', manual_end=False)


def test_a_recording_whose_status_edge_is_not_won_wakes_nobody(run):
    call, spies = run
    spies.complete.return_value = False
    call({**RECORDING, 'status': 'processing'}, {})
    spies.changed.assert_not_called()


def test_a_derived_conversation_never_takes_the_branch(run):
    call, spies = run
    spies.process.side_effect = None
    spies.process.return_value = Mock(discarded=False, structured=None)
    assert recording_source.owes_no_summary({**RECORDING, 'v3_derived': True}) is False
    assert recording_source.owes_no_summary({'id': 'c', 'status': 'completed'}) is False  # ordinary conversation


def test_an_open_recording_keeps_its_current_handling(run):
    assert recording_source.owes_no_summary({**RECORDING, 'status': 'in_progress'}) is False


@pytest.mark.parametrize('off', ['false', 'off', '0'])
def test_the_kill_switch_restores_the_full_run(run, monkeypatch, off):
    monkeypatch.setenv('ENRICHMENT_RECORDING_SOURCE_SETTLE_ENABLED', off)
    assert recording_source.owes_no_summary(RECORDING) is False
