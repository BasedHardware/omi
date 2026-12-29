"""One aggregate observation per final conversation-level record_jobs_missing answer."""

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from prometheus_client import Counter

from config import listen_quiet_finalization, listen_reconnect, server_batch
from config.record_wal_identity import valid_id
from database import mobile_batch_guard
from database.quiet_check_retirement import quiet_check_id
from utils.conversations.recovery import structured_has_protected_content
from utils.executor_marks import no_provider_call
from utils.executors import db_executor, submit_with_context

COUNTER = Counter(
    'omi_record_jobs_missing_conversation_total',
    'Final conversation-level 503 answers by observed recording state, including repeated requests',
    ['branch'],
)
_BRANCHES = {
    key: COUNTER.labels(branch=key)
    for key in (
        'still_recording',
        'check_retired',
        'check_disabled_or_missed',
        'protected_edit',
        'empty_first_window',
        'phone_files_or_review',
        'active_or_unknown_lease',
        'over_24h_unexplained',
        'unclassified',
        'not_looked',
    )
}
# The uploads need the same threads. When the store is slow, the answers over this limit are counted without a read.
_places = threading.BoundedSemaphore(2)

# The fresh provenance projection can omit lifecycle fields. Never fetch title, notes, files or audio for telemetry.
_RECORD_FIELDS = [
    'status',
    'created_at',
    'external_data.recording_session_id',
    'external_data.server_batch_only',
    'record_lane_owner',
    'server_batch_only',
    'has_content',
    'server_batch_audio_start',
    'server_batch_audio_end',
    'listen_batch_producer.version',
    'listen_batch_producer.phase',
    'listen_batch_producer.drained',
    'listen_batch_producer.lease_expires_at',
    'listen_batch_producer.deadline_at',
    'closed_batch_lease_review_at',
    'mobile_batch_wait_until',
    'mobile_batch_archived',
]
_CHECK_FIELDS = [
    'kind',
    'status',
    'last_failure_code',
    'reconcile_after_at',
    'uid',
    'conversation_id',
    'recording_session_id',
    'lifecycle_phase',
    'lease_expires_at',
    'capture_end.pending_wals',
]


@dataclass(frozen=True, repr=False)
class Probe:
    client: Any
    uid: str
    cid: str
    now: datetime
    metadata: dict[str, Any] | None
    protected: bool


def prepare(store: Any, uid: str, cid: str, row: dict[str, Any]) -> Probe | None:
    """Keep only state already available at admission. The probe has no authority to change an answer."""
    try:
        if row.get('status') != 'in_progress':
            return None
        metadata: dict[str, Any] | None = None
        if 'created_at' in row:
            metadata = {}
            for field in _RECORD_FIELDS:
                root, _, child = field.partition('.')
                if child:
                    metadata.setdefault(root, {})[child] = (row.get(root) or {}).get(child)
                else:
                    metadata[root] = row.get(root)
        protected = structured_has_protected_content(row.get('structured'), row.get('user_title'))
        return Probe(store.client, uid, cid, datetime.now(timezone.utc), metadata, protected)
    except Exception:
        return None


def _classify(probe: Probe) -> str:
    from database.conversation_finalization_jobs import get_finalization_reconcile_stale_after

    client, uid, cid, now = probe.client, probe.uid, probe.cid, probe.now
    user = client.collection('users').document(uid)
    row = probe.metadata
    if row is None:
        ref = user.collection('conversations').document(cid)
        row = ref.get(field_paths=_RECORD_FIELDS, timeout=2, retry=None).to_dict() or {}
    if row.get('status') != 'in_progress':
        return 'unclassified'
    producer = listen_reconnect.producer(row)
    expiry = listen_reconnect.utc(producer.get('lease_expires_at'))
    if producer.get('phase') == 'active' and producer.get('drained') is False and expiry and expiry > now:
        return 'still_recording'

    check_ref = client.collection('conversation_finalization_jobs').document(quiet_check_id(uid, cid))
    sid = (row.get('external_data') or {}).get('recording_session_id')
    refs = [check_ref]
    if valid_id(sid):
        refs.append(user.collection('recording_sessions').document(sid))
    snapshots = {
        s.reference.path: s.to_dict() or {}
        for s in client.get_all(refs, field_paths=_CHECK_FIELDS, timeout=2, retry=None)
    }
    check = snapshots[check_ref.path]
    session = snapshots[refs[1].path] if len(refs) == 2 else {}
    bound = (
        session.get('uid') == uid
        and session.get('conversation_id') == cid
        and session.get('recording_session_id') == sid
    )
    empty = server_batch.owned(row) and not server_batch.has_audio(row)
    if (
        row.get('closed_batch_lease_review_at')
        or check.get('last_failure_code') in ('operator_review', 'record_orphan_repair')
        or (
            empty
            and (
                row.get('mobile_batch_archived')
                or mobile_batch_guard.waiting(row, now)
                or (bound and mobile_batch_guard.pending(session))
            )
        )
    ):
        return 'phone_files_or_review'
    if probe.protected and not listen_reconnect.end_due(row, now):
        return 'protected_edit'
    if empty:
        return 'empty_first_window'
    lease = listen_reconnect.utc(session.get('lease_expires_at'))
    if not bound or session.get('lifecycle_phase') != 'in_progress' or lease is None or lease > now:
        return 'active_or_unknown_lease'
    if check.get('kind') == 'listen_quiet_check' and check.get('status') == 'quiet_done':
        return 'check_retired'
    due = listen_reconnect.utc(check.get('reconcile_after_at'))
    if (
        not listen_quiet_finalization.enabled()
        or check.get('kind') != 'listen_quiet_check'
        or check.get('status') != 'waiting_quiet'
        or due is None
        or due <= now - get_finalization_reconcile_stale_after()
    ):
        return 'check_disabled_or_missed'
    created = listen_reconnect.utc(row.get('created_at'))
    # A thin provenance snapshot cannot rule out an edit. Never infer an unexplained old wait from it.
    if probe.metadata is not None and created and created < now - timedelta(days=1):
        return 'over_24h_unexplained'
    return 'unclassified'


def _count(branch: str) -> None:
    try:
        _BRANCHES[branch].inc()
    except Exception:
        pass


@no_provider_call
def _observe(probe: Probe) -> None:
    try:
        branch = _classify(probe)
    except Exception:
        branch = 'unclassified'
    finally:
        _places.release()
    _count(branch)


def observe(answer: object) -> None:
    """The final-answer hook runs once, outside transaction retries and after any replacement response."""
    probe = getattr(answer, 'wait_probe', None)
    if not isinstance(probe, Probe):
        _count('unclassified')
    elif not _places.acquire(blocking=False):
        _count('not_looked')
    else:
        try:
            submit_with_context(db_executor, _observe, probe)
        except Exception:
            _places.release()
            _count('not_looked')
