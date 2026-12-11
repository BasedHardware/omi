"""Request-scoped evidence for the isolated REST contention scenario only."""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import suppress
from pathlib import Path
from contextvars import ContextVar
from functools import wraps
from typing import Any, Callable, TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from testing.listen_pusher_stack.run import Stack

from database.firestore_transaction_retry import FirestoreContentionExhausted
from utils.conversations.processing_trigger import ProcessingTrigger

# The mutable receipt crosses Starlette's sync worker boundary; changing the
# ContextVar itself in that thread would not propagate back to the middleware.
admission_receipt: ContextVar[dict[str, str] | None] = ContextVar('stack_admission_receipt', default=None)
RECEIPT_HEADER = 'X-Omi-Stack-Contention-Receipt'
RECEIPT_FILE = 'rest_admission_refusals.jsonl'


def observe_admission(original: Callable, unavailable_type: type[Exception], *, uid: str, conversation_id: str):
    """Observe the real exception chain without changing admission or retrying it."""
    expected_uid, expected_conversation_id = uid, conversation_id

    @wraps(original)
    def observed(uid: str, conversation_id: str, **options):
        try:
            return original(uid, conversation_id, **options)
        except unavailable_type as error:
            receipt = admission_receipt.get()
            if (
                receipt is not None
                and uid == expected_uid
                and conversation_id == expected_conversation_id
                and options.get('trigger') is ProcessingTrigger.CLIENT_FINALIZE
                and isinstance(error.__cause__, FirestoreContentionExhausted)
            ):
                receipt.update(uid=uid, conversation_id=conversation_id, reason='firestore_contention_exhausted')
            raise

    return observed


class StackFailure(AssertionError):
    """An actionable scenario assertion failure."""


def _read_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding='utf-8').splitlines():
        with suppress(json.JSONDecodeError):
            value = json.loads(line)
            if isinstance(value, dict):
                rows.append(value)
    return rows


def _assert_opaque_task(task: dict[str, Any], job: dict[str, Any], stack: Stack) -> None:
    payload = task.get('payload')
    if payload != {'job_id': job.get('id'), 'dispatch_generation': job.get('dispatch_generation')}:
        raise StackFailure('Cloud Tasks handoff did not preserve the opaque durable job identity')
    if task.get('url') != stack.finalization_handler_url:
        raise StackFailure('Cloud Tasks handoff did not target the loopback worker route')


def _assert_rest_admission(response: httpx.Response, conversation_id: str) -> None:
    if response.status_code != 200:
        raise StackFailure(f'REST finalization returned HTTP {response.status_code}: {response.text[:120]}')
    body = response.json()
    conversation = body.get('conversation') if isinstance(body, dict) else None
    if (
        not isinstance(conversation, dict)
        or conversation.get('id') != conversation_id
        or conversation.get('status') != 'processing'
    ):
        raise StackFailure('REST finalization did not return the admitted processing snapshot')


async def _recover_contended_rest_admissions(
    stack: Stack,
    conversation_id: str,
    uid: str,
    responses: list[httpx.Response],
    *,
    deadline: float,
    authorization: str,
) -> list[httpx.Response]:
    """Exercise the explicit retry boundary without hiding other admission failures.

    Firestore's bounded contention budget may refuse one of the simultaneous
    requests. The server correctly returns 503 instead of claiming acceptance.
    Only that evidenced refusal gets one client retry after the burst settles,
    within the original burst budget. The durable task/restart assertions below
    still require every logical request to converge on the same handoff.
    """
    refused: list[int] = []
    for index, response in enumerate(responses):
        if response.status_code == 503 and response.json() == {
            'detail': 'Conversation finalization is temporarily unavailable'
        }:
            refused.append(index)
        else:
            _assert_rest_admission(response, conversation_id)
    if not refused:
        return responses

    # The HTTP detail is also used for missing worker configuration. It is not
    # sufficient authority to retry: this isolated listener must have recorded
    # exactly the matching exhausted transactions and accepted another caller.
    receipt_ids = [responses[index].headers.get(RECEIPT_HEADER) for index in refused]
    receipts = _read_events(stack.state_dir / RECEIPT_FILE)
    matching_receipts = [
        receipt
        for receipt in receipts
        if receipt.get('uid') == uid and receipt.get('conversation_id') == conversation_id
    ]
    if (
        not all(receipt_ids)
        or len(set(receipt_ids)) != len(refused)
        or len(matching_receipts) != len(refused)
        or {receipt.get('request_id') for receipt in matching_receipts} != set(receipt_ids)
        or any(receipt.get('reason') != 'firestore_contention_exhausted' for receipt in matching_receipts)
        or len(responses) - len(refused) < 2
    ):
        raise StackFailure('REST 503 did not match an isolated contention refusal with an accepted peer')
    jobs = stack.jobs_for(uid, conversation_id)
    tasks = stack.finalization_tasks
    rest_events = [event for event in stack.finalization_task_events if event.get('admission_origin') == 'rest']
    if (
        len(jobs) != 1
        or jobs[0].get('status') != 'queued'
        or jobs[0].get('attempt_count') != 0
        or len(tasks) != 1
        or len(rest_events) != len(responses) - len(refused)
        or any(event.get('conversation_id') == conversation_id for event in stack.finalizer_events)
    ):
        raise StackFailure('refused REST admission changed the durable handoff or started provider work')
    _assert_opaque_task(tasks[0], jobs[0], stack)

    recovered = list(responses)
    for index in refused:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise StackFailure('REST contention recovery exhausted the original burst budget')
        async with httpx.AsyncClient(timeout=remaining, trust_env=False) as client:
            try:
                response = await asyncio.wait_for(
                    client.post(
                        f'http://127.0.0.1:{stack.backend_port}/v1/conversations/{conversation_id}/finalize',
                        headers={'Authorization': authorization},
                    ),
                    timeout=remaining,
                )
            except (httpx.TimeoutException, asyncio.TimeoutError) as error:
                raise StackFailure('REST contention recovery exhausted the original burst budget') from error
        _assert_rest_admission(response, conversation_id)
        recovered[index] = response
    after_jobs = stack.jobs_for(uid, conversation_id)
    identity_keys = ('id', 'dispatch_generation', 'status', 'attempt_count')
    if (
        len(after_jobs) != 1
        or any(after_jobs[0].get(key) != jobs[0].get(key) for key in identity_keys)
        or stack.finalization_tasks != tasks
        or [event for event in stack.finalization_task_events if event.get('admission_origin') == 'rest'] != rest_events
        or any(event.get('conversation_id') == conversation_id for event in stack.finalizer_events)
    ):
        raise StackFailure('REST contention retry changed the durable identity or started provider work')
    print(f'rest_finalization_contention_recovered requests={len(refused)}', flush=True)
    return recovered
