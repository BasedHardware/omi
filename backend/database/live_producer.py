"""Socket-scoped live producer authority. Enrollment belongs to a future rollout.

Old binaries do not check this marker. Only synthetic rows are enrolled until
every pre-fence socket and binary has drained. No timeout confers ownership.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

VERSION = 'live_producer_version'
TOKEN = 'live_producer_token'


@dataclass(frozen=True)
class LiveProducer:
    """One server-generated identity per recording and socket, immutable across transaction retries."""

    uid: str
    conversation_id: str
    recording_session_id: str
    predecessor: str | None = field(default=None, repr=False)
    token: str = field(default_factory=lambda: uuid4().hex, init=False, repr=False)

    def matches(self, uid: str, cid: str, rid: str) -> bool:
        return (uid, cid, rid) == (self.uid, self.conversation_id, self.recording_session_id)

    def eligible(self, row: dict) -> bool:
        return (
            type(row.get(VERSION)) is int
            and row[VERSION] == 1
            and row.get('id') == self.conversation_id
            and row.get('status') == 'in_progress'
            and row.get('data_protection_level') == 'enhanced'
            and row.get('private_cloud_sync_enabled', True) is True
            and row.get('visibility', 'private') == 'private'
            and row.get('deleted', False) is False
            and row.get('is_locked', False) is False
            and not any(
                key in row
                for key in ('listen_batch_producer', 'record_lane_owner', 'record_projection_revision', 'discarded')
            )
        )

    def bound(self, session: dict[str, object]) -> bool:
        uid = session.get('uid')
        cid = session.get('conversation_id')
        rid = session.get('recording_session_id')
        return (
            isinstance(uid, str)
            and isinstance(cid, str)
            and isinstance(rid, str)
            and self.matches(uid, cid, rid)
            and session.get('lifecycle_phase') == 'in_progress'
            and 'listen_producer_token' not in session
            and type(session.get('schema_version')) is int
            and session['schema_version'] == 1
            and type(session.get('lifecycle_version')) is int
            and session['lifecycle_version'] == 1
        )

    def can_claim(self, row: dict, session: dict | None) -> bool:
        if not self.eligible(row):
            return False
        if session is None:
            return self.predecessor is None and 'external_data' not in row
        if not self.bound(session) or row.get('external_data') != {'recording_session_id': self.recording_session_id}:
            return False
        previous = session.get(TOKEN)
        return (
            isinstance(previous, str)
            and len(previous) == 32
            and all(ch in '0123456789abcdef' for ch in previous)
            and previous in (self.token, self.predecessor)
        )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def permits_flush(client: Any, transaction: Any, uid: str, cid: str, row: dict, producer: LiveProducer | None) -> bool:
    """Consult only the already-read conversation for a legacy flush."""
    if VERSION not in row:
        return producer is None
    if producer is None or not producer.eligible(row):
        return False
    rid = producer.recording_session_id
    if not producer.matches(uid, cid, rid) or row.get('external_data') != {'recording_session_id': rid}:
        return False
    ref = client.collection('users').document(uid).collection('recording_sessions').document(rid)
    session = ref.get(transaction=transaction).to_dict() or {}
    expires = session.get('lease_expires_at')
    return (
        producer.bound(session)
        and session.get(TOKEN) == producer.token
        and isinstance(expires, datetime)
        and expires.tzinfo is not None
        and expires > _now()
    )
