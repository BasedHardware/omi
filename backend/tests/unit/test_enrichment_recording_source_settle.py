"""SCA-10339: an enrichment delivery for a v3 recording source settles with no empty-output strike.

Before, ``process_conversation``'s recording short path returned an empty structure with no model call, and the
consumer counted it as three empty first summaries per recording (about 108k blocks a day on backend-integration).
The short path still runs with all its outcomes; only a normal return from it settles the row.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from models.finalization_owner import FinalizationOwnedElsewhere
from tests.unit.test_sync_pending_live_bridge import live_row, pending  # noqa: F401
from utils.conversations import lifecycle
from utils.conversations.summary_delivery import PROCESS_CONTEXT
from utils.conversations.v3 import service as v3_service
from utils.enrichment import callback, recording_source
from utils.enrichment.admission import SyncConversationPersistenceFenced

RECORDING = {'id': 'c', 'recording': True, 'status': 'completed', 'transcript_segments': []}


@pytest.fixture(autouse=True)
def switch_on(monkeypatch):
    monkeypatch.delenv('ENRICHMENT_RECORDING_SOURCE_SETTLE_ENABLED', raising=False)


# --- The settle predicate -------------------------------------------------------------------------------------


def test_a_settled_recording_sets_hold_skipped_so_no_strike_is_taken():
    context = {'owner': 'o'}
    assert recording_source.settled_by_short_path(RECORDING, context) is True
    assert context['hold_skipped'] is True


@pytest.mark.parametrize(
    'row',
    [
        {**RECORDING, 'v3_derived': True},  # a derived conversation owes its summary
        {'id': 'c', 'status': 'completed'},  # an ordinary conversation
        {**RECORDING, 'status': 'in_progress'},  # an open recording keeps its current handling
    ],
)
def test_derived_ordinary_and_open_rows_never_take_the_branch(row):
    context = {}
    assert recording_source.settled_by_short_path(row, context) is False
    assert context == {}


@pytest.mark.parametrize('off', ['false', 'off', '0'])
def test_the_kill_switch_restores_the_full_run(monkeypatch, off):
    monkeypatch.setenv('ENRICHMENT_RECORDING_SOURCE_SETTLE_ENABLED', off)
    assert recording_source.settled_by_short_path(RECORDING, {}) is False


# --- The real short path: a row settles only when the short path itself succeeded -----------------------------


@pytest.fixture
def short_path(monkeypatch):
    """The real ``recording_short_path`` around a stub body, with its collaborators observable."""
    spies = SimpleNamespace(
        complete=Mock(return_value=True),
        changed=Mock(),
        current={'id': 'c', 'status': 'completed'},
        owned=True,
    )
    monkeypatch.setattr(lifecycle, 'complete', spies.complete)
    monkeypatch.setattr(v3_service, 'changed', spies.changed)
    monkeypatch.setattr(v3_service.conversations_db, 'get_conversation', lambda uid, cid: spies.current)
    monkeypatch.setattr(v3_service, 'python_owns_finalization', lambda row: spies.owned)
    body = Mock(side_effect=AssertionError('the full run must not execute for a recording'))
    guarded = v3_service.recording_short_path(body)

    def run(status='processing'):
        conversation = SimpleNamespace(id='c', recording=True, status=status)
        # The same observer process_conversation receives from enrich_conversation.
        return guarded('u', 'en', conversation, persistence_observer=callback._require_current_conversation_persistence)

    spies.run = run
    return spies


def test_a_won_status_edge_wakes_the_builder_once_and_settles(short_path):
    short_path.run()
    short_path.complete.assert_called_once_with('u', 'c')
    short_path.changed.assert_called_once()
    assert recording_source.settled_by_short_path(RECORDING, {}) is True


def test_a_concurrent_completion_still_owes_its_wake_and_settles(short_path):
    short_path.complete.return_value = False  # another writer completed it; current shows completed
    short_path.run()
    short_path.changed.assert_called_once()


def test_a_lost_status_edge_goes_through_the_persistence_fence_not_a_settle(short_path):
    short_path.complete.return_value = False
    short_path.current = {'id': 'c', 'status': 'merging'}  # a merge redirect still owns the row
    with pytest.raises(SyncConversationPersistenceFenced):
        short_path.run()
    short_path.changed.assert_not_called()  # no wake, and the raise means the caller never settles the row


def test_an_owner_handoff_is_refused_not_settled(short_path):
    short_path.owned = False  # a new finalizer owns the row after the snapshot
    with pytest.raises(FinalizationOwnedElsewhere):
        short_path.run()
    short_path.changed.assert_not_called()


# --- The callback maps each short-path outcome without settling on a refusal -----------------------------------


@pytest.fixture
def delivery(monkeypatch, pending):  # noqa: F811
    """enrich_conversation on a stored recording row whose process_conversation is the stub under test."""
    store, _, _, _ = pending
    store.rows[('users', 'u', 'conversations', 'live')].update(live_row('completed'), recording=True)
    process = MagicMock()
    monkeypatch.setattr(callback, 'process_conversation', process)
    # The gates before process_conversation need Firestore and the privacy certificate; they pass here.
    from contextlib import nullcontext

    from database import batch_privacy_cert
    from utils.sync import go_finalization

    monkeypatch.setattr(callback, 'claim_from_snapshot', lambda *args, **kwargs: True)
    monkeypatch.setattr(
        callback,
        'deserialize_conversation',
        lambda row: SimpleNamespace(discarded=False, language='en', client_platform=None),
    )
    monkeypatch.setattr(callback, 'get_firestore_client', lambda: MagicMock())
    permit = MagicMock()
    permit.denied = None
    monkeypatch.setattr(batch_privacy_cert, 'authorize_precall', lambda *args, **kwargs: permit)
    monkeypatch.setattr(go_finalization, 'notes_for_processing', lambda *args, **kwargs: nullcontext())

    def call():
        context = {}
        token = PROCESS_CONTEXT.set(context)
        try:
            result = callback.enrich_conversation('u', 'live', 'en')
        finally:
            PROCESS_CONTEXT.reset(token)
        return result, context

    return process, call


def test_a_normal_short_path_return_settles_the_row(delivery):
    process, call = delivery
    result, context = call()
    process.assert_called_once()
    assert result is None and context['hold_skipped'] is True


def test_a_lost_edge_leaves_the_row_unsettled_for_the_consumers_redirect_handling(delivery):
    process, call = delivery
    process.side_effect = SyncConversationPersistenceFenced('lost status transition')
    with pytest.raises(SyncConversationPersistenceFenced):
        call()


def test_an_owner_handoff_defers_and_is_not_settled(delivery):
    from utils.sync import processing_hold

    process, call = delivery
    process.side_effect = FinalizationOwnedElsewhere()
    with pytest.raises(processing_hold.ProcessingDeferred):
        call()


def test_a_recording_with_a_bound_live_finalizer_still_defers_and_is_not_completed(monkeypatch, pending):  # noqa: F811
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
