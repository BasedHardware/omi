"""The stack may replay only a request-scoped, evidenced contention refusal."""

import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest

from database.firestore_transaction_retry import FirestoreContentionExhausted
from testing.listen_pusher_stack import run
from testing.listen_pusher_stack.rest_admission import (
    RECEIPT_FILE,
    RECEIPT_HEADER,
    admission_receipt,
    observe_admission,
)
from utils.conversations.processing_trigger import ProcessingTrigger


def response(status=200, *, identity='conversation', receipt=None):
    body = (
        {'conversation': {'id': identity, 'status': 'processing'}}
        if status == 200
        else {'detail': 'Conversation finalization is temporarily unavailable'}
    )
    return httpx.Response(status, json=body, headers={RECEIPT_HEADER: receipt} if receipt else {})


@pytest.fixture
def recovery(tmp_path, monkeypatch):
    receipt = {
        'request_id': 'refusal-1',
        'uid': 'uid',
        'conversation_id': 'conversation',
        'reason': 'firestore_contention_exhausted',
    }
    (tmp_path / RECEIPT_FILE).write_text(json.dumps(receipt) + '\n')
    job = {'id': 'job', 'dispatch_generation': 1, 'status': 'queued', 'attempt_count': 0}
    task = {'payload': {'job_id': 'job', 'dispatch_generation': 1}, 'url': 'http://127.0.0.1/worker'}
    stack = SimpleNamespace(
        state_dir=tmp_path,
        backend_port=1234,
        jobs_for=lambda *_: [dict(job)],
        finalization_tasks=[task],
        finalization_handler_url=task['url'],
        finalization_task_events=[{'admission_origin': 'rest'} for _ in range(3)],
        finalizer_events=[],
    )
    calls = []
    outcomes = [response()]

    class Client:
        def __init__(self, **options):
            assert 0 < options['timeout'] <= run.REST_FINALIZATION_RACE_TIMEOUT_SECONDS
            assert options['trust_env'] is False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, url, **options):
            calls.append((url, options))
            result = outcomes.pop(0)
            if isinstance(result, Exception):
                raise result
            if callable(result):
                return result()
            return result

    monkeypatch.setattr(httpx, 'AsyncClient', Client)
    responses = [response(), response(503, receipt='refusal-1'), response(), response()]
    return SimpleNamespace(stack=stack, calls=calls, outcomes=outcomes, responses=responses, receipt=receipt, job=job)


def recover(case, *, deadline=None):
    return asyncio.run(
        run._recover_contended_rest_admissions(
            case.stack,
            'conversation',
            'uid',
            case.responses,
            deadline=time.monotonic() + 60 if deadline is None else deadline,
            authorization='Bearer fixture-uid',
        )
    )


def test_refused_request_retries_once_and_preserves_other_receipts(recovery):
    results = recover(recovery)
    assert [result.status_code for result in results] == [200] * 4
    assert len(recovery.calls) == 1
    assert recovery.calls[0][0].endswith('/v1/conversations/conversation/finalize')
    assert recovery.calls[0][1]['headers']['Authorization'].endswith('uid')
    assert results[0] is recovery.responses[0]
    assert recovery.responses[1].status_code == 503  # original evidence retained


@pytest.mark.parametrize('case', ['missing', 'other_uid', 'other_conversation', 'other_reason', 'wrong_request'])
def test_generic_or_unattributed_503_is_never_retried(recovery, case):
    receipt = dict(recovery.receipt)
    if case == 'other_uid':
        receipt['uid'] = 'other'
    elif case == 'other_conversation':
        receipt['conversation_id'] = 'other'
    elif case == 'other_reason':
        receipt['reason'] = 'configuration_unavailable'
    elif case == 'wrong_request':
        receipt['request_id'] = 'another-request'
    path = recovery.stack.state_dir / RECEIPT_FILE
    path.write_text('' if case == 'missing' else json.dumps(receipt) + '\n')
    with pytest.raises(run.StackFailure, match='isolated contention refusal'):
        recover(recovery)
    assert not recovery.calls


def test_refusal_requires_accepted_peer_and_no_prior_provider_work(recovery):
    recovery.stack.finalizer_events = [{'conversation_id': 'conversation', 'event': 'provider_leaf'}]
    with pytest.raises(run.StackFailure, match='started provider work'):
        recover(recovery)
    assert not recovery.calls


def test_too_few_initial_admissions_cannot_skip_the_already_exists_proof(recovery):
    receipts = [dict(recovery.receipt, request_id=f'refusal-{i}') for i in range(3)]
    (recovery.stack.state_dir / RECEIPT_FILE).write_text(''.join(json.dumps(item) + '\n' for item in receipts))
    recovery.responses[:] = [response(), *(response(503, receipt=item['request_id']) for item in receipts)]
    with pytest.raises(run.StackFailure, match='isolated contention refusal'):
        recover(recovery)
    assert not recovery.calls


def test_missing_response_receipt_cannot_borrow_another_requests_failure(recovery):
    recovery.responses[1] = response(503)
    with pytest.raises(run.StackFailure, match='isolated contention refusal'):
        recover(recovery)
    assert not recovery.calls


def test_exhausted_burst_budget_does_not_start_retry(recovery):
    with pytest.raises(run.StackFailure, match='original burst budget'):
        recover(recovery, deadline=time.monotonic() - 1)
    assert not recovery.calls


@pytest.mark.parametrize(
    'result', [response(503), response(500), response(identity='other'), httpx.ReadTimeout('stall')]
)
def test_failed_retry_is_terminal_and_not_retried_again(recovery, result):
    recovery.outcomes[:] = [result]
    with pytest.raises(run.StackFailure):
        recover(recovery)
    assert len(recovery.calls) == 1


def test_retry_cannot_change_durable_identity(recovery):
    def wrong_generation():
        recovery.job['dispatch_generation'] = 2
        return response()

    recovery.outcomes[:] = [wrong_generation]
    with pytest.raises(run.StackFailure, match='changed the durable identity'):
        recover(recovery)


def test_retry_cannot_dispatch_another_task(recovery):
    def another_dispatch():
        recovery.stack.finalization_task_events.append({'admission_origin': 'rest'})
        return response()

    recovery.outcomes[:] = [another_dispatch]
    with pytest.raises(run.StackFailure, match='changed the durable identity'):
        recover(recovery)


def test_successful_burst_needs_no_refusal_evidence_or_retry(recovery):
    recovery.responses[:] = [response() for _ in range(4)]
    (recovery.stack.state_dir / RECEIPT_FILE).unlink()
    assert recover(recovery) == recovery.responses
    assert not recovery.calls


class AdmissionUnavailable(Exception):
    pass


@pytest.mark.parametrize(
    'case', ['contention', 'configuration', 'other_uid', 'other_conversation', 'other_trigger', 'no_request']
)
def test_observer_only_records_real_scoped_contention_and_reraises(case):
    cause = FirestoreContentionExhausted('synthetic contention')
    error = AdmissionUnavailable('unavailable')

    def original(*_, **__):
        if case != 'configuration':
            raise error from cause
        raise error

    observed = observe_admission(original, AdmissionUnavailable, uid='uid', conversation_id='conversation')
    receipt = {'request_id': 'one'}
    token = admission_receipt.set(None if case == 'no_request' else receipt)
    try:
        # Match the actual request's mutable context crossing a sync worker.
        async def invoke():
            await asyncio.to_thread(
                observed,
                uid='other' if case == 'other_uid' else 'uid',
                conversation_id='other' if case == 'other_conversation' else 'conversation',
                trigger=ProcessingTrigger.CAPTURE_END if case == 'other_trigger' else ProcessingTrigger.CLIENT_FINALIZE,
                require_cloud_tasks=True,
            )

        with pytest.raises(AdmissionUnavailable) as caught:
            asyncio.run(invoke())
        assert caught.value is error
        assert receipt.get('reason') == ('firestore_contention_exhausted' if case == 'contention' else None)
    finally:
        admission_receipt.reset(token)
