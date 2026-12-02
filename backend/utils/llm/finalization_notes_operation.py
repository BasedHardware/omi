"""Pin the managed one-shot notes call to its job and request revision."""

from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import os
from uuid import UUID

import httpx

from utils.llm.idempotency_request import NOTES_V2_ROUTE
from utils.llm.notes_agent_policy import enabled as notes_agent_enabled

_input_revision: ContextVar[int | None] = ContextVar('finalization_notes_input_revision', default=None)
_job_created_at: ContextVar[datetime | None] = ContextVar('finalization_notes_created_at', default=None)
_job_id: ContextVar[str | None] = ContextVar('finalization_notes_v2_job', default=None)
_handback: ContextVar[InterruptedNotesReceipt | None] = ContextVar('interrupted_notes_receipt', default=None)
_recovered: ContextVar[str | None] = ContextVar('interrupted_notes_content', default=None)
INTERRUPTED_RECEIPT_FIELD = 'interrupted_notes_receipt'
INTERRUPTED_APPLIED_REVISION_FIELD = 'interrupted_notes_applied_revision'


@dataclass(frozen=True)
class InterruptedNotesReceipt:
    operation_id: str
    input_revision: int

    @classmethod
    def from_marker(cls, marker: object, job_id: str) -> 'InterruptedNotesReceipt':
        if not isinstance(marker, Mapping):
            raise ValueError('missing interrupted notes receipt')
        revision = marker.get('input_revision')
        operation = marker.get('operation_id')
        if (
            marker.get('protocol') != 2
            or marker.get('job_id') != job_id
            or type(revision) is not int
            or revision <= 0
            or not isinstance(operation, str)
            or operation != notes_v2_operation_id(job_id, revision)
        ):
            raise ValueError('invalid interrupted notes receipt')
        return cls(operation, revision)


def admit_v2_notes() -> bool:
    # Agent eligibility depends on evidence assembled after the job is created.
    # Only pin jobs created while agentic notes are disabled.
    return not notes_agent_enabled() and os.getenv('LISTEN_FINALIZATION_NOTES_V2_ADMISSION', '').strip().lower() == 'on'


@contextmanager
def finalization_notes_operation(
    job_id: str,
    protocol: int | None,
    created_at: datetime | None,
    *,
    handback: InterruptedNotesReceipt | None = None,
):
    if protocol not in (None, 2):
        raise RuntimeError('unsupported finalization notes protocol')
    if protocol == 2 and (created_at is None or created_at.tzinfo is None):
        raise RuntimeError('pinned notes job has no durable creation time')
    if handback is not None and protocol != 2:
        raise RuntimeError('interrupted notes requires the v2 protocol')
    receipt = _handback.set(handback)
    clock = _job_created_at.set(created_at if protocol == 2 else None)
    token = _job_id.set(job_id if protocol == 2 else None)
    try:
        yield
    finally:
        _job_id.reset(token)
        _job_created_at.reset(clock)
        _handback.reset(receipt)


def notes_prompt_time() -> datetime | None:
    return _job_created_at.get()


@contextmanager
def notes_input_revision(revision: int | None):
    token = _input_revision.set(revision)
    try:
        yield
    finally:
        _input_revision.reset(token)


def notes_operation_active() -> bool:
    return _job_id.get() is not None


def notes_v2_operation_id(job_id: str, input_revision: int) -> str:
    """Match finalization.NotesV2OperationID in the Go worker."""
    identity = f'omi:finalization:notes:v2\0{job_id}\0{input_revision}'.encode('utf-8')
    return str(UUID(bytes=sha256(identity).digest()[:16], version=4))


def interrupted_notes_active() -> bool:
    return _handback.get() is not None


def recovered_notes_content() -> str | None:
    receipt = _handback.get()
    return _recovered.get() if receipt and _input_revision.get() == receipt.input_revision else None


@asynccontextmanager
async def recover_interrupted_notes(uid: str, source_revision: int | None):
    receipt = _handback.get()
    if receipt is None:
        yield
        return
    if type(source_revision) is not int or source_revision < receipt.input_revision:
        raise RuntimeError('interrupted notes source revision went backwards')
    content = await _lookup_interrupted_notes(uid, receipt.operation_id)
    # Always reconcile the submitted revision. Apply its content only to that
    # revision. If the transcript advanced, the new revision gets its own POST.
    token = _recovered.set(content if source_revision == receipt.input_revision else None)
    try:
        yield
    finally:
        _recovered.reset(token)


async def _lookup_interrupted_notes(uid: str, operation_id: str) -> str:
    from utils.http_client import get_llm_gateway_client
    from utils.llm.gateway_client import get_llm_gateway_base_url, get_llm_gateway_service_token

    token = get_llm_gateway_service_token()
    if not token:
        raise RuntimeError('interrupted notes gateway credentials unavailable')
    response = await get_llm_gateway_client().get(
        f'{get_llm_gateway_base_url()}{NOTES_V2_ROUTE}/{operation_id}',
        headers={
            'Authorization': f'Bearer {token}',
            'X-Omi-Service-Caller': 'backend',
            'X-Omi-User-Uid': uid,
            'X-Omi-Request-Id': operation_id,
        },
        follow_redirects=False,
    )
    response.raise_for_status()
    if response.headers.get('X-Omi-Idempotency-Key') != operation_id:
        raise RuntimeError('interrupted notes gateway acknowledgment missing')
    choice = response.json()['choices'][0]
    message = choice['message']
    content = message.get('content')
    if (
        not isinstance(content, str)
        or not content.strip()
        or message.get('refusal')
        or choice.get('finish_reason') in {'content_filter', 'length'}
    ):
        raise RuntimeError('interrupted notes gateway completion unavailable')
    return content


async def route_notes_operation(request: httpx.Request) -> None:
    job_id = _job_id.get()
    if job_id is None:
        return
    if request.method != 'POST' or not request.url.path.endswith('/v1/chat/completions'):
        raise RuntimeError('unexpected managed notes operation route')
    body = json.loads(request.content)
    if body.get('model') != 'omi:auto:conv-structure' or body.get('stream', False) is not False:
        raise RuntimeError('unexpected managed notes operation request')
    revision = _input_revision.get()
    handback = _handback.get()
    if handback is not None and (type(revision) is not int or revision <= handback.input_revision):
        raise RuntimeError('interrupted notes must recover by GET')
    if revision is not None and revision > 0:
        key = notes_v2_operation_id(job_id, revision)
    else:
        # Older captures lack a durable source revision. They cannot hand back.
        request_identity = json.dumps([job_id, revision, body], sort_keys=True, separators=(',', ':'), allow_nan=False)
        key = str(UUID(bytes=sha256(request_identity.encode()).digest()[:16], version=4))
    request.url = request.url.copy_with(path=request.url.path.removesuffix('/v1/chat/completions') + NOTES_V2_ROUTE)
    request.headers['Idempotency-Key'] = key


async def verify_notes_receipt(response: httpx.Response) -> None:
    if response.is_success and response.headers.get('X-Omi-Idempotency-Key') != response.request.headers.get(
        'Idempotency-Key'
    ):
        raise RuntimeError('managed notes operation acknowledgment missing')
