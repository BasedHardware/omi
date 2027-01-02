"""Read-only recording registration and snapshot checks for retries and no-speech plans."""

from datetime import datetime, timedelta, timezone
import hashlib
import json

from config.capture_retention import RETAINED_AT
from config.server_batch import owned
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from utils.batch_pipeline.live import register_recording

CAPTURE_PRIVACY_FIELDS = ('uses_custom_stt', 'private_cloud_sync_enabled', 'data_protection_level', RETAINED_AT)


def plan_digest(value):
    def encode(obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, frozenset):
            # A reader-built producer proof records its own query coverage as a frozenset so the
            # liveness predicate can tell it apart from a hand-built proof. Plans digest the whole
            # proof, so keep that authority bound in the approval while hashing it as deterministic
            # JSON. The in-memory type check in record_producer_proof is unchanged.
            return sorted(obj)
        raise TypeError('unsupported plan value')

    return hashlib.sha256(json.dumps(value, sort_keys=True, default=encode, separators=(',', ':')).encode()).hexdigest()


def conversation_path(value):
    parts = value.split('/') if isinstance(value, str) else []
    if len(parts) != 4 or parts[0] != 'users' or parts[2] != 'conversations' or not parts[1] or not parts[3]:
        raise ValueError('invalid conversation cursor')
    return parts[1], parts[3]


class RegistrationPlan:
    """Run the canonical registration logic without buffering any write."""

    def __init__(self, transaction):
        self.transaction = transaction
        self.job = None

    def get(self, *args):
        return self.transaction.get(*args)

    def check_privacy(self, *args, **kwargs):
        return self.transaction.check_privacy(*args, **kwargs)

    def put(self, table, key, value):
        if table != 'jobs' or self.job is not None:
            raise ValueError('unexpected registration writes')
        self.job = value


def registration(tx, uid, cid, row, server_flags):
    capture = RegistrationPlan(tx)
    if (
        not register_recording(
            uid,
            {**row, 'id': cid},
            now=0,
            transaction=capture,
            server_flags=server_flags,
        )
        or capture.job is None
    ):
        raise ValueError('registration refused')
    return capture.job


def row_state(row):
    # Bind the full snapshot: a content/custody/registration change must invalidate
    # approval, including encrypted content and future producer metadata.
    def encode(value):
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, bytes):
            return {'bytes_sha256': hashlib.sha256(value).hexdigest()}
        raise TypeError('unsupported row value')

    return hashlib.sha256(json.dumps(row, sort_keys=True, default=encode, separators=(',', ':')).encode()).hexdigest()


def capture_privacy_refused(row):
    return (
        row.get('uses_custom_stt')
        or not row.get('private_cloud_sync_enabled')
        or row.get('data_protection_level') not in {None, 'standard', 'enhanced'}
    )


def candidate_refusal(row, now):
    created = row.get('created_at')
    if RETAINED_AT in row or not isinstance(created, datetime):
        return 'not_candidate'
    created = created if created.tzinfo else created.replace(tzinfo=timezone.utc)
    if (
        row.get('record_lane_owner') != 'batch_live_v1'
        or row.get('status') != 'in_progress'
        or created > now - timedelta(hours=2)
        or any(row.get(k) for k in ('deleted', 'discarded', 'is_locked', 'sync_merged_into', 'finalization_job_id'))
    ):
        return 'not_candidate'
    if not owned(row):
        return 'barrier_mismatch'
    if capture_privacy_refused(row):
        return 'privacy_skipped'
    if row.get('record_upload_sessions'):
        return 'upload_pending'
    if row.get('record_upload_failed') or row.get('record_audio_partial'):
        return 'barrier_mismatch'
    return None


def owner_privacy_read(tx, uid, expected_generation=None):
    snapshots = {}
    generation = assert_batch_write_allowed(
        tx.client,
        tx.transaction,
        uid,
        expected_generation=expected_generation,
        snapshots=snapshots,
        allow_token_mint=False,
    )
    # A certified memo decision serves no rows; read the one row this caller
    # needs in the same transaction. The token read that certified the decision
    # already enrolled the owner's authority in this transaction's conflict set.
    user = snapshots.get('user')
    if user is None:
        user = tx.client.collection('users').document(uid).get(transaction=tx.transaction).to_dict() or {}
    if not user.get('private_cloud_sync_enabled', True):
        raise BatchPrivacyBlocked('recording_privacy_changed')
    return generation


def privacy_read(tx, uid, conversation_ids=(), expected_generation=None):
    owner_privacy_read(tx, uid, expected_generation)
    conversation_ids = tuple(conversation_ids)
    for cid in conversation_ids:
        if not capture_privacy_read(tx, uid, cid):
            raise BatchPrivacyBlocked('conversation_deleted', conversation_id=cid)
    # Full snapshots force the live authority walk: dry-run must not mint a
    # privacy-cache token even when generation memoization is serving.
    snapshots = {}
    generation = assert_batch_write_allowed(
        tx.client,
        tx.transaction,
        uid,
        conversation_ids=conversation_ids,
        expected_generation=expected_generation,
        snapshots=snapshots,
        allow_token_mint=False,
    )
    return generation


def capture_privacy_read(tx, uid, cid):
    # Call only after owner authority. Never load content or a job for a capture
    # whose projected privacy fields refuse processing; keep this uncached so
    # every authorizing transaction observes changes in capture consent.
    snapshot = (
        tx.client.collection('users')
        .document(uid)
        .collection('conversations')
        .document(cid)
        .get(transaction=tx.transaction, field_paths=list(CAPTURE_PRIVACY_FIELDS))
    )
    if not snapshot.exists or RETAINED_AT in (snapshot.to_dict() or {}):
        return False
    if capture_privacy_refused(snapshot.to_dict() or {}):
        raise BatchPrivacyBlocked('recording_privacy_changed', conversation_id=cid)
    return True


class RegistrationReads:
    """Read-only canonical registration adapter, including live privacy reads."""

    def __init__(self, tx, uid, cid):
        owner_privacy_read(tx, uid)
        if not capture_privacy_read(tx, uid, cid):
            raise BatchPrivacyBlocked('conversation_deleted', conversation_id=cid)
        self.tx = tx

    def get(self, *args):
        return self.tx.get(*args)

    def check_privacy(self, *args, **kwargs):
        return privacy_read(self.tx, *args, **kwargs)
