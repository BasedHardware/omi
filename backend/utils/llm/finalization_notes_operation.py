"""Pin the managed one-shot notes call to its job and request revision."""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from hashlib import sha256
import json
from uuid import UUID

import httpx

from models.finalization_owner import HandedBackNotes, NotesHandbackUnavailable, bind_handback
from models.finalization_owner import notes_v2_operation_id as notes_v2_operation_id
from utils.llm.idempotency_request import NOTES_DAILY_USAGE_GATEWAY, NOTES_DAILY_USAGE_HEADER, NOTES_V2_ROUTE
from utils.executors import db_executor, run_blocking

_input_revision: ContextVar[int | None] = ContextVar('finalization_notes_input_revision', default=None)
_job_created_at: ContextVar[datetime | None] = ContextVar('finalization_notes_created_at', default=None)
_job_id: ContextVar[str | None] = ContextVar('finalization_notes_v2_job', default=None)


_handback: ContextVar[tuple[HandedBackNotes, str | None, Callable[[], HandedBackNotes]] | None] = ContextVar(
    'handed_back_notes', default=None
)


@contextmanager
def handed_back_notes(binding: HandedBackNotes, text: str | None, validate: Callable[[], HandedBackNotes]):
    token = _handback.set((binding, text, validate))
    try:
        with bind_handback(binding), finalization_notes_operation(binding.job_id, 2, binding.created_at):
            yield
    finally:
        _handback.reset(token)


def recovered_notes_text(uid: str | None, conversation_id: str) -> str | None:
    value = _handback.get()
    if value is None:
        return None
    binding, text, _ = value
    if (uid, conversation_id, _input_revision.get()) != (binding.uid, binding.conversation_id, binding.source_revision):
        raise NotesHandbackUnavailable('notes input changed during handback')
    return text


@contextmanager
def finalization_notes_operation(job_id: str, protocol: int | None, created_at: datetime | None):
    if protocol not in (None, 2):
        raise RuntimeError('unsupported finalization notes protocol')
    if protocol == 2 and (created_at is None or created_at.tzinfo is None):
        raise RuntimeError('pinned notes job has no durable creation time')
    clock = _job_created_at.set(created_at if protocol == 2 else None)
    token = _job_id.set(job_id if protocol == 2 else None)
    try:
        yield
    finally:
        _job_id.reset(token)
        _job_created_at.reset(clock)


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
    if handback is not None:
        binding, saved, validate = handback
        if (
            saved is not None
            or revision != binding.source_revision
            or revision == binding.submitted_revision
            or request.headers.get('X-Omi-User-Uid') != binding.uid
        ):
            raise NotesHandbackUnavailable('handback cannot submit under the recovered revision')
        await run_blocking(db_executor, validate)
    if revision is not None and revision > 0:
        key = notes_v2_operation_id(job_id, revision)
    else:
        # Older captures lack a durable source revision. They cannot hand back.
        request_identity = json.dumps([job_id, revision, body], sort_keys=True, separators=(',', ':'), allow_nan=False)
        key = str(UUID(bytes=sha256(request_identity.encode()).digest()[:16], version=4))
    request.url = request.url.copy_with(path=request.url.path.removesuffix('/v1/chat/completions') + NOTES_V2_ROUTE)
    request.headers['Idempotency-Key'] = key
    request.headers[NOTES_DAILY_USAGE_HEADER] = NOTES_DAILY_USAGE_GATEWAY


async def verify_notes_receipt(response: httpx.Response) -> None:
    if response.is_success and response.headers.get('X-Omi-Idempotency-Key') != response.request.headers.get(
        'Idempotency-Key'
    ):
        raise RuntimeError('managed notes operation acknowledgment missing')
