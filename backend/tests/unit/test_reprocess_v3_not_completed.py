"""A v3 write refused after a long notes wait answers the retryable contract.

Live prod signature (SCA-5449, served build ``543aa7fb2a39``, 2026-11-28):
``POST /v1/conversations/:id/reprocess`` answered a bare 500 after 8-298 s,
every failure ending at ``utils/conversations/v3/processing.py`` with
``RuntimeError: v3_processing_not_completed``. The conversation was unchanged:
the write was refused (a newer transcript revision, a lost lease, another
writer) or the run returned without a completed status. That is retryable, so
the route answers the same typed 503 + Retry-After contract a transient
provider fault uses, and one line names the stage and notes lane that spent
the wait.
"""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException, Response

from models.structured import Structured

import routers.conversations as conv_router
from database.conversations_v3_fence import PersistenceDecline, ProcessingPersistenceFenced, ReprocessInputChanged
from utils.conversations.processing_retry import ProcessingNotCompleted
from utils.conversations.v3 import Conflict, processing, service
from utils.llm.gateway_error_contract import (
    GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL,
    RETRYABLE_CONVERSATION_PROCESSING_ERROR_CODE,
    RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL,
    RETRYABLE_PROVIDER_FAILURE_SWITCH,
)
from utils.other.request_deadline import (
    REPROCESS_REQUEST_BUDGET_SECONDS,
    RequestDeadlineExceeded,
    request_deadline_remaining_seconds,
)


def _conversation():
    return SimpleNamespace(
        id='c',
        is_locked=False,
        finished_at=None,
        tile_state=None,
        summary_retryable=None,
        model_dump=lambda: {'id': 'c', 'sync_content_revision': 1},
    )


def _stub_writer(monkeypatch, *, token='token', fail_processing=None, settle_processing=None):
    monkeypatch.setattr(processing.leases, 'acquire', lambda *a: token)
    monkeypatch.setattr(processing.leases, 'keepalive', lambda *a: nullcontext())
    monkeypatch.setattr(processing.leases, 'release', lambda *a: None)
    monkeypatch.setattr(processing.fence, 'writer', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(processing.models, 'notes_mode', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(processing.policy, 'explicit_retry', lambda *a, **kw: False)
    monkeypatch.setattr(processing.writers, 'begin_processing', lambda *a, **kw: True)
    monkeypatch.setattr(processing.writers, 'fail_processing', fail_processing or (lambda *a, **kw: None))
    monkeypatch.setattr(processing.writers, 'settle_processing', settle_processing or (lambda *a, **kw: True))
    monkeypatch.setattr(processing, 'enqueue', lambda *a, **kw: None)


def _run_external(monkeypatch, fn, **kwargs):
    _stub_writer(monkeypatch, **kwargs)
    return processing.run_external(fn, 'u', 'en', _conversation())


def test_a_refused_write_names_the_persistence_stage(monkeypatch, caplog):
    monkeypatch.setattr(
        processing.fence,
        'persistence_declined',
        lambda: PersistenceDecline('source_changed', None, transient=True),
    )
    monkeypatch.setattr(processing, 'notes_stage', lambda: 'one_shot_notes')

    def fn(uid, language, conversation, *, persistence_observer, **kwargs):
        persistence_observer(False)
        return SimpleNamespace(status='completed')

    with caplog.at_level('WARNING'):
        with pytest.raises(ProcessingNotCompleted) as raised:
            _run_external(monkeypatch, fn)

    assert raised.value.stage == 'source_changed'
    assert raised.value.notes_stage == 'one_shot_notes'
    assert raised.value.elapsed_seconds >= 0.0
    assert 'event=v3_processing_not_completed stage=source_changed notes_stage=one_shot_notes' in caplog.text


def test_source_revision_race_during_failure_settlement_keeps_retryable_contract(reprocess_refusal, monkeypatch):
    monkeypatch.delenv(RETRYABLE_PROVIDER_FAILURE_SWITCH, raising=False)
    source_revision = [1]

    def fail_processing(uid, cid, token, expected_revision, *, content_hash):
        assert expected_revision == 1
        assert source_revision[0] == 2
        raise Conflict('processing_source_changed')

    def execute_reprocess(*args, **kwargs):
        def fn(uid, language, conversation, *, persistence_observer, **kwargs):
            source_revision[0] = 2
            persistence_observer(False)
            return SimpleNamespace(status='completed')

        return _run_external(monkeypatch, fn, fail_processing=fail_processing)

    monkeypatch.setattr(conv_router, 'execute_reprocess', execute_reprocess)

    with pytest.raises(HTTPException) as raised:
        _call_reprocess()

    assert raised.value.status_code == 503
    assert raised.value.detail == RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL
    assert raised.value.headers['Retry-After'] == '2'
    assert reprocess_refusal == ['failed']


def test_a_run_without_a_completed_status_names_the_completion_condition(monkeypatch):
    monkeypatch.setattr(processing.fence, 'persistence_declined', lambda: None)

    def fn(uid, language, conversation, *, persistence_observer, **kwargs):
        persistence_observer(True)
        return SimpleNamespace(status='processing')

    with pytest.raises(ProcessingNotCompleted) as raised:
        _run_external(monkeypatch, fn)

    assert raised.value.stage == 'status_not_completed'


def test_successful_write_preserves_other_settlement_conflicts(monkeypatch):
    def fn(uid, language, conversation, *, persistence_observer, **kwargs):
        persistence_observer(True)
        return SimpleNamespace(status='completed')

    def settle(*args, **kwargs):
        raise Conflict('account_deletion')

    with pytest.raises(Conflict, match='account_deletion'):
        _run_external(monkeypatch, fn, settle_processing=settle)


def test_a_deadline_after_persist_settles_the_summary_without_failing_it(monkeypatch):
    settled = []
    failed = []

    def fn(uid, language, conversation, *, persistence_observer, **kwargs):
        persistence_observer(True)
        raise RequestDeadlineExceeded('request budget spent before the next step')

    with pytest.raises(RequestDeadlineExceeded, match='request budget spent'):
        _run_external(
            monkeypatch,
            fn,
            fail_processing=lambda *a, **kw: failed.append((a, kw)),
            settle_processing=lambda *a, **kw: settled.append((a, kw)) or True,
        )

    assert len(settled) == 1
    assert settled[0][1]['notes'] is True
    assert failed == []


def test_a_post_persist_deadline_survives_a_settlement_conflict(monkeypatch):
    failed = []

    def fn(uid, language, conversation, *, persistence_observer, **kwargs):
        persistence_observer(True)
        raise RequestDeadlineExceeded('request budget spent before the next step')

    def conflict(*args, **kwargs):
        raise Conflict('processing_source_changed')

    with pytest.raises(RequestDeadlineExceeded, match='request budget spent'):
        _run_external(
            monkeypatch,
            fn,
            fail_processing=lambda *a, **kw: failed.append((a, kw)),
            settle_processing=conflict,
        )

    assert failed == []


def test_custom_stt_budget_stop_reprocess_settles_without_notes_or_coverage(monkeypatch):
    monkeypatch.setattr(processing.fence, 'persistence_declined', lambda: None)
    settled = []
    conversation = _conversation()
    conversation.model_dump = lambda: {'id': 'c', 'sync_content_revision': 1, 'uses_custom_stt': True}

    def fn(uid, language, conversation, *, persistence_observer, **kwargs):
        persistence_observer(True)
        return SimpleNamespace(status='completed', structured=Structured(title='word word'), home_hidden=False)

    _stub_writer(monkeypatch, settle_processing=lambda *a, **kw: settled.append((a, kw)) or False)
    processing.run_external(fn, 'u', 'en', conversation)
    ((args, kwargs),) = settled
    assert args[4] is None and kwargs['notes'] is False


@pytest.fixture
def reprocess_refusal(monkeypatch):
    """The real router up to execute_reprocess; the v3 writer is the only seam."""

    row = {'id': 'c', 'source': 'omi', 'language': 'en', 'status': 'completed'}
    monkeypatch.setattr(conv_router, '_get_valid_conversation_by_id', lambda *a, **kw: dict(row))
    monkeypatch.setattr(conv_router.conversations_db, 'is_soft_deleted', lambda conversation: False)
    monkeypatch.setattr(conv_router, 'python_owns_finalization', lambda conversation: True)
    monkeypatch.setattr(conv_router.transcribing_hold, 'retry_pending', lambda conversation: False)
    monkeypatch.setattr(conv_router.historical_projection, 'admit_reprocess', lambda *a, **kw: [])
    monkeypatch.setattr(conv_router.historical_projection, 'release', lambda *a, **kw: None)
    monkeypatch.setattr(conv_router, 'deserialize_conversation', lambda conversation: SimpleNamespace(language='en'))
    from database import processing_attention as attention_db

    monkeypatch.setattr(attention_db, 'generation', lambda conversation: 0)
    monkeypatch.setattr(attention_db, 'claim', lambda *a, **kw: ({'id': 'operation'}, True))
    monkeypatch.setattr(attention_db, 'owns_live_claim', lambda *a, **kw: True)
    finished = []
    monkeypatch.setattr(attention_db, 'finish', lambda uid, operation, outcome: finished.append(outcome))
    return finished


def _call_reprocess():
    return conv_router.reprocess_conversation(
        conversation_id='c', uid='u', response=Response(), background_tasks=BackgroundTasks(), rate_limit_expiry=42
    )


@pytest.fixture(autouse=True)
def released_slots(monkeypatch):
    releases = []

    def release(uid, policy, *, expires_at_ms):
        releases.append((uid, policy, expires_at_ms))

    monkeypatch.setattr(conv_router.redis_db, 'release_rate_limit', release)
    return releases


@pytest.mark.parametrize('stage', ['summary_busy', 'processing_source_changed'])
@pytest.mark.parametrize('enabled', [True, False])
def test_reprocess_lease_and_settle_refusals(stage, enabled, reprocess_refusal, released_slots, monkeypatch, caplog):
    if enabled:
        monkeypatch.delenv(RETRYABLE_PROVIDER_FAILURE_SWITCH, raising=False)
    else:
        monkeypatch.setenv(RETRYABLE_PROVIDER_FAILURE_SWITCH, 'off')

    conversation = _conversation()
    conversation.language = 'en'
    conversation.v3_derived = True
    monkeypatch.setattr(conv_router, 'deserialize_conversation', lambda row: conversation)

    @service.recording_short_path
    def process(uid, language, conversation, *, persistence_observer, **kwargs):
        assert stage == 'processing_source_changed'
        persistence_observer(True)
        return SimpleNamespace(status='completed')

    def settle(*args, **kwargs):
        raise Conflict('processing_source_changed')

    monkeypatch.setattr(conv_router, 'process_conversation', process)
    _stub_writer(monkeypatch, token=None if stage == 'summary_busy' else 'token', settle_processing=settle)

    with caplog.at_level('WARNING'), pytest.raises(HTTPException) as raised:
        _call_reprocess()

    assert reprocess_refusal == ['failed']
    if enabled:
        assert raised.value.status_code == 503
        assert raised.value.detail == RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL
        assert raised.value.headers['Retry-After'] == '2'
        assert released_slots == [('u', 'conversations:reprocess', 42)]
        warnings = [r.message for r in caplog.records if r.levelname == 'WARNING' and f'stage={stage} ' in r.message]
        assert len(warnings) == 1
        assert warnings[0].startswith('event=reprocess_processing_not_completed outcome=retryable_503 ')
    else:
        assert raised.value.status_code == 500
        assert raised.value.detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL
        assert released_slots == []


def test_reprocess_answers_the_typed_retryable_contract(reprocess_refusal, monkeypatch, released_slots):
    monkeypatch.delenv(RETRYABLE_PROVIDER_FAILURE_SWITCH, raising=False)
    monkeypatch.setattr(
        conv_router,
        'execute_reprocess',
        lambda *a, **kw: (_ for _ in ()).throw(
            ProcessingNotCompleted('source_changed', elapsed_seconds=118.4, notes_stage='one_shot_notes')
        ),
    )

    with pytest.raises(HTTPException) as raised:
        _call_reprocess()

    assert raised.value.status_code == 503
    assert raised.value.detail == RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL
    assert raised.value.detail['code'] == RETRYABLE_CONVERSATION_PROCESSING_ERROR_CODE
    assert raised.value.headers['Retry-After'] == '2'
    assert reprocess_refusal == ['failed']
    assert released_slots == [('u', 'conversations:reprocess', 42)]


def test_a_persistence_fence_is_the_same_retryable_refusal(reprocess_refusal, monkeypatch):
    monkeypatch.delenv(RETRYABLE_PROVIDER_FAILURE_SWITCH, raising=False)
    monkeypatch.setattr(
        conv_router,
        'execute_reprocess',
        lambda *a, **kw: (_ for _ in ()).throw(ProcessingPersistenceFenced('v3_processing_not_completed')),
    )

    with pytest.raises(HTTPException) as raised:
        _call_reprocess()

    assert raised.value.status_code == 503
    assert raised.value.detail == RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL


def test_the_kill_switch_restores_the_generic_500(reprocess_refusal, monkeypatch, released_slots):
    monkeypatch.setenv(RETRYABLE_PROVIDER_FAILURE_SWITCH, 'off')
    monkeypatch.setattr(
        conv_router,
        'execute_reprocess',
        lambda *a, **kw: (_ for _ in ()).throw(ProcessingNotCompleted('source_changed')),
    )

    with pytest.raises(HTTPException) as raised:
        _call_reprocess()

    assert raised.value.status_code == 500
    assert raised.value.detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL
    assert reprocess_refusal == ['failed']
    assert released_slots == []


# ---------------------------------------------------------------------------
# The 180 s client bound
# ---------------------------------------------------------------------------

# app/lib/backend/http/api/conversations.dart: reprocessRequestTimeout = 180 s.
# The route must answer inside that window or the client never receives the
# typed answer at all (F1, review-20261128t145546-ad0f).


def test_the_reprocess_budget_finishes_before_the_mobile_client_stops():
    assert 0 < REPROCESS_REQUEST_BUDGET_SECONDS <= 170
    assert REPROCESS_REQUEST_BUDGET_SECONDS < 180


def test_the_route_arms_the_budget_around_execute_reprocess(reprocess_refusal, monkeypatch):
    observed = {}

    def spend(*a, **kw):
        observed['remaining'] = request_deadline_remaining_seconds()
        raise RequestDeadlineExceeded('request budget spent before the next step')

    monkeypatch.setattr(conv_router, 'execute_reprocess', spend)

    with pytest.raises(HTTPException) as raised:
        _call_reprocess()

    assert raised.value.status_code == 503
    assert raised.value.detail == RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL
    assert raised.value.detail['code'] == RETRYABLE_CONVERSATION_PROCESSING_ERROR_CODE
    assert raised.value.headers['Retry-After'] == '2'
    assert reprocess_refusal == ['failed']
    assert observed['remaining'] is not None
    assert 0 < observed['remaining'] <= REPROCESS_REQUEST_BUDGET_SECONDS
    assert request_deadline_remaining_seconds() is None, 'the route must clear its deadline'


def test_a_successful_reprocess_clears_the_deadline(reprocess_refusal, monkeypatch):
    monkeypatch.setattr(conv_router, 'execute_reprocess', lambda *a, **kw: SimpleNamespace())
    monkeypatch.setattr(conv_router, '_reprocess_succeeded', lambda result, app_id: True)

    _call_reprocess()

    assert request_deadline_remaining_seconds() is None
    assert reprocess_refusal == ['succeeded']


def test_the_budget_answer_is_not_gated_by_the_provider_retry_switch(reprocess_refusal, monkeypatch, released_slots):
    """The request's own deadline is not a provider verdict; answer it either way."""
    monkeypatch.setenv(RETRYABLE_PROVIDER_FAILURE_SWITCH, 'off')
    monkeypatch.setattr(
        conv_router,
        'execute_reprocess',
        lambda *a, **kw: (_ for _ in ()).throw(RequestDeadlineExceeded('request budget spent')),
    )

    with pytest.raises(HTTPException) as raised:
        _call_reprocess()

    assert raised.value.status_code == 503
    assert raised.value.detail == RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL
    assert reprocess_refusal == ['failed']
    assert released_slots == [('u', 'conversations:reprocess', 42)]


def test_changed_input_requires_a_refresh_instead_of_automatic_retry(reprocess_refusal, monkeypatch):
    def changed(*args, **kwargs):
        raise ProcessingNotCompleted('reprocess_input_changed')

    monkeypatch.setattr(conv_router, 'execute_reprocess', changed)
    with pytest.raises(HTTPException) as raised:
        _call_reprocess()
    assert raised.value.status_code == 409
    assert raised.value.detail['code'] == 'reprocess_input_changed'
    assert 'Retry-After' not in (raised.value.headers or {})
    assert reprocess_refusal == ['failed']


def test_non_v3_stale_result_is_also_a_conflict(reprocess_refusal, monkeypatch):
    def changed(*args, **kwargs):
        raise ReprocessInputChanged('reprocess_input_changed')

    monkeypatch.setattr(conv_router, 'execute_reprocess', changed)
    with pytest.raises(HTTPException) as raised:
        _call_reprocess()
    assert raised.value.status_code == 409
    assert raised.value.detail['code'] == 'reprocess_input_changed'
