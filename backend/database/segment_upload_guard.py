"""Bind the inline processor's writes to the recording it was admitted for."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone

from database.conversation_effect_fence import (
    ConversationEffectFenced,
    require_active_account,
    require_conversation_not_tombstoned,
)


def _texts(segments):
    from utils.conversations.transcript_hash import canonical_segment

    return tuple(canonical_segment(segment).text for segment in segments)


@dataclass(frozen=True)
class UploadAdmission:
    uid: str
    conversation_id: str
    session: str
    admitted_at: datetime
    texts: tuple[str, ...]

    def matches(self, row: dict) -> bool:
        from database.conversations import decode_transcript_segments_verified

        if (
            row.get('status') != 'processing'
            or row.get('processing_admitted_at') != self.admitted_at
            or row.get('finalization_job_id') is not None
            or (row.get('external_data') or {}).get('from_segments_client_session_id') != self.session
            or any(row.get(k) for k in ('deleted', 'discarded', 'is_locked', 'recording', 'sync_merged_into'))
        ):
            return False
        segments = decode_transcript_segments_verified(
            self.uid, row.get('transcript_segments'), bool(row.get('transcript_segments_compressed'))
        )
        return bool(self.texts) and _texts(segments) == self.texts


_current: ContextVar[UploadAdmission | None] = ContextVar('segment_upload', default=None)


@contextmanager
def bind_upload(uid, conversation_id, session, segments):
    admission = UploadAdmission(uid, conversation_id, session, datetime.now(timezone.utc), _texts(segments))
    token = _current.set(admission)
    try:
        yield admission
    finally:
        _current.reset(token)


def current_upload(uid, conversation_id):
    admission = _current.get()
    if admission and (admission.uid, admission.conversation_id) == (uid, conversation_id):
        return admission
    return None


def upload_permitted(transaction, client, uid, conversation_id, row):
    session = (row.get('external_data') or {}).get('from_segments_client_session_id')
    if not session or row.get('is_locked') or row.get('recording') or row.get('sync_merged_into'):
        return False
    try:
        require_active_account(transaction, client, uid)
        for identity in (conversation_id, session):
            require_conversation_not_tombstoned(transaction, client, uid, identity)
    except ConversationEffectFenced:
        return False
    admission = current_upload(uid, conversation_id)
    return admission is None or admission.matches(row)
