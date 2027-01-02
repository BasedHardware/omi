"""The Firestore ownership fence shared by Python finalization and workerd.

Only rows marked pending in their creation transaction may enter Go
admission. A legacy or explicit Python decision is permanent. Handback
advances the epoch and pins Python. Go job documents retain their Go tag,
even after retirement, so delayed Python tasks cannot claim them.

Readers use this check on snapshots they already hold. It depends on
durable state, never on a process's rollout configuration.
"""

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import UUID
from typing import Any

ENGINE_FIELD = 'finalization_engine'
EPOCH_FIELD = 'finalization_owner_epoch'
CUSTODY_FIELD = 'go_finalization_custody'
PIN_AUTHORITY_FIELD = 'go_finalization_pin_authority'
REFUSAL = 'finalization_owned_elsewhere'


def eligible_new_source(row: Mapping[str, Any], *, status: str | None = None) -> bool:
    return (
        row.get('source') in ('omi', 'phone')
        and row.get('data_protection_level') in ('standard', 'enhanced')
        and (row.get('status') if status is None else status) == 'completed'
        and not any(
            row.get(field)
            for field in (
                'recording',
                'v3_derived',
                'sync_live_target',
                'sync_bridge_pending',
                'sync_merged_into',
                'capture_group',
                'deleted',
                'discarded',
                'deferred',
                'is_locked',
                'is_call',
                'calendar_event',
                'calendar_event_id',
                'photos',
            )
        )
        and row.get('record_lane_owner') not in ('batch_live_v1', 'batch_sync_v1')
    )


def python_owns_finalization(row: Mapping[str, Any]) -> bool:
    if ENGINE_FIELD not in row:
        return EPOCH_FIELD not in row
    epoch = row.get(EPOCH_FIELD)
    return row[ENGINE_FIELD] == 'python' and type(epoch) is int and epoch > 0


def completed_go_handback(uid: str, conversation_id: str, row: Mapping[str, Any]) -> dict[str, Any] | None:
    """Verify the completed folded job still binds to the Python-owned conversation."""
    custody = row.get(CUSTODY_FIELD)
    if row.get(ENGINE_FIELD) != 'python' or not isinstance(custody, dict):
        return None
    job_id = row.get('finalization_job_id')
    revision = row.get('finalization_revision')
    epoch = row.get(EPOCH_FIELD)
    prior_epoch = custody.get(EPOCH_FIELD)
    handed_back = custody.get('handed_back_sync_revision')
    if (
        not isinstance(job_id, str)
        or not job_id
        or custody.get('job_id') != job_id
        or custody.get('uid') != uid
        or custody.get('conversation_id') != conversation_id
        or custody.get('generation') != 'conversation_v1'
        or custody.get(ENGINE_FIELD) != 'go'
        or custody.get('processing_trigger') != 'sync_update'
        or custody.get('status') != 'completed'
        or custody.get('fanout_status') != 'completed'
        or type(handed_back) is not int
        or handed_back <= 0
        or handed_back != custody.get('go_fanout_sync_revision')
        or type(revision) is not int
        or revision <= 0
        or revision != custody.get('finalization_revision')
        or type(epoch) is not int
        or type(prior_epoch) is not int
        or prior_epoch <= 0
        or epoch != prior_epoch + 1
    ):
        return None
    return custody


class FinalizationOwnedElsewhere(RuntimeError):
    """A Python processor attempted to enter a non-Python finalization."""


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
        custody = row.get(CUSTODY_FIELD)
        if not isinstance(custody, dict):
            raise NotesHandbackUnavailable('missing Go custody')
        receipt = custody.get('interrupted_notes_receipt')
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
            or type(submitted) is not int
            or submitted <= 0
            or type(source) is not int
            or source < submitted
            or type(revision) is not int
            or revision <= 0
            or revision != custody.get('finalization_revision')
            or type(epoch) is not int
            or type(prior_epoch) is not int
            or prior_epoch <= 0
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
