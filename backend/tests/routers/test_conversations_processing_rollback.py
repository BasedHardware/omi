"""A legacy synchronous finalize failure must not strand a conversation.

POST /v1/conversations still runs its processor in the request and must roll
back its admission if that processor raises. The exact-ID finalize route uses
the durable finalization job worker instead; its terminal failure is covered
by the worker and lifecycle contracts.
"""

from concurrent.futures import Future
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from models.conversation_enums import ConversationStatus
from models.geolocation import Geolocation
from routers import conversations as conversations_router
from utils.conversations import lifecycle as lifecycle_service


@pytest.fixture
def conversation_state(monkeypatch):
    """Route the real lifecycle service at a dict-backed status store."""
    state = {'status': ConversationStatus.in_progress.value, 'discarded': False}

    def fake_get(uid, conversation_id):
        return dict(state) | {'id': conversation_id}

    def fake_claim(uid, conversation_id, expected, claimed, extra_updates=None):
        if state['discarded'] or state['status'] != expected.value:
            return False
        state['status'] = claimed.value
        if extra_updates:
            state.update(extra_updates)
        return True

    monkeypatch.setattr(lifecycle_service.conversations_db, 'get_conversation', fake_get)
    monkeypatch.setattr(lifecycle_service.conversations_db, 'claim_conversation_status', fake_claim)
    return state


def _in_progress_conversation(conversation_id='conv1'):
    return SimpleNamespace(
        id=conversation_id,
        status=ConversationStatus.in_progress,
        external_data=None,
        language='en',
        geolocation=None,
    )


def _patch_request_seams(monkeypatch, conversation):
    monkeypatch.setattr(conversations_router, 'deserialize_conversation', lambda data: conversation)
    monkeypatch.setattr(conversations_router.redis_db, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(conversations_router.redis_db, 'get_in_progress_conversation_id', lambda uid: None)
    monkeypatch.setattr(conversations_router.redis_db, 'remove_in_progress_conversation_id', lambda uid: None)

    def raise_processing(*args, **kwargs):
        raise RuntimeError('processor crashed')

    monkeypatch.setattr(conversations_router, 'process_conversation', raise_processing)


def test_create_conversation_rolls_back_admission_when_processing_raises(monkeypatch, conversation_state):
    conversation = _in_progress_conversation()
    monkeypatch.setattr(conversations_router, 'retrieve_in_progress_conversation', lambda uid: {'id': conversation.id})
    _patch_request_seams(monkeypatch, conversation)

    with pytest.raises(RuntimeError, match='processor crashed'):
        conversations_router.process_in_progress_conversation(request=None, uid='uid1')

    assert conversation_state['status'] == ConversationStatus.in_progress.value


def test_rollback_error_does_not_mask_the_original_processing_exception(monkeypatch, conversation_state):
    # A conversation deleted mid-processing makes the rollback CAS raise
    # NotFound; the caller must still see the original processor error.
    conversation = _in_progress_conversation()
    monkeypatch.setattr(conversations_router, 'retrieve_in_progress_conversation', lambda uid: {'id': conversation.id})
    _patch_request_seams(monkeypatch, conversation)

    admission_claim = lifecycle_service.conversations_db.claim_conversation_status

    def raise_on_rollback(uid, conversation_id, expected, claimed, extra_updates=None):
        if claimed == ConversationStatus.in_progress:
            raise LookupError('conversation deleted mid-processing')
        return admission_claim(uid, conversation_id, expected, claimed, extra_updates)

    monkeypatch.setattr(lifecycle_service.conversations_db, 'claim_conversation_status', raise_on_rollback)

    with pytest.raises(RuntimeError, match='processor crashed'):
        conversations_router.process_in_progress_conversation(request=None, uid='uid1')


def test_recording_snapshot_wins_over_redis_location_fallback(monkeypatch, conversation_state):
    snapshot = Geolocation(latitude=40.7128, longitude=-74.006, capture_source='current_position')
    conversation = _in_progress_conversation()
    conversation.geolocation = snapshot

    monkeypatch.setattr(conversations_router, 'retrieve_in_progress_conversation', lambda uid: {'id': conversation.id})
    monkeypatch.setattr(conversations_router, 'deserialize_conversation', lambda data: conversation)
    redis_read = MagicMock(side_effect=AssertionError('Redis fallback must not be read for a recording snapshot'))
    monkeypatch.setattr(conversations_router.redis_db, 'get_cached_user_geolocation', redis_read)
    monkeypatch.setattr(conversations_router.redis_db, 'get_in_progress_conversation_id', lambda uid: None)
    monkeypatch.setattr(conversations_router.redis_db, 'remove_in_progress_conversation_id', lambda uid: None)
    resolve = MagicMock(return_value=snapshot)
    monkeypatch.setattr(conversations_router, 'resolve_geolocation', resolve)

    def raise_processing(*args, **kwargs):
        raise RuntimeError('processor crashed')

    monkeypatch.setattr(conversations_router, 'process_conversation', raise_processing)

    with pytest.raises(RuntimeError, match='processor crashed'):
        conversations_router.process_in_progress_conversation(request=None, uid='uid1')

    resolve.assert_called_once_with(snapshot)
    redis_read.assert_not_called()


def _isolate_deferral_counter(monkeypatch):
    """Detach a test that does not assert on `lazy_desktop_deferral_total` from it.

    These tests return as soon as `process_conversation` runs, but the enrichment
    thread keeps going and records its terminal event afterwards -- which used to
    land inside a LATER test's before/after window and make the strict counter
    assertions flaky. Replacing the recorder makes the leak impossible instead of
    unlikely, and the returned event lets the test join the thread's terminal step.
    """
    import threading

    terminal = threading.Event()

    def _record(*, event: str) -> None:
        if event in ('enrich_complete', 'enrich_failed'):
            terminal.set()

    monkeypatch.setattr(conversations_router, 'record_lazy_desktop_deferral', _record)
    monkeypatch.setattr(conversations_router, 'record_finalized_meeting_receipt', MagicMock(), raising=False)
    return terminal


def test_deferred_enrichment_renews_processing_lease_during_live_processing(monkeypatch):
    """Lazy enrichment of a deferred conversation must keep its admission lease
    fresh while process_conversation runs in the background thread (#10461
    ownership fence for every live producer). Behavioral test through the actual
    _enrich_deferred_conversation path, not the context manager."""
    import threading

    from database import conversation_finalization_jobs as jobs_db

    lease_renewed = threading.Event()

    def fake_renew(_uid, _conversation_id):
        lease_renewed.set()
        return True

    monkeypatch.setattr(jobs_db, 'renew_processing_lease', fake_renew)
    monkeypatch.setattr(lifecycle_service, '_processing_lease_renewal_interval', lambda: 0.001)
    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', lambda *_args: True)

    enrichment_done = threading.Event()

    def blocking_process(_uid, _language, conversation, **kwargs):
        assert lease_renewed.wait(timeout=5.0), 'lease not renewed during deferred enrichment'
        enrichment_done.set()
        return conversation

    monkeypatch.setattr(conversations_router, 'process_conversation', blocking_process)
    monkeypatch.setattr(conversations_router.conversations_db, 'update_conversation', MagicMock())
    terminal = _isolate_deferral_counter(monkeypatch)

    conv_obj = SimpleNamespace(id='deferred-conv-1', language='en', deferred=False)
    monkeypatch.setattr(conversations_router, 'deserialize_conversation', lambda data: conv_obj)

    conversations_router._enrich_deferred_conversation(
        'uid1', {'id': 'deferred-conv-1', 'status': 'processing', 'deferred': True, 'language': 'en'}
    )

    # The enrichment runs in a background thread; wait for it to prove the lease was renewed.
    assert enrichment_done.wait(timeout=10.0), 'deferred enrichment did not complete'
    assert lease_renewed.is_set()
    assert terminal.wait(timeout=10.0), 'background enrichment did not reach a terminal event'


def test_deferred_enrichment_atomically_reacquires_ownership_before_processing(monkeypatch):
    """#10468 r4: clearing deferred must be an atomic guarded transition that
    renews the admission lease immediately — not a clear-then-first-heartbeat
    gap where the orphan sweep can terminalize the row."""
    import threading

    reacquired = threading.Event()

    def fake_reacquire(_uid, _conversation_id, _admitted_at):
        reacquired.set()
        return True

    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', fake_reacquire)

    enrichment_done = threading.Event()

    def blocking_process(_uid, _language, conversation, **kwargs):
        assert reacquired.is_set(), 'ownership not reacquired before processing'
        enrichment_done.set()
        return conversation

    monkeypatch.setattr(conversations_router, 'process_conversation', blocking_process)
    monkeypatch.setattr(lifecycle_service, '_processing_lease_renewal_interval', lambda: 0.001)
    monkeypatch.setattr(conversations_router.conversations_db, 'update_conversation', MagicMock())
    terminal = _isolate_deferral_counter(monkeypatch)

    conv_obj = SimpleNamespace(id='deferred-conv-1', language='en', deferred=False)
    monkeypatch.setattr(conversations_router, 'deserialize_conversation', lambda data: conv_obj)

    conversations_router._enrich_deferred_conversation(
        'uid1', {'id': 'deferred-conv-1', 'status': 'processing', 'deferred': True, 'language': 'en'}
    )

    assert enrichment_done.wait(timeout=10.0), 'deferred enrichment did not complete'
    assert reacquired.is_set(), 'reacquire_deferred_processing was not called'
    assert terminal.wait(timeout=10.0), 'background enrichment did not reach a terminal event'


def test_deferred_enrichment_skips_when_reacquisition_fails(monkeypatch):
    """#10468 r4: if reacquisition fails (row terminalized/discarded), no
    enrichment or derived side effect happens — the stale processor fails closed."""
    import time

    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', lambda *_args: False)
    monkeypatch.setattr(
        conversations_router,
        '_get_valid_conversation_by_id',
        lambda *_args, **_kwargs: {'id': 'deferred-conv-1', 'status': 'processing'},
    )
    process_called = MagicMock()
    monkeypatch.setattr(conversations_router, 'process_conversation', process_called)

    conversations_router._enrich_deferred_conversation(
        'uid1', {'id': 'deferred-conv-1', 'status': 'processing', 'deferred': True, 'language': 'en'}
    )

    time.sleep(0.2)  # Give any background task time to (not) run
    process_called.assert_not_called()


def test_deferred_enrichment_failure_rearms_retry_through_lifecycle_owner(monkeypatch):
    """A failed lazy enrichment must atomically become a retryable terminal.

    The router must not split this lifecycle mutation across a raw database
    write and a second status transition: that can strand a deferred row in
    processing forever when either write fails.
    """
    import threading

    recovered = threading.Event()
    recovery = MagicMock(side_effect=lambda *_args, **_kwargs: recovered.set() or True)
    raw_update = MagicMock()

    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', lambda *_args: True)
    monkeypatch.setattr(lifecycle_service, 'recover_deferred_processing_failure', recovery, raising=False)
    monkeypatch.setattr(lifecycle_service.jobs_db, 'renew_processing_lease', lambda *_args: True)
    monkeypatch.setattr(conversations_router.conversations_db, 'update_conversation', raw_update)
    monkeypatch.setattr(lifecycle_service, '_processing_lease_renewal_interval', lambda: 0.001)
    monkeypatch.setattr(
        conversations_router,
        'deserialize_conversation',
        lambda _data: SimpleNamespace(id='deferred-conv-1', language='en', deferred=False),
    )
    monkeypatch.setattr(
        conversations_router,
        'process_conversation',
        MagicMock(side_effect=RuntimeError('enrichment unavailable')),
    )

    conversations_router._enrich_deferred_conversation(
        'uid1', {'id': 'deferred-conv-1', 'status': 'processing', 'deferred': True, 'language': 'en'}
    )

    assert recovered.wait(timeout=10.0), 'deferred failure recovery did not run'
    recovery.assert_called_once()
    assert recovery.call_args.args == ('uid1', 'deferred-conv-1')
    assert str(recovery.call_args.kwargs['error']) == 'enrichment unavailable'
    raw_update.assert_not_called()


def _lazy_metric(event: str) -> float:
    from utils.metrics import LAZY_DESKTOP_DEFERRAL_TOTAL

    return LAZY_DESKTOP_DEFERRAL_TOTAL.labels(event=event)._value.get()


def test_deferred_enrichment_counts_started_and_complete_on_the_real_counter(monkeypatch):
    """First-open enrichment is the observed "ever opened" event for the lazy
    desktop path. It must land on the bounded Prometheus counter, through the
    actual _enrich_deferred_conversation entry point, not a log line."""
    import threading

    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', lambda *_args: True)
    monkeypatch.setattr(lifecycle_service.jobs_db, 'renew_processing_lease', lambda *_args: True)
    monkeypatch.setattr(lifecycle_service, '_processing_lease_renewal_interval', lambda: 0.001)
    monkeypatch.setattr(conversations_router.conversations_db, 'update_conversation', MagicMock())
    monkeypatch.setattr(conversations_router, 'record_finalized_meeting_receipt', MagicMock(), raising=False)
    conv_obj = SimpleNamespace(id='deferred-conv-metric', language='en', deferred=False)
    monkeypatch.setattr(conversations_router, 'deserialize_conversation', lambda _data: conv_obj)
    done = threading.Event()

    def fake_process(_uid, _language, conversation, **_kwargs):
        done.set()
        return conversation

    monkeypatch.setattr(conversations_router, 'process_conversation', fake_process)
    started_before = _lazy_metric('enrich_started')
    complete_before = _lazy_metric('enrich_complete')
    failed_before = _lazy_metric('enrich_failed')

    conversations_router._enrich_deferred_conversation(
        'uid1', {'id': 'deferred-conv-metric', 'status': 'processing', 'deferred': True, 'language': 'en'}
    )

    assert done.wait(timeout=10.0)
    deadline = threading.Event()
    for _ in range(200):
        if _lazy_metric('enrich_complete') == complete_before + 1:
            break
        deadline.wait(0.01)
    assert _lazy_metric('enrich_started') == started_before + 1
    assert _lazy_metric('enrich_complete') == complete_before + 1
    assert _lazy_metric('enrich_failed') == failed_before


def test_deferred_enrichment_receipt_failure_does_not_count_as_enrich_failed(monkeypatch):
    """The counter tracks enrichment outcomes: a Chat receipt publish failure
    after `process_conversation` already succeeded must not be recorded as
    `enrich_failed`, or the stored-vs-enrich_complete reconciliation drifts."""
    import time

    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', lambda *_args: True)
    monkeypatch.setattr(lifecycle_service.jobs_db, 'renew_processing_lease', lambda *_args: True)
    monkeypatch.setattr(lifecycle_service, '_processing_lease_renewal_interval', lambda: 0.001)
    monkeypatch.setattr(conversations_router.conversations_db, 'update_conversation', MagicMock())
    conv_obj = SimpleNamespace(id='deferred-conv-receipt-fail', language='en', deferred=False)
    monkeypatch.setattr(conversations_router, 'deserialize_conversation', lambda _data: conv_obj)
    monkeypatch.setattr(
        conversations_router,
        'process_conversation',
        MagicMock(return_value=conv_obj),
    )
    monkeypatch.setattr(
        conversations_router,
        'record_finalized_meeting_receipt',
        MagicMock(side_effect=RuntimeError('receipt backend down')),
        raising=False,
    )
    recover = MagicMock(return_value=True)
    monkeypatch.setattr(
        lifecycle_service,
        'recover_deferred_processing_failure',
        recover,
        raising=False,
    )

    complete_before = _lazy_metric('enrich_complete')
    failed_before = _lazy_metric('enrich_failed')

    conversations_router._enrich_deferred_conversation(
        'uid1', {'id': 'deferred-conv-receipt-fail', 'status': 'processing', 'deferred': True, 'language': 'en'}
    )

    # The receipt failure is swallowed, so there is no recovery call to wait
    # on; poll for the counter to settle.
    import time

    for _ in range(200):
        if _lazy_metric('enrich_complete') == complete_before + 1:
            break
        time.sleep(0.01)
    assert _lazy_metric('enrich_complete') == complete_before + 1
    assert _lazy_metric('enrich_failed') == failed_before
    lifecycle_service.recover_deferred_processing_failure.assert_not_called()


def test_deferred_enrichment_counts_failed_and_lost_ownership(monkeypatch):
    import threading
    import time

    recovered = threading.Event()
    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', lambda *_args: True)
    monkeypatch.setattr(
        lifecycle_service,
        'recover_deferred_processing_failure',
        MagicMock(side_effect=lambda *_args, **_kwargs: recovered.set() or True),
        raising=False,
    )
    monkeypatch.setattr(lifecycle_service.jobs_db, 'renew_processing_lease', lambda *_args: True)
    monkeypatch.setattr(lifecycle_service, '_processing_lease_renewal_interval', lambda: 0.001)
    monkeypatch.setattr(conversations_router.conversations_db, 'update_conversation', MagicMock())
    monkeypatch.setattr(
        conversations_router,
        'deserialize_conversation',
        lambda _data: SimpleNamespace(id='deferred-conv-fail', language='en', deferred=False),
    )
    monkeypatch.setattr(
        conversations_router, 'process_conversation', MagicMock(side_effect=RuntimeError('enrichment unavailable'))
    )
    failed_before = _lazy_metric('enrich_failed')
    complete_before = _lazy_metric('enrich_complete')
    lost_before = _lazy_metric('enrich_lost_ownership')

    conversations_router._enrich_deferred_conversation(
        'uid1', {'id': 'deferred-conv-fail', 'status': 'processing', 'deferred': True, 'language': 'en'}
    )
    assert recovered.wait(timeout=10.0)
    for _ in range(200):
        if _lazy_metric('enrich_failed') == failed_before + 1:
            break
        time.sleep(0.01)
    assert _lazy_metric('enrich_failed') == failed_before + 1
    assert _lazy_metric('enrich_complete') == complete_before

    # Reacquisition loss is counted separately and never as a start.
    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', lambda *_args: False)
    monkeypatch.setattr(
        conversations_router,
        '_get_valid_conversation_by_id',
        lambda *_args, **_kwargs: {'id': 'deferred-conv-lost', 'status': 'processing'},
    )
    started_before = _lazy_metric('enrich_started')
    conversations_router._enrich_deferred_conversation(
        'uid1', {'id': 'deferred-conv-lost', 'status': 'processing', 'deferred': True, 'language': 'en'}
    )
    assert _lazy_metric('enrich_lost_ownership') == lost_before + 1
    assert _lazy_metric('enrich_started') == started_before


def test_deferred_enrichment_reacquire_exception_is_counted_apart_from_lost_ownership(monkeypatch):
    """A reacquire that RAISED is a broken dependency; a reacquire that returned
    False is a benign fence loss, and `deferred=True` doubles as that fence while
    clients poll. One shared label would bury the dependency failure in the polls."""
    monkeypatch.setattr(
        lifecycle_service,
        'reacquire_deferred_processing',
        MagicMock(side_effect=RuntimeError('lifecycle store unavailable')),
    )
    process_called = MagicMock()
    monkeypatch.setattr(conversations_router, 'process_conversation', process_called)

    error_before = _lazy_metric('enrich_reacquire_error')
    lost_before = _lazy_metric('enrich_lost_ownership')
    started_before = _lazy_metric('enrich_started')

    conversations_router._enrich_deferred_conversation(
        'uid1',
        {'id': 'deferred-conv-reacquire-error', 'status': 'processing', 'deferred': True, 'language': 'en'},
    )

    assert _lazy_metric('enrich_reacquire_error') == error_before + 1
    assert _lazy_metric('enrich_lost_ownership') == lost_before
    assert _lazy_metric('enrich_started') == started_before
    process_called.assert_not_called()


@pytest.mark.parametrize('enqueued_before_rejection', [False, True])
def test_deferred_submission_rejection_rearms_without_starting_work(monkeypatch, enqueued_before_rejection):
    cid = 'deferred-conv-submit-fail'
    stored = {'id': cid, 'status': 'completed', 'deferred': True, 'language': 'en'}
    queued = []

    def acquire(uid, conversation_id, admitted_at):
        assert (uid, conversation_id) == ('uid1', cid)
        assert stored['deferred'] is True
        stored.update(status='processing', deferred=False, processing_admitted_at=admitted_at)
        return True

    def recover(uid, conversation_id, *, expected_admitted_at):
        assert (uid, conversation_id) == ('uid1', cid)
        assert stored['processing_admitted_at'] == expected_admitted_at
        stored.update(status='completed', deferred=True)
        return True

    def reject(_executor, callback):
        if enqueued_before_rejection:
            queued.append(callback)
        raise RuntimeError('executor rejected submission')

    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', acquire)
    monkeypatch.setattr(lifecycle_service, 'recover_deferred_processing_failure', recover)
    monkeypatch.setattr(conversations_router, '_get_valid_conversation_by_id', lambda *_args, **_kwargs: dict(stored))
    monkeypatch.setattr(conversations_router, 'submit_with_context', reject)
    process = MagicMock()
    monkeypatch.setattr(conversations_router, 'process_conversation', process)
    started_before = _lazy_metric('enrich_started')

    result = conversations_router._enrich_deferred_conversation('uid1', dict(stored))
    assert result['status'] == 'completed'
    assert result['deferred'] is True
    for callback in queued:
        callback()

    assert _lazy_metric('enrich_started') == started_before
    process.assert_not_called()

    accept = MagicMock(return_value=Future())
    monkeypatch.setattr(conversations_router, 'submit_with_context', accept)
    reopened = conversations_router._enrich_deferred_conversation('uid1', dict(stored))
    accept.assert_called_once()
    assert reopened['status'] == 'processing'
    assert reopened['deferred'] is False


@pytest.mark.parametrize('cancel_before_response', [False, True])
def test_cancelled_queued_enrichment_rearms_only_its_admission(monkeypatch, cancel_before_response):
    parked = {'id': 'deferred-cancelled', 'status': 'completed', 'deferred': True}
    acquire = MagicMock(return_value=True)
    recover = MagicMock(return_value=True)
    read = MagicMock(return_value=dict(parked))
    process = MagicMock()
    work = Future()
    if cancel_before_response:
        work.cancel()
    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', acquire)
    monkeypatch.setattr(lifecycle_service, 'recover_deferred_processing_failure', recover)
    monkeypatch.setattr(conversations_router, '_get_valid_conversation_by_id', read)
    monkeypatch.setattr(conversations_router, 'process_conversation', process)
    monkeypatch.setattr(conversations_router, 'submit_with_context', lambda *_: work)
    started_before = _lazy_metric('enrich_started')

    result = conversations_router._enrich_deferred_conversation('uid1', dict(parked))
    if cancel_before_response:
        assert result == parked
        read.assert_called_once_with('uid1', parked['id'], follow_sync_bridge=True)
    else:
        assert result['status'] == 'processing'
        recover.assert_not_called()
        assert work.cancel()

    recover.assert_called_once_with('uid1', parked['id'], expected_admitted_at=acquire.call_args.args[2])
    assert _lazy_metric('enrich_started') == started_before
    process.assert_not_called()


def test_cancellation_visible_before_its_callback_rearms_before_readback(monkeypatch):
    parked = {'id': 'deferred-cancel-race', 'status': 'completed', 'deferred': True}
    stored = dict(parked, status='processing', deferred=False)
    cancel_visible = Event()
    release_callback = Event()

    class RacingCancellation(Future):
        def add_done_callback(self, callback):
            super().add_done_callback(lambda _: cancel_visible.set())

            def callback_after_response(work):
                if release_callback.wait(timeout=5):
                    callback(work)

            super().add_done_callback(callback_after_response)
            canceller.start()
            assert cancel_visible.wait(timeout=5)

    work = RacingCancellation()
    canceller = Thread(target=work.cancel)

    def recover_admission(*args, **kwargs):
        stored.update(parked)
        return True

    acquire = MagicMock(return_value=True)
    recover = MagicMock(side_effect=recover_admission)
    read = MagicMock(side_effect=lambda *args, **kwargs: dict(stored))
    process = MagicMock()
    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', acquire)
    monkeypatch.setattr(lifecycle_service, 'recover_deferred_processing_failure', recover)
    monkeypatch.setattr(conversations_router, '_get_valid_conversation_by_id', read)
    monkeypatch.setattr(conversations_router, 'process_conversation', process)
    monkeypatch.setattr(conversations_router, 'submit_with_context', lambda *_: work)
    started_before = _lazy_metric('enrich_started')

    try:
        assert conversations_router._enrich_deferred_conversation('uid1', dict(parked)) == parked
    finally:
        release_callback.set()
        canceller.join(timeout=5)

    assert not canceller.is_alive()
    recover.assert_called_once_with('uid1', parked['id'], expected_admitted_at=acquire.call_args.args[2])
    read.assert_called_once_with('uid1', parked['id'], follow_sync_bridge=True)
    assert _lazy_metric('enrich_started') == started_before
    process.assert_not_called()


def test_deferred_rejected_submission_reads_current_detail_when_recovery_raises(monkeypatch):
    parked = {'id': 'deferred-rejected', 'status': 'completed', 'deferred': True}
    current = dict(parked, status='processing', deferred=False)
    acquire = MagicMock(return_value=True)
    recover = MagicMock(side_effect=RuntimeError('store unavailable'))
    read = MagicMock(return_value=current)
    process = MagicMock()
    monkeypatch.setattr(lifecycle_service, 'reacquire_deferred_processing', acquire)
    monkeypatch.setattr(lifecycle_service, 'recover_deferred_processing_failure', recover)
    monkeypatch.setattr(conversations_router, '_get_valid_conversation_by_id', read)
    monkeypatch.setattr(conversations_router, 'process_conversation', process)
    monkeypatch.setattr(
        conversations_router, 'submit_with_context', MagicMock(side_effect=RuntimeError('pool shut down'))
    )
    started_before = _lazy_metric('enrich_started')

    assert conversations_router._enrich_deferred_conversation('uid1', parked) == current

    recover.assert_called_once_with('uid1', parked['id'], expected_admitted_at=acquire.call_args.args[2])
    read.assert_called_once_with('uid1', parked['id'], follow_sync_bridge=True)
    assert _lazy_metric('enrich_started') == started_before
    process.assert_not_called()
