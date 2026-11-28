"""Pin the managed one-shot notes call to its job and request revision."""

from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json
import os
from uuid import UUID

import httpx

from llm_gateway.idempotency_request import NOTES_V2_ROUTE

_input_revision: ContextVar[int | None] = ContextVar('finalization_notes_input_revision', default=None)
_job_id: ContextVar[str | None] = ContextVar('finalization_notes_v2_job', default=None)


def admit_v2_notes() -> bool:
    return os.getenv('LISTEN_FINALIZATION_NOTES_V2_ADMISSION', '').strip().lower() == 'on'


@contextmanager
def finalization_notes_operation(job_id: str, protocol: int | None):
    if protocol not in (None, 2):
        raise RuntimeError('unsupported finalization notes protocol')
    token = _job_id.set(job_id if protocol == 2 else None)
    try:
        yield
    finally:
        _job_id.reset(token)


@contextmanager
def notes_input_revision(revision: int | None):
    token = _input_revision.set(revision)
    try:
        yield
    finally:
        _input_revision.reset(token)


def notes_operation_active() -> bool:
    return _job_id.get() is not None


async def route_notes_operation(request: httpx.Request) -> None:
    job_id = _job_id.get()
    if job_id is None:
        return
    if request.method != 'POST' or not request.url.path.endswith('/v1/chat/completions'):
        raise RuntimeError('unexpected managed notes operation route')
    body = json.loads(request.content)
    if body.get('model') != 'omi:auto:conv-structure' or body.get('stream', False) is not False:
        raise RuntimeError('unexpected managed notes operation request')
    request_identity = json.dumps(
        [job_id, _input_revision.get(), body], sort_keys=True, separators=(',', ':'), allow_nan=False
    )
    key = str(UUID(bytes=sha256(request_identity.encode()).digest()[:16], version=4))
    request.url = request.url.copy_with(path=request.url.path.removesuffix('/v1/chat/completions') + NOTES_V2_ROUTE)
    request.headers['Idempotency-Key'] = key


async def verify_notes_receipt(response: httpx.Response) -> None:
    if response.is_success and response.headers.get('X-Omi-Idempotency-Key') != response.request.headers.get(
        'Idempotency-Key'
    ):
        raise RuntimeError('managed notes operation acknowledgment missing')
