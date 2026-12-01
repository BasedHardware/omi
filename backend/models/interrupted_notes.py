"""Validate the durable ownership and identity of a Go notes handback."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import UUID


def notes_v2_operation_id(job_id: str, input_revision: int) -> str:
    """Match finalization.NotesV2OperationID in the Go worker."""
    identity = f'omi:finalization:notes:v2\0{job_id}\0{input_revision}'.encode('utf-8')
    return str(UUID(bytes=sha256(identity).digest()[:16], version=4))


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


_active_handback: ContextVar[HandedBackNotes | None] = ContextVar('active_notes_handback', default=None)


def current_handback() -> HandedBackNotes | None:
    return _active_handback.get()


@contextmanager
def bind_handback(binding: HandedBackNotes):
    token = _active_handback.set(binding)
    try:
        yield
    finally:
        _active_handback.reset(token)
