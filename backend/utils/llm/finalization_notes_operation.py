"""Pin the managed one-shot notes call to its job and request revision."""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import os
from uuid import UUID

import httpx

from utils.llm.idempotency_request import NOTES_V2_ROUTE
from utils.llm.notes_agent_policy import enabled as notes_agent_enabled
from utils.executors import db_executor, run_blocking

_input_revision: ContextVar[int | None] = ContextVar('finalization_notes_input_revision', default=None)
_job_created_at: ContextVar[datetime | None] = ContextVar('finalization_notes_created_at', default=None)
_job_id: ContextVar[str | None] = ContextVar('finalization_notes_v2_job', default=None)


@dataclass(frozen=True)
class HandedBackNotes:
    uid: str
    conversation_id: str
    job_id: str
    finalization_revision: int
    owner_epoch: int
    submitted_revision: int
    source_revision: int
    operation_id: str
    created_at: datetime
    reconciled: bool

    @classmethod
    def from_row(cls, uid: str, conversation_id: str, row: dict) -> 'HandedBackNotes':
        custody = row.get('go_finalization_custody')
        receipt = custody.get('interrupted_notes_receipt') if isinstance(custody, dict) else None
        if not isinstance(receipt, dict):
            raise NotesHandbackUnavailable('missing notes handback receipt')
        job_id = receipt.get('job_id')
        submitted, source = receipt.get('input_revision'), row.get('sync_content_revision')
        revision, epoch = row.get('finalization_revision'), row.get('finalization_owner_epoch')
        prior_epoch = custody.get('finalization_owner_epoch')
        created = custody.get('created_at')
        if (
            row.get('finalization_engine') != 'python'
            or row.get('deleted')
            or row.get('is_deleted')
            or row.get('sync_merged_into')
            or receipt.get('protocol') != 2
            or custody.get('generation') != 'conversation_v1'
            or custody.get('finalization_engine') != 'go'
            or custody.get('uid') != uid
            or custody.get('conversation_id') != conversation_id
            or not isinstance(job_id, str)
            or not job_id
            or job_id != row.get('finalization_job_id')
            or job_id != custody.get('job_id')
            or any(type(value) is not int or value <= 0 for value in (submitted, source, revision, epoch, prior_epoch))
            or source < submitted
            or revision != custody.get('finalization_revision')
            or epoch != prior_epoch + 1
            or not isinstance(created, datetime)
            or created.tzinfo is None
        ):
            raise NotesHandbackUnavailable('invalid notes handback binding')
        key = notes_v2_operation_id(job_id, submitted)
        if receipt.get('operation_id') != key:
            raise NotesHandbackUnavailable('invalid notes handback operation')
        return cls(
            uid,
            conversation_id,
            job_id,
            revision,
            epoch,
            submitted,
            source,
            key,
            created,
            receipt.get('reconciled') is True,
        )


class NotesHandbackUnavailable(RuntimeError):
    """The worker cannot verify interrupted notes custody or its receipt."""


_handback: ContextVar[tuple[HandedBackNotes, str | None, Callable[[], HandedBackNotes]] | None] = ContextVar(
    'handed_back_notes', default=None
)


@contextmanager
def handed_back_notes(binding: HandedBackNotes, text: str | None, validate: Callable[[], HandedBackNotes]):
    token = _handback.set((binding, text, validate))
    try:
        with finalization_notes_operation(binding.job_id, 2, binding.created_at):
            yield
    finally:
        _handback.reset(token)


def current_handback() -> HandedBackNotes | None:
    value = _handback.get()
    return value[0] if value is not None else None


def recovered_notes_text(uid: str | None, conversation_id: str) -> str | None:
    value = _handback.get()
    if value is None:
        return None
    binding, text, _ = value
    if (uid, conversation_id, _input_revision.get()) != (binding.uid, binding.conversation_id, binding.source_revision):
        raise NotesHandbackUnavailable('notes input changed during handback')
    return text


def admit_v2_notes() -> bool:
    # Agent eligibility depends on evidence assembled after the job is created.
    # Only pin jobs created while agentic notes are disabled.
    return not notes_agent_enabled() and os.getenv('LISTEN_FINALIZATION_NOTES_V2_ADMISSION', '').strip().lower() == 'on'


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


def notes_v2_operation_id(job_id: str, input_revision: int) -> str:
    """Match finalization.NotesV2OperationID in the Go worker."""
    identity = f'omi:finalization:notes:v2\0{job_id}\0{input_revision}'.encode('utf-8')
    return str(UUID(bytes=sha256(identity).digest()[:16], version=4))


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


async def verify_notes_receipt(response: httpx.Response) -> None:
    if response.is_success and response.headers.get('X-Omi-Idempotency-Key') != response.request.headers.get(
        'Idempotency-Key'
    ):
        raise RuntimeError('managed notes operation acknowledgment missing')
