"""Pin terminal and retryable outcomes at the boundaries that make the decision."""

import json
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import stripe
from fastapi import HTTPException

from database import users
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.firestore_transaction_retry import FirestoreContentionExhausted
from routers import conversations, sync
from tests.unit.test_reprocess_v3_not_completed import _call_reprocess, released_slots, reprocess_refusal  # noqa: F401
from utils.batch_pipeline import intake
from utils.conversations.processing_retry import ProcessingNotCompleted
from utils.conversations.v3 import Conflict
from utils.memory.canonical_consolidation import plan_observation_intake
from utils.stripe import cancel_subscription_for_account_deletion
from utils.sync.receipt_clock import FutureCaptureRefused, FutureCaptureRetry


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'error, phase, status, code, retry',
    [
        (ValueError('truncated sync audio frame'), 'decode', 400, 'audio_decode_failed', None),
        (HTTPException(400, 'Audio decode failed'), 'sample_decode', 400, 'audio_decode_failed', None),
        (OSError('truncated sync audio frame'), 'decode', 503, 'sync_batch_unavailable', '30'),
        (ValueError('truncated sync audio frame'), 'stage', 503, 'sync_batch_unavailable', '30'),
        (FutureCaptureRefused(), 'decode', 400, 'invalid_capture_time', None),
        (FutureCaptureRetry(), 'decode', 503, 'capture_clock_anchor_unavailable', '30'),
    ],
)
async def test_wal_upload_fault(monkeypatch, error, phase, status, code, retry):
    monkeypatch.setenv('SYNC_RECORD_DECODE_FAILURE_MEMO', 'off')
    response = await intake._upload_failure_response(error, phase, monotonic(), True, None, 'u', 'content', [])
    assert (response.status_code, json.loads(response.body)['code'], response.headers.get('Retry-After')) == (
        status,
        code,
        retry,
    )


@pytest.mark.parametrize(
    'error, status, retry',
    [
        (BatchPrivacyBlocked('conversation_deleted'), 409, None),
        (FirestoreContentionExhausted('exhausted'), 503, '10'),
    ],
)
def test_sync_poll_preserves_privacy_and_contention(monkeypatch, error, status, retry):
    read = Mock(side_effect=error)
    monkeypatch.setattr(sync, 'get_durable_job_status', read)
    if retry:
        with pytest.raises(HTTPException) as raised:
            sync._read_sync_job_status('bp_job', 'u', None)
        response = raised.value
    else:
        response = sync._read_sync_job_status('bp_job', 'u', None)
        assert json.loads(response.body)['code'] == 'sync_batch_privacy_blocked'
    read.assert_called_once()
    assert (response.status_code, response.headers.get('Retry-After')) == (status, retry)


@pytest.mark.parametrize(
    'error, status, code, retry',
    [
        (ProcessingNotCompleted('source_changed'), 503, 'conversation_processing_retryable', '2'),
        (Conflict('account_deletion'), 403, 'account_deletion_in_progress', None),
    ],
)
def test_reprocess_writer_refusal(monkeypatch, reprocess_refusal, released_slots, error, status, code, retry):
    monkeypatch.setattr(conversations, 'execute_reprocess', Mock(side_effect=error))
    with pytest.raises(HTTPException) as raised:
        _call_reprocess()
    response = raised.value
    assert response.status_code == status and (response.headers or {}).get('Retry-After') == retry
    assert (response.detail['code'] if retry else response.detail) == code
    assert reprocess_refusal == ['failed'] and len(released_slots) == int(bool(retry))


@pytest.mark.parametrize(
    'marker, outcome',
    [
        ({'wipe_status': 'failed'}, 'resolved'),
        ({'wipe_status': 'blocked_operational_hold'}, 'not_actionable'),
        ({'wipe_status': 'blocked_operational_hold', 'wipe_hold_retry_requested': True}, 'resolved'),
    ],
)
def test_parked_storage_hold_does_not_loop_on_task_redelivery(monkeypatch, marker, outcome):
    collection = Mock()
    doc = SimpleNamespace(id='u', to_dict=lambda: marker)
    collection.where.return_value.limit.return_value.stream.return_value = [doc]
    monkeypatch.setattr(users, 'account_deletion_collection', lambda: collection)
    for _ in range(2):
        assert users.resolve_deletion_wipe_job_id('job') == {
            'outcome': outcome,
            'uid': 'u' if outcome == 'resolved' else None,
        }


@pytest.mark.parametrize('content', ['{"decisions": [', '{"decisions": []}', ''])
def test_bad_observations_partition_once_then_settle_for_review(content):
    items = [
        SimpleNamespace(
            memory_id=key,
            content='synthetic',
            sensitivity_labels=[],
            subject_entity_id=None,
            promotion=None,
            evidence=[],
        )
        for key in ('first', 'second')
    ]
    model = Mock()
    model.invoke.side_effect = [SimpleNamespace(content=content)] * 3
    decisions = plan_observation_intake(items, llm=model)
    assert [(d.source_memory_id, d.route) for d in decisions] == [('first', 'review'), ('second', 'review')]
    assert model.invoke.call_count == 3


@pytest.mark.parametrize(
    'readback, failure',
    [
        ({'status': 'canceled'}, None),
        ({'status': 'active'}, stripe.InvalidRequestError),
        (stripe.APIConnectionError('unavailable'), stripe.APIConnectionError),
    ],
)
def test_stripe_cancel_race_requires_terminal_readback(monkeypatch, readback, failure):
    active = stripe.Subscription.construct_from({'id': 'sub_test', 'status': 'active'}, None)
    cancel = Mock(side_effect=stripe.InvalidRequestError('already canceled', 'id', http_status=400))
    monkeypatch.setattr(stripe.Subscription, 'delete', cancel)
    retrieve = Mock(side_effect=[active, readback])
    monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    if failure:
        with pytest.raises(failure):
            cancel_subscription_for_account_deletion('sub_test')
    else:
        assert cancel_subscription_for_account_deletion('sub_test') is None
    assert retrieve.call_count == 2
    cancel.assert_called_once()
