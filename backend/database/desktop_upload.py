"""Snapshot preconditions for recovery of a retried desktop transcript."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from models.conversation_enums import ConversationStatus


@dataclass(frozen=True)
class Receipt:
    session_id: str
    revision: datetime
    words: list[str]
    prepare_refresh: Callable | None = None


def stale_claim(conversation: dict, client_session_id: str, now: datetime) -> bool:
    external_data = conversation.get('external_data') or {}
    if external_data.get('from_segments_client_session_id') != client_session_id:
        return False
    if conversation.get('status') != ConversationStatus.processing.value:
        return False
    claimed_at = conversation.get('processing_admitted_at')
    if not isinstance(claimed_at, datetime):
        claimed_at = external_data.get('from_segments_claimed_at')
    if not isinstance(claimed_at, datetime):
        return False
    if claimed_at.tzinfo is None:
        claimed_at = claimed_at.replace(tzinfo=timezone.utc)
    return now - claimed_at > timedelta(minutes=15)


def active_writer(row: dict, session_id: str) -> bool:
    return bool(
        row.get('status') == 'processing'
        and not row.get('deferred')
        and (row.get('finalization_job_id') or not stale_claim(row, session_id, datetime.now(timezone.utc)))
    )


def eligible(row: dict, receipt: Receipt, updated_at: datetime | None) -> bool:
    """Only the original uploader's inactive, unmodified snapshot can be recovered."""
    from database.conversation_revisions import firestore_revision_datetime
    from models.finalization_owner import python_owns_finalization

    return (
        receipt.revision is not None
        and firestore_revision_datetime(updated_at) == receipt.revision
        and (row.get('external_data') or {}).get('from_segments_client_session_id') == receipt.session_id
        and python_owns_finalization(row)
        and not any(
            row.get(k)
            for k in (
                'deleted',
                'discarded',
                'recording',
                'is_locked',
                'has_transcript_corrections',
                'sync_live_target',
                'sync_merged_into',
                'record_projection_revision',
            )
        )
        and row.get('status') in ('completed', 'in_progress', 'processing')
        and not active_writer(row, receipt.session_id)
        and not (row.get('finalization_job_id') and row.get('finalization_status') in ('queued', 'leased'))
    )
