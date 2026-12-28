"""Drain durable post-window artifact erasure under the account legal-hold gate."""

from datetime import datetime, timedelta, timezone
import hashlib
import logging
import os
import re
import time
from typing import Any, TypeGuard

from google.api_core.exceptions import FailedPrecondition, GoogleAPICallError, InvalidArgument, NotFound
from utils.observability.queue_flow import record_queue_rows
from utils.observability.queue_flow_transaction import track_queue_transaction
from google.cloud import firestore
from google.cloud.firestore_v1.base_client import _parse_batch_get  # pyright: ignore[reportPrivateUsage]
from google.cloud.firestore_v1.field_path import FieldPath

from config import sync_owner_cancel
from database import legal_holds, rpc_deadline
from database._client import get_data_plane_firestore_client
from database.batch_account_authority_schema import (
    ACCOUNT_DELETION_COLLECTION,
    account_recording_policy_denies,
    data_protection_denies,
    recording_policy_denies,
)
from database.batch_pipeline_conversation_purge import purge_cursor
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_privacy_queries import owner_documents
from database.batch_pipeline_purge import NAMESPACES, retire_recording_audio_job
from database.batch_pipeline_shadow_hook import purge_owner
from database.batch_privacy_late_intents import COLLECTION, DELAY, PROTECTION_FIELDS, SCOPE_HISTORY_REQUIRED
from database.privacy_check_metrics import (
    POST_WINDOW_ACCOUNT_DELETED_OLDEST_AGE,
    POST_WINDOW_CENSUS_OBSERVED_AT,
    POST_WINDOW_DEAD_LETTERS,
    POST_WINDOW_EXECUTION_DUE,
    POST_WINDOW_EXECUTION_OLDEST_AGE,
    POST_WINDOW_OPERATIONS,
    POST_WINDOW_OUTCOMES,
    POST_WINDOW_PROOF_DUE,
    POST_WINDOW_PROOF_OLDEST_AGE,
    POST_WINDOW_SWEEPS,
    POST_WINDOW_UNRESOLVED_PROOFS,
    observe_post_window_pending,
)
from utils.batch_pipeline.retention import (
    BATCH_OBJECT_BUCKET_ENV,
    batch_object_address,
    delete_batch_object,
    purge_go_staging_owner,
)
from utils.other.local_storage import create_storage_client

logger = logging.getLogger(__name__)
GATE_KIND = 'explicit_memory_deletion'
REASONS = frozenset({'account_deleted', 'data_protection', 'recording_policy'})
RETRY = timedelta(minutes=5)
HOLD_RETRY = timedelta(hours=1)
PAGE_RETRY = timedelta(seconds=5)
DEFAULT_PERMANENT_ATTEMPTS = 5
SCOPE_FIELDS = ('record_lane_owner', 'private_cloud_sync_enabled', 'uses_custom_stt')
MIGRATION_EPOCH_ENV = 'FIRESTORE_MIGRATION_EPOCH'
MIGRATION_EPOCH_CAUSE = 'migration_epoch'
# Firestore serves any microsecond read time inside its one-hour version window.
# Beyond it, point-in-time recovery serves whole-minute read times only and
# refuses any other with FailedPrecondition ("not a whole minute"). Keep a small
# clock margin below the hour.
EXACT_HISTORY = timedelta(minutes=57)
LEGACY_HISTORY_RETENTION = timedelta(days=7)
DEFAULT_PROOF_LIMIT = 200
DEFAULT_PROOF_BUDGET_SECONDS = 20
# Execution has its own budget so a certified intent finishes within the hour
# (SCA-6348 ruling): an intent keeps stepping inside one tick while it makes
# progress instead of taking one page per minute.
# Steps bound reads (each step budgets one 100-row artifact page plus 150
# supporting reads); seconds bound the tick.
DEFAULT_EXECUTE_LIMIT = 20
DEFAULT_EXECUTE_STEPS = 20
DEFAULT_EXECUTE_BUDGET_SECONDS = 25
# Restricting reasons scans this many due rows to find the allowed ones.
RESTRICTED_EXECUTE_SCAN = 500
# Skipped rows keep their date, so a filtered scan pages past them, up to this many pages a tick.
RESTRICTED_EXECUTE_PAGES = 4
ACCOUNT_DELETED_SCAN = 500
# David, 2026-12-17 (SCA-9622 comment 01a28603): erase the dead recording_policy batch_live_v1
# heads, transcribe the capture spans behind them. While the reason restriction keeps
# recording_policy out, this token in it runs recording_policy intents in dead-heads-only mode:
# a receipt is erased only when its job is a head the scheduler retired as
# recording_privacy_changed. Removing the token is the kill switch; Release owns rollout.
DEAD_HEADS = 'recording_policy_dead_heads'
# Recovery may requeue some of these (requeue_quarantined), so they are not erased outright: the
# receipt gets its own retry intent and dead-letters as recording_job_parked for operator action.
PARKED_JOB_STATES = frozenset({'dead', 'quarantined', 'quarantine_parked'})
# Proof that history cannot settle parks the intent (no schedule, row kept)
# instead of dead-lettering it; resolve_unresolved_proofs re-drives it.
UNRESOLVED_CAUSES = frozenset({'scope_history_ambiguous', 'scope_history_unavailable'})
_EARLIEST = datetime.min.replace(tzinfo=timezone.utc)
_clock = time.monotonic


class PermanentSweepError(ValueError):
    """A deterministic refusal that must keep a durable recovery record."""


class MigrationEpochError(PermanentSweepError):
    """The intent predates a database copy, which reset metadata and dropped history."""

    def __init__(self):
        super().__init__(MIGRATION_EPOCH_CAUSE)


def migration_epoch() -> datetime | None:
    """The snapshot time of the copy this database was populated from, or None.

    A copy (export/import) sets every document's create and update time to the
    copy time and keeps no point-in-time history from before it. Intents that
    changed before the epoch are evaluated only by the re-drive
    (scripts/redrive_batch_privacy_migration_epoch.py), which reads that
    metadata from the source database. An unreadable value raises, so intents
    retry instead of completing.
    """
    raw = os.getenv(MIGRATION_EPOCH_ENV, '').strip()
    if not raw:
        return None
    try:
        epoch = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        raise RuntimeError(f'{MIGRATION_EPOCH_ENV} must be an RFC3339 time') from None
    if epoch.utcoffset() is None:
        raise RuntimeError(f'{MIGRATION_EPOCH_ENV} must carry a UTC offset')
    return epoch


class MigrationOrigin:
    """Source-database metadata for an intent committed before the migration epoch.

    Every write stays on the target. Only the inputs that a copy resets are read
    here: the policy commit time, the scope at that commit, and receipt create
    times. A receipt absent from the source at the epoch was created after it,
    so its own create time is genuine.
    """

    # An operator-approved origin (SCA-6348 ruling) may erase a receipt whose recording lane is unproven.
    erase_unproven_lane = False

    def __init__(self, source: Any, commit_time: datetime, epoch: datetime | None = None):
        self.client = source
        self.commit_time = commit_time
        self.epoch = epoch
        self.reads = 0
        self.receipts = 0

    def receipt_create_times(self, page: list) -> dict[str, datetime]:
        if not page:
            return {}
        references = [self.client.document(snapshot.reference.path) for snapshot in page]
        times = {}
        for snapshot in self.client.get_all(references, field_paths=['owner_id']):
            self.reads += 1
            # Reverse sync (target to source after the flip) can re-create a
            # document on the source; only a create before the epoch is evidence.
            if snapshot.exists and (self.epoch is None or snapshot.create_time < self.epoch):
                times[snapshot.reference.path] = snapshot.create_time
        missing = [reference for reference in references if reference.path not in times]
        if missing and self.epoch is not None:
            # TTL keeps deleting on a frozen source: a receipt can be gone now yet
            # have been copied. Its state at the epoch decides, never the copy time.
            for snapshot in self._at_epoch(missing, self.epoch):
                self.reads += 1
                if snapshot.exists:
                    times[snapshot.reference.path] = snapshot.create_time
        return times

    def _at_epoch(self, references: list, epoch: datetime) -> list:
        # Reads older than an hour must name a whole minute. The epoch is set at
        # least a minute after the last source write (runbook), so the minute
        # floor sees the same documents.
        floor = epoch.replace(second=0, microsecond=0)
        for read_time in dict.fromkeys((epoch, floor)):
            try:
                return _historical_get_all(self.client, references, ['owner_id'], read_time)
            except (InvalidArgument, FailedPrecondition):
                continue
        raise PermanentSweepError('receipt_history_unavailable')

    @staticmethod
    def park(changes: dict) -> dict:
        # The live reconciler selects only due_at/execute_at. A re-driven intent
        # keeps its migration_epoch dead letter until it completes or fails.
        return {**changes, 'due_at': firestore.DELETE_FIELD, 'execute_at': firestore.DELETE_FIELD}

    @staticmethod
    def park_new(row: dict, now: datetime) -> dict:
        parked = {name: value for name, value in row.items() if name not in ('due_at', 'execute_at')}
        if 'dead_letter_error' not in parked:
            parked.update(dead_letter_error=MIGRATION_EPOCH_CAUSE, dead_lettered_at=now)
        return parked


def _attempt_limit() -> int:
    try:
        configured = os.getenv('BATCH_PRIVACY_LATE_SWEEP_PERMANENT_ATTEMPTS', str(DEFAULT_PERMANENT_ATTEMPTS))
        return max(1, min(20, int(configured)))
    except ValueError:
        return DEFAULT_PERMANENT_ATTEMPTS


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


def _attempts(previous: Any) -> int:
    return previous + 1 if type(previous) is int and 0 <= previous < 20 else 1


def _document_id(value: Any, limit: int = 1500) -> TypeGuard[str]:
    return (
        isinstance(value, str)
        and 0 < len(value.encode()) <= limit
        and '/' not in value
        and value not in ('.', '..')
        and not (value.startswith('__') and value.endswith('__'))
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def due_jobs(
    *, now: datetime, limit: int, execution: bool = False, firestore_client: Any = None, after: Any = None
) -> list:
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    field = 'execute_at' if execution else 'due_at'
    query = (
        client.collection(COLLECTION)
        .where(filter=firestore.FieldFilter(field, '<=', now))
        .order_by(field)
        .order_by(FieldPath.document_id())
    )
    if after is not None:
        query = query.start_after(after)
    return list(query.limit(limit).stream())


def _matches(snapshot, data, uid, reason, source, changed_at, create_time=None):
    created = snapshot.create_time if create_time is None else create_time
    if data.get('owner_id') != uid:
        return False
    if reason == 'account_deleted':
        # A completed, irreversible wipe owes all remnants of this account.
        return True
    pending = data.get('write_pending_until') or data.get('late_erasure_pending_until')
    # Registration happens before cloud IO. A still-open reservation at the
    # change may have landed an object after the first erasure passed its key.
    if not (isinstance(pending, datetime) and isinstance(created, datetime) and created <= changed_at <= pending):
        return False
    if reason == 'data_protection':
        return True
    if not source and data.get('record_lane_owner') in ('batch_sync_v1', 'legacy_final_pass_v1'):
        return False
    # A legacy reservation can predate both provenance stamping and job admission.
    return data.get('record_origin') is not False and (not source or source in (data.get('conversation_ids') or ()))


def _account_is_erased(client, uid, transaction):
    marker = client.collection(ACCOUNT_DELETION_COLLECTION).document(uid).get(transaction=transaction)
    user = client.collection('users').document(uid).get(transaction=transaction)
    return (marker.to_dict() or {}).get('wipe_status') == 'completed' and not user.exists


def _already_cleaned(receipt, owner_key):
    # Normal retention installs this TTL and removes the URI and cleanup
    # fields in one write, after deleting the object. A missing URI alone
    # provides no proof of cleanup.
    expiry = receipt.get('expires_at')
    return (
        receipt.get('owner_key') == owner_key
        and isinstance(expiry, datetime)
        and expiry.utcoffset() is not None
        and not {'uri', 'cleanup_after', 'cleanup_hold'}.intersection(receipt)
    )


def _pin(uid, data, storage):
    uri = data.get('uri')
    if not isinstance(uri, str) or not uri:
        raise PermanentSweepError('artifact_address')
    allowed = {value for name in BATCH_OBJECT_BUCKET_ENV if (value := os.getenv(name, '').strip())}
    try:
        bucket_name, path, generation = batch_object_address(uid, uri, allowed)
    except (TypeError, ValueError, AttributeError):
        raise PermanentSweepError('artifact_address') from None
    if generation is None:
        # These upload reservations own a create-only, attempt-scoped object
        # name. An unversioned reference outside that contract proves nothing.
        kind = data.get('kind')
        segment = data.get('segment_id')
        if (
            kind not in ('audio', 'result', 'results', 'voice_evidence')
            or not isinstance(segment, str)
            or path.rsplit('/', 3)[-3:-1] != [kind, segment]
            or not re.fullmatch(r'[a-f0-9]{32}\.enc', path.rsplit('/', 1)[-1])
        ):
            raise PermanentSweepError('artifact_identity')
        blob = storage.bucket(bucket_name).blob(path)
        try:
            blob.reload(timeout=5, retry=None)
        except NotFound:
            return None
        try:
            generation = int(blob.generation or 0)
        except (TypeError, ValueError):
            raise PermanentSweepError('artifact_identity') from None
    if generation <= 0:
        raise PermanentSweepError('artifact_identity')
    return f'gs://{bucket_name}/{path}#{generation}'


def _settle(client, uid):
    stuck = legal_holds.stuck_remote_erasure(uid, kind=GATE_KIND, firestore_client=client)
    if stuck is None:
        return
    token, target = stuck
    # Leave other gate owners' recovery to their existing consumers.
    if not target.startswith('late-batch:'):
        return
    namespace, _, uri = target.removeprefix('late-batch:').partition(':')
    if namespace not in NAMESPACES:
        return
    call = (lambda: delete_batch_object(uid, uri, timeout=5)) if uri else (lambda: purge_owner(namespace, uid))
    if legal_holds.settles_unknown_erasure(call):
        legal_holds.settle_stuck_remote_erasure(uid, kind=GATE_KIND, token=token, firestore_client=client)


def _authorize(client, reference, authority, uid, reason, event, artifact=None, *, retire_audio=None):
    @track_queue_transaction(firestore.transactional)
    def apply(transaction):
        authority.fence(transaction)
        latest = reference.get(transaction=transaction)
        if not latest.exists or latest.update_time != event.update_time:
            return 'changed'
        if reason == 'account_deleted' and not _account_is_erased(client, uid, transaction):
            return 'superseded'
        if artifact is not None:
            current = artifact.reference.get(transaction=transaction)
            if not current.exists or current.update_time != artifact.update_time:
                return 'changed'
            if retire_audio is not None:
                namespace, segment_id, pinned_uri, now = retire_audio
                retire_recording_audio_job(client, namespace, transaction, current, segment_id, pinned_uri, now)
                receipt = current.to_dict() or {}
                if receipt.get('erasure_requested') is not True or 'cleanup_after' in receipt:
                    # Fence late admission even when the matching job does not
                    # exist yet. Keep the receipt reachable for the gated sweep.
                    transaction.update(
                        current.reference, {'erasure_requested': True, 'cleanup_after': firestore.DELETE_FIELD}
                    )
                    return 'audio_prepared'
        return 'ready'

    return apply(client.transaction())


def _advance(
    client,
    reference,
    authority,
    event,
    uid,
    reason,
    changes,
    *,
    artifact=None,
    complete=False,
    preserve_artifact=False,
    receipt_retry=None,
    audio_prepared=False,
):
    @firestore.transactional
    def apply(transaction):
        authority.fence(transaction)
        latest = reference.get(transaction=transaction)
        if not latest.exists or latest.update_time != event.update_time:
            return False
        if reason == 'account_deleted' and not _account_is_erased(client, uid, transaction):
            if complete and artifact is None:
                transaction.delete(reference)
                return 'retired'
            return False
        if artifact is not None:
            current = artifact.reference.get(transaction=transaction)
            if not current.exists:
                return False
            if audio_prepared:
                # This transaction follows the receipt write in _authorize.
                # Accept only that write on the original upload reservation.
                prepared = {**(artifact.to_dict() or {}), 'erasure_requested': True}
                prepared.pop('cleanup_after', None)
                if current.create_time != artifact.create_time or current.to_dict() != prepared:
                    return False
            elif current.update_time != artifact.update_time:
                return False
            if receipt_retry is not None:
                debt_id = hashlib.sha256(f'{event.id}\0{artifact.reference.path}'.encode()).hexdigest()
                transaction.create(reference.parent.document(debt_id), receipt_retry)
            elif not preserve_artifact:
                transaction.delete(artifact.reference)
        if complete:
            transaction.delete(reference)
        else:
            transaction.update(reference, changes)
        return True

    advanced = apply(client.transaction())
    if advanced:
        if complete:
            record_queue_rows(
                'privacy_late_erasure',
                'done',
                accepted_at=event.create_time,
                disposition='retired' if advanced == 'retired' else 'done',
            )
        elif receipt_retry is not None and 'execute_at' in receipt_retry:
            record_queue_rows('privacy_late_erasure', 'in')
    return bool(advanced)


def _historical_get_all(client, documents, fields, read_time):
    # The high-level SDK only exposes current snapshots for point reads.
    request, references, kwargs = client._prep_get_all(documents, fields, None, None, 5)
    request.pop('transaction', None)
    request['read_time'] = read_time
    responses = client._firestore_api.batch_get_documents(request=request, metadata=client._rpc_metadata, **kwargs)
    return [_parse_batch_get(response, references, client) for response in responses]


def _historical_scope(client, reference, fields, read_time):
    snapshots = _historical_get_all(client, [reference], fields, read_time)
    if not snapshots:
        raise RuntimeError('recording scope read returned no snapshot')
    return snapshots[0]


def _scope_at_commit(client, uid, reference, fields, commit_time, conversation):
    """Return the scope document as committed with the intent, or refuse."""
    if datetime.now(timezone.utc) - commit_time < EXACT_HISTORY:
        return _historical_scope(client, reference, fields, commit_time)
    # Past the version window only whole minutes are readable. The first whole
    # minute after the Commit is the Commit's own state when nothing wrote the
    # document in between (a no-op Commit leaves an older update time).
    minute = commit_time.replace(second=0, microsecond=0)
    if minute < commit_time:
        minute += timedelta(minutes=1)
    snapshot = _historical_scope(client, reference, fields, minute)
    if not snapshot.exists:
        raise PermanentSweepError('scope_history_ambiguous')
    if snapshot.update_time <= commit_time:
        return snapshot
    data = snapshot.to_dict() or {}
    if conversation and snapshot.create_time <= commit_time and data.get('record_lane_owner') != 'batch_live_v1':
        # A record lane owner is immutable once claimed (batch intake refuses
        # to change it and conversation writes carry it forward), so a document
        # without batch_live_v1 a minute later had no batch_live_v1 lane at the
        # Commit and cannot owe recording erasure. The one writer that drops a
        # lane is a write under a denying data protection level; keep refusing
        # there.
        user = _historical_scope(client, client.collection('users').document(uid), PROTECTION_FIELDS, minute)
        if user.exists and not data_protection_denies(user.to_dict() or {}):
            return snapshot
    raise PermanentSweepError('scope_history_ambiguous')


def scope_denies(client, uid, reason, source, commit) -> bool:
    """Whether the scope committed with the intent at ``commit`` still owes erasure."""
    account_recording = reason == 'recording_policy' and not source
    if source:
        reference = client.document(f'users/{uid}/conversations/{source}')
        fields, denies = SCOPE_FIELDS, recording_policy_denies
    else:
        reference = client.collection('users').document(uid)
        if account_recording:
            fields, denies = ('private_cloud_sync_enabled',), account_recording_policy_denies
        else:
            fields, denies = PROTECTION_FIELDS, data_protection_denies
    snapshot = None if account_recording else reference.get(field_paths=fields, timeout=5, retry=None)
    # A later lane claim (or a new document with the same ID) cannot turn an
    # ordinary edit into recording erasure. A later re-enable cannot undo a
    # genuine obligation. Recover the exact state committed with the intent.
    if snapshot is None or not snapshot.exists or snapshot.update_time > commit:
        try:
            snapshot = _scope_at_commit(client, uid, reference, fields, commit, bool(source))
        except PermanentSweepError:
            raise
        except (GoogleAPICallError, TimeoutError, RuntimeError, ValueError) as error:
            if account_recording or (
                isinstance(error, (InvalidArgument, FailedPrecondition))
                and datetime.now(timezone.utc) - commit >= timedelta(hours=1)
            ):
                raise PermanentSweepError('scope_history_unavailable') from None
            raise
    return denies(snapshot.to_dict() or {})


def _certify_scope(client, event, uid, reason, source, changed_at, now, origin=None):
    if origin is None:
        owed = scope_denies(client, uid, reason, source, event.create_time)
    else:
        owed = scope_denies(origin.client, uid, reason, source, origin.commit_time)
        origin.reads += 1  # At least the current or the historical scope document.
    option = firestore.LastUpdateOption(event.update_time)
    if not owed:
        event.reference.delete(option=option)
        record_queue_rows('privacy_late_erasure', 'done', accepted_at=event.create_time, disposition='retired')
        return 'superseded'
    changes = {'scope_verified': True, 'due_at': firestore.DELETE_FIELD, 'execute_at': max(now, changed_at + DELAY)}
    event.reference.update(changes if origin is None else origin.park(changes), option=option)
    return 'scope_verified'


def _receipt_failure(client, event, authority, uid, reason, now, artifact, error, changed_at=None, origin=None):
    data = event.to_dict()
    direct = 'artifact_id' in data
    attempts = _attempts(data.get('permanent_attempts'))
    dead = attempts >= _attempt_limit()
    retry = {
        'uid': uid,
        'reason': reason,
        # Keep the policy Commit's full precision: a retry's own create time
        # is when the retry was written, not when the change committed.
        'changed_at': data['changed_at'] if changed_at is None else changed_at,
        'conversation_id': data.get('conversation_id', ''),
        'scope_verified': data.get('scope_verified', False),
        'artifact_id': artifact.id,
        'namespace_index': data.get('namespace_index', 0),
        'permanent_attempts': attempts,
    }
    if dead:
        retry.update(dead_letter_error=str(error), dead_lettered_at=now)
    else:
        retry['execute_at'] = now + RETRY
    if direct:
        changes = retry
        if dead:
            changes['execute_at'] = firestore.DELETE_FIELD
    else:
        # Register the retry atomically with advancing the scan. No later
        # receipt waits for retries on a different storage identity.
        changes = {'after': artifact.id, 'execute_at': now + PAGE_RETRY, 'has_receipt_retries': True}
    if origin is not None:
        # A retry carries the pre-epoch change, so only the re-drive may run it.
        changes = changes if direct and dead else origin.park(changes)
        retry = origin.park_new(retry, now)
    if not _advance(
        client,
        event.reference,
        authority,
        event,
        uid,
        reason,
        changes,
        artifact=artifact,
        preserve_artifact=True,
        receipt_retry=None if direct else retry,
    ):
        return 'changed'
    if dead:
        if direct:
            record_queue_rows('privacy_late_erasure', 'parked')
        POST_WINDOW_DEAD_LETTERS.labels(str(error)).inc()
        logger.error('batch privacy late sweep receipt dead-lettered cause=%s', error)
        return 'dead_lettered'
    return 'retry'


def _legacy_history_expiry(event, data, commit=None) -> datetime | None:
    if data.get(SCOPE_HISTORY_REQUIRED) is True or data.get('scope_verified') is True:
        return None
    # Receipt retries preserve the original policy timestamp in changed_at. A
    # migration re-drive passes the source Commit: a copy resets create times.
    committed = data.get('changed_at') if 'artifact_id' in data else event.create_time if commit is None else commit
    if not isinstance(committed, datetime) or committed.utcoffset() is None:
        return None
    return committed + LEGACY_HISTORY_RETENTION


def _head_state(client, namespace, uid, receipt) -> str:
    """Classify a matching receipt for dead-heads-only execution; nothing owed is dropped.

    ``erase``: the job is ``privacy_blocked`` (fenced, any reason: never transcribed), or there is no
    job and nothing owns cleanup (an upload never admitted, which the unrestricted pass erases too).
    ``finished``: committed (transcribed) or no job, and retention owns the object: the receipt
    carries ``cleanup_after`` (set with the commit, ``stage_completion_expiry``) or is already
    cleaned. Kept: the capture span stays transcribed.
    ``parked``: dead, quarantined, or committed without a retention deadline. The scan moves on;
    the receipt keeps a retry intent that dead-letters visibly if the job never settles.
    ``stopped``: an operator stopped it. Handled like ``parked``, also by an unrestricted pass.
    ``live``: any other state; the intent waits 5 minutes.
    """
    retained = 'cleanup_after' in receipt or _already_cleaned(receipt, privacy_owner_key(uid))
    segment_id = receipt.get('segment_id')
    data = {}
    if _document_id(segment_id):
        job = client.document(f'{namespace}_jobs/{segment_id}').get(timeout=5, retry=None)
        data = (job.to_dict() or {}) if job.exists else {}
    if data.get('owner_id') != uid:
        return 'finished' if retained else 'erase'
    state = data.get('state')
    if state == 'privacy_blocked':
        # Its owner asked to delete it. Their next request erases it (``owner_cancel``), or the operator ends it.
        return 'stopped' if sync_owner_cancel.stopped_by_operator(data) else 'erase'
    if state == 'committed':
        return 'finished' if retained else 'parked'
    return 'parked' if state in PARKED_JOB_STATES else 'live'


def _run(client, event, now, origin=None, dead_heads_only=False):
    data = event.to_dict() or {}
    uid, reason, changed_at = data.get('uid'), data.get('reason'), data.get('changed_at')
    index, source, after = data.get('namespace_index', 0), data.get('conversation_id'), data.get('after')
    artifact_id = data.get('artifact_id')
    if (
        not _document_id(uid, 256)
        or not isinstance(reason, str)
        or reason not in REASONS
        or not isinstance(changed_at, datetime)
        or changed_at.utcoffset() is None
        or type(index) is not int
        or not 0 <= index <= len(NAMESPACES)
        or (source != '' and not _document_id(source, 256))
        or (reason != 'recording_policy' and source)
        or (after is not None and not _document_id(after))
        or ('artifact_id' in data and (not _document_id(artifact_id) or index == len(NAMESPACES)))
    ):
        raise PermanentSweepError('malformed_intent')
    if origin is None and reason != 'account_deleted':
        # Only an account wipe is decided without receipt or scope metadata.
        epoch = migration_epoch()
        if epoch is not None and now >= epoch and changed_at < epoch:
            raise MigrationEpochError()
    commit = event.create_time if origin is None else origin.commit_time
    if artifact_id is None and isinstance(commit, datetime):
        # This intent is written in the policy Commit itself, so its create
        # time is that Commit at full server precision. changed_at carries a
        # request-time transform, which can be stamped on a coarser grain (the
        # Firestore emulator floors it to the millisecond); an artifact
        # registered microseconds earlier would then look newer than the
        # change and escape erasure. Receipt retries carry this exact bound.
        changed_at = commit
    if reason != 'account_deleted' and data.get('scope_verified') is not True:
        history_expiry = _legacy_history_expiry(event, data, commit)
        if history_expiry is not None and history_expiry <= now:
            # David's SCA-6348 ruling accepts the legacy intent's denial after
            # nam5 history expires. The execution pass still applies its fences.
            changes = {
                'scope_verified': True,
                'scope_proof': 'legacy_history_expired',
                'due_at': firestore.DELETE_FIELD,
                'execute_at': max(now, changed_at + DELAY),
                'proof_unresolved_at': firestore.DELETE_FIELD,
                'proof_unresolved_cause': firestore.DELETE_FIELD,
                'permanent_attempts': firestore.DELETE_FIELD,
            }
            # A re-driven pre-epoch intent stays parked; only the re-drive runs it.
            changes = changes if origin is None else origin.park(changes)
            return 'scope_verified' if _reschedule(event, changes) else 'changed'
        if artifact_id and reason == 'recording_policy' and not source:
            # A legacy receipt retry's create time identifies the retry, not the policy Commit.
            raise PermanentSweepError('scope_history_unavailable')
        return _certify_scope(client, event, uid, reason, source, changed_at, now, origin)
    if origin is None and 'execute_at' not in data:
        _reschedule(event, {'due_at': firestore.DELETE_FIELD, 'execute_at': max(now, changed_at + DELAY)})
        return 'queued'
    if changed_at + DELAY > now:
        if origin is None:
            _reschedule(event, {'execute_at': changed_at + DELAY})
        return 'early'
    park = (lambda changes: changes) if origin is None else origin.park
    key = privacy_owner_key(uid)
    _settle(client, uid)
    with legal_holds.bounded_destructive_unit(uid, kind=GATE_KIND, firestore_client=client) as authority:
        status = _authorize(client, event.reference, authority, uid, reason, event)
        if status == 'superseded':
            _advance(client, event.reference, authority, event, uid, reason, {}, complete=True)
            return status
        if status != 'ready':
            return status
        if index >= len(NAMESPACES):
            if _advance(client, event.reference, authority, event, uid, reason, {}, complete=True):
                if not data.get('has_receipt_retries'):
                    POST_WINDOW_SWEEPS.labels(reason).inc()
                return 'completed'
            return 'changed'

        namespace = NAMESPACES[index]
        if artifact_id:
            page = [client.document(f'{namespace}_artifacts/{artifact_id}').get()]
        else:
            page = owner_documents(
                client, namespace, 'artifacts', key, after=purge_cursor(client, namespace, 'artifacts', after)
            )
        created = {}
        if origin is not None:
            origin.receipts += len(page)
            # Look up only receipts that every other window condition admits.
            candidates = [s for s in page if _matches(s, s.to_dict() or {}, uid, reason, source, changed_at, _EARLIEST)]
            created = origin.receipt_create_times(candidates)
        for snapshot in page:
            receipt = snapshot.to_dict() or {}
            create_time = created.get(snapshot.reference.path, snapshot.create_time)
            if not _matches(snapshot, receipt, uid, reason, source, changed_at, create_time):
                continue
            pending = receipt.get('write_pending_until')
            if isinstance(pending, datetime) and pending > now:
                changes = park({'execute_at': pending + PAGE_RETRY})
                _advance(client, event.reference, authority, event, uid, reason, changes)
                return 'waiting_for_upload'
            head = _head_state(client, namespace, uid, receipt) if reason == 'recording_policy' else None
            if head == 'stopped' or (dead_heads_only and head == 'parked'):
                # Never park the owner's whole scan on one receipt, and never drop it.
                error = PermanentSweepError('recording_job_parked')
                return _receipt_failure(client, event, authority, uid, reason, now, snapshot, error, changed_at, origin)
            if dead_heads_only:
                if head == 'live':
                    # Wait until it is fenced or committed; acknowledging now would drop the obligation.
                    _advance(client, event.reference, authority, event, uid, reason, park({'execute_at': now + RETRY}))
                    POST_WINDOW_OPERATIONS.labels(reason, 'waiting_live').inc()
                    return 'waiting_for_head'
                if head == 'finished':
                    POST_WINDOW_OPERATIONS.labels(reason, 'skipped_finished').inc()
                    continue
            if (
                reason == 'recording_policy'
                and not source
                and receipt.get('record_lane_owner') != 'batch_live_v1'
                and not (origin is not None and origin.erase_unproven_lane)
            ):
                error = PermanentSweepError('recording_lane_unproven')
                return _receipt_failure(client, event, authority, uid, reason, now, snapshot, error, changed_at, origin)
            uri = None
            storage = None
            if not _already_cleaned(receipt, key):
                storage = rpc_deadline.bind_storage_client(create_storage_client())
                try:
                    uri = _pin(uid, receipt, storage)
                except PermanentSweepError as error:
                    return _receipt_failure(
                        client, event, authority, uid, reason, now, snapshot, error, changed_at, origin
                    )
            segment_id = receipt.get('segment_id')
            retire_audio = None
            if reason == 'recording_policy' and receipt.get('kind') == 'audio' and _document_id(segment_id):
                retire_audio = (namespace, segment_id, uri, now)
            authorization = _authorize(
                client, event.reference, authority, uid, reason, event, artifact=snapshot, retire_audio=retire_audio
            )
            if authorization not in {'ready', 'audio_prepared'}:
                return 'changed'
            if uri:
                authority.remote(
                    lambda: delete_batch_object(uid, uri, timeout=5, storage_client=storage),
                    target=f'late-batch:{namespace}:{uri}',
                )
                POST_WINDOW_OPERATIONS.labels(reason, 'object_storage').inc()
            changes = park({'after': snapshot.id, 'needs_postgres': True, 'execute_at': now + PAGE_RETRY})
            if _advance(
                client,
                event.reference,
                authority,
                event,
                uid,
                reason,
                changes,
                artifact=snapshot,
                audio_prepared=authorization == 'audio_prepared',
            ):
                POST_WINDOW_OPERATIONS.labels(reason, 'firestore').inc()
            return 'progress'

        if artifact_id:
            if data.get('needs_postgres'):
                rows = authority.remote(lambda: purge_owner(namespace, uid), target=f'late-batch:{namespace}')
                POST_WINDOW_OPERATIONS.labels(reason, 'postgres').inc(rows)
            return (
                'completed'
                if _advance(client, event.reference, authority, event, uid, reason, {}, complete=True)
                else 'changed'
            )
        if page:
            changes = park({'after': page[-1].id, 'execute_at': now + PAGE_RETRY})
        else:
            if reason == 'account_deleted':
                # A worker that held a lease during the wipe could still write to its staging prefix.
                # Artifacts are erased above, only through a receipt that names this owner.
                staging = rpc_deadline.bind_storage_client(create_storage_client())
                authority.remote(
                    lambda: purge_go_staging_owner(uid, namespace, storage_client=staging),
                    target=f'late-batch-storage:{namespace}',
                )
                POST_WINDOW_OPERATIONS.labels(reason, 'object_storage').inc()
            if data.get('needs_postgres') or reason == 'account_deleted':
                rows = authority.remote(lambda: purge_owner(namespace, uid), target=f'late-batch:{namespace}')
                POST_WINDOW_OPERATIONS.labels(reason, 'postgres').inc(rows)
            changes = park(
                {
                    'namespace_index': index + 1,
                    'after': None,
                    'needs_postgres': False,
                    'execute_at': now + PAGE_RETRY,
                }
            )
        _advance(client, event.reference, authority, event, uid, reason, changes)
        return 'progress'


def _reschedule(event, changes) -> bool:
    try:
        event.reference.update(changes, option=firestore.LastUpdateOption(event.update_time))
    except (FailedPrecondition, NotFound):
        return False
    except GoogleAPICallError as error:
        logger.warning('batch privacy late sweep could not reschedule error_type=%s', type(error).__name__)
        return False
    return True


def _park(event, now, cause) -> str:
    # Keep unresolved legacy proof off the due queue until history expires.
    expiry = _legacy_history_expiry(event, event.to_dict() or {})
    if not _reschedule(
        event,
        {
            'proof_unresolved_at': now,
            'proof_unresolved_cause': cause,
            'due_at': expiry if expiry is not None and expiry > now else firestore.DELETE_FIELD,
            'execute_at': firestore.DELETE_FIELD,
        },
    ):
        return 'changed'
    logger.warning('batch privacy late sweep proof unresolved cause=%s', cause)
    return 'proof_unresolved'


def _intent_failure(event, now, error, field):
    if str(error) == 'scope_history_ambiguous':
        # Deterministic: the same whole-minute history gives the same answer.
        return _park(event, now, str(error))
    attempts = _attempts((event.to_dict() or {}).get('permanent_attempts'))
    # Retrying cannot recover pre-epoch metadata; only the re-drive can.
    if attempts < _attempt_limit() and not isinstance(error, MigrationEpochError):
        return 'retry' if _reschedule(event, {'permanent_attempts': attempts, field: now + RETRY}) else 'changed'
    if str(error) in UNRESOLVED_CAUSES:
        return _park(event, now, str(error))
    if not _reschedule(
        event,
        {
            'permanent_attempts': attempts,
            'dead_lettered_at': now,
            'dead_letter_error': str(error),
            'due_at': firestore.DELETE_FIELD,
            'execute_at': firestore.DELETE_FIELD,
        },
    ):
        return 'changed'
    record_queue_rows('privacy_late_erasure', 'parked')
    POST_WINDOW_DEAD_LETTERS.labels(str(error)).inc()
    logger.error('batch privacy late sweep intent dead-lettered cause=%s', error)
    return 'dead_lettered'


def _step(client, event, now, counts, dead_heads_only=False) -> str:
    field = 'execute_at' if 'execute_at' in (event.to_dict() or {}) else 'due_at'
    try:
        outcome = _run(client, event, now, dead_heads_only=dead_heads_only)
    except legal_holds.LegalHoldActive:
        outcome = 'held' if _reschedule(event, {field: now + HOLD_RETRY}) else 'changed'
    except PermanentSweepError as error:
        outcome = _intent_failure(event, now, error, field)
    except Exception as error:
        logger.warning('batch privacy late sweep retry error_type=%s', type(error).__name__)
        try:
            _reschedule(event, {field: now + RETRY})
        except Exception:
            pass  # Another runner may already have moved or completed the row.
        outcome = 'retry'
    if outcome in ('retry', 'held', 'early', 'waiting_for_upload', 'waiting_for_head', 'changed'):
        record_queue_rows('privacy_late_erasure', 'noop')
    counts[outcome] = counts.get(outcome, 0) + 1
    POST_WINDOW_OUTCOMES.labels('execution' if field == 'execute_at' else 'proof', outcome).inc()
    return outcome


def _execute_reasons() -> frozenset[str] | None:
    """Release can restrict the first execution pass, e.g. to account_deleted (plus DEAD_HEADS)."""
    configured = {
        item.strip() for item in os.getenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS', '').split(',') if item.strip()
    }
    return frozenset(configured & (REASONS | {DEAD_HEADS})) if configured else None


def _dead_heads_only(data, reasons) -> bool:
    """A restricted pass with the dead-heads token runs a recording_policy intent only for its dead heads."""
    return (
        reasons is not None
        and DEAD_HEADS in reasons
        and 'recording_policy' not in reasons
        and data.get('reason') == 'recording_policy'
    )


def _execution_candidates(client, now, cap, reasons):
    """Due execution rows the reason restriction (or its dead-heads token) admits, oldest first."""
    size = max(cap, RESTRICTED_EXECUTE_SCAN) if reasons is not None else cap
    after = None
    for _ in range(RESTRICTED_EXECUTE_PAGES if reasons is not None else 1):
        page = due_jobs(now=now, limit=size, execution=True, firestore_client=client, after=after)
        for event in page:
            # Unrestricted, every row runs, so a malformed one still reaches its dead letter.
            data = event.to_dict() or {}
            if reasons is None or data.get('reason') in reasons or _dead_heads_only(data, reasons):
                yield event
        if len(page) < size:
            return
        after = page[-1]


def _execute(client, event, stop_at, steps, counts, dead_heads_only=False) -> None:
    steps[0] -= 1
    outcome = _step(client, event, _now(), counts, dead_heads_only)
    while outcome == 'progress' and steps[0] > 0 and _clock() < stop_at:
        # The intent re-schedules itself a few seconds out after each page;
        # continue it now, from its fresh snapshot, while the budget lasts.
        event = event.reference.get()
        if not event.exists or 'execute_at' not in (event.to_dict() or {}):
            return
        steps[0] -= 1
        outcome = _step(client, event, _now(), counts, dead_heads_only)


def _count(query) -> int:
    return query.count().get(timeout=5, retry=None)[0][0].value


def _age(now, value) -> float:
    return max(0.0, (now - value).total_seconds()) if isinstance(value, datetime) else 0.0


def late_sweep_backlog(*, now: datetime, firestore_client: Any = None) -> dict[str, float]:
    """Exact due counts and oldest ages for the SCA-6348 done check and alerts."""
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    queue = client.collection(COLLECTION)
    census: dict[str, float] = {}
    for stage, field in (('proof', 'due_at'), ('execution', 'execute_at')):
        due = queue.where(filter=firestore.FieldFilter(field, '<=', now))
        census[f'{stage}_due'] = _count(due)
        oldest = list(due.order_by(field).limit(1).stream(timeout=5, retry=None))
        census[f'{stage}_oldest_due_age_seconds'] = _age(now, (oldest[0].to_dict() or {}).get(field)) if oldest else 0.0
    census['unresolved_proofs'] = _count(
        queue.where(filter=firestore.FieldFilter('proof_unresolved_at', '>=', _EARLIEST))
    )
    # Deleted accounts are few; a bounded equality scan keeps this index-free.
    oldest_deleted = 0.0
    for row in (
        queue.where(filter=firestore.FieldFilter('reason', '==', 'account_deleted'))
        .limit(ACCOUNT_DELETED_SCAN)
        .stream(timeout=5, retry=None)
    ):
        data = row.to_dict() or {}
        if 'execute_at' in data or 'due_at' in data:
            # Receipt retries carry the policy Commit in changed_at; their own
            # create time is the retry's.
            committed = data.get('changed_at')
            if not isinstance(committed, datetime):
                committed = row.create_time
            oldest_deleted = max(oldest_deleted, _age(now, committed))
    census['account_deleted_oldest_age_seconds'] = oldest_deleted
    return census


def _publish_backlog(client, now) -> dict[str, float] | None:
    try:
        census = late_sweep_backlog(now=now, firestore_client=client)
    except (GoogleAPICallError, TimeoutError, IndexError, TypeError, ValueError, AttributeError) as error:
        logger.warning('batch privacy late sweep census unavailable error_type=%s', type(error).__name__)
        return None
    POST_WINDOW_PROOF_DUE.set(census['proof_due'])
    POST_WINDOW_EXECUTION_DUE.set(census['execution_due'])
    POST_WINDOW_PROOF_OLDEST_AGE.set(census['proof_oldest_due_age_seconds'])
    POST_WINDOW_EXECUTION_OLDEST_AGE.set(census['execution_oldest_due_age_seconds'])
    POST_WINDOW_ACCOUNT_DELETED_OLDEST_AGE.set(census['account_deleted_oldest_age_seconds'])
    POST_WINDOW_UNRESOLVED_PROOFS.set(census['unresolved_proofs'])
    POST_WINDOW_CENSUS_OBSERVED_AT.set(time.time())
    return census


def reconcile_batch_privacy_late_sweeps(
    limit: int | None = None,
    *,
    firestore_client: Any = None,
    proof_limit: int | None = None,
    budget_seconds: float | None = None,
    execute_budget_seconds: float | None = None,
) -> dict[str, int]:
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    client = rpc_deadline.bind_firestore_client(client)
    now = _now()
    counts: dict[str, int] = {}
    if limit is None:
        limit = _env_int('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_LIMIT', DEFAULT_EXECUTE_LIMIT, 1, 200)
    cap = max(1, min(limit, 200))
    if proof_limit is None:
        proof_limit = _env_int('BATCH_PRIVACY_LATE_SWEEP_PROOF_LIMIT', DEFAULT_PROOF_LIMIT, 1, 1000)
    if budget_seconds is None:
        budget_seconds = _env_int('BATCH_PRIVACY_LATE_SWEEP_PROOF_BUDGET_SECONDS', DEFAULT_PROOF_BUDGET_SECONDS, 1, 25)
    steps = [_env_int('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_STEPS', DEFAULT_EXECUTE_STEPS, 1, 100)]
    if execute_budget_seconds is None:
        execute_budget_seconds = _env_int(
            'BATCH_PRIVACY_LATE_SWEEP_EXECUTE_BUDGET_SECONDS', DEFAULT_EXECUTE_BUDGET_SECONDS, 1, 25
        )
    # Execution erases. It runs first, on its own intent cap and time budget,
    # so a proof backlog cannot starve it and certified work finishes within
    # the hour; the legal-hold fence still gates every destructive unit.
    stop_at = _clock() + execute_budget_seconds
    taken = 0
    # Rows outside the reason restriction use no execution slot.
    reasons = _execute_reasons()
    for event in _execution_candidates(client, now, cap, reasons):
        if taken >= cap or steps[0] <= 0 or _clock() >= stop_at:
            break
        taken += 1
        _execute(client, event, stop_at, steps, counts, _dead_heads_only(event.to_dict() or {}, reasons))
    # Proof is a few reads and one guarded write and erases nothing, so it
    # drains in volume: arrivals outpace a destructive-sized cap (SCA-6348).
    stop_at = _clock() + budget_seconds
    for event in due_jobs(now=now, limit=max(1, proof_limit), firestore_client=client):
        if _clock() >= stop_at:
            break
        if 'execute_at' in (event.to_dict() or {}):
            continue  # Execution work belongs to the pass above.
        _step(client, event, now, counts)
    census = _publish_backlog(client, now)
    if counts or (census and (census['proof_due'] or census['execution_due'])):
        logger.info('batch privacy late sweep tick counts=%s census=%s', counts, census)
    queue = client.collection(COLLECTION)
    observe_post_window_pending(queue, 'due_at', 'artifact_proof')
    observe_post_window_pending(queue, 'execute_at', 'artifact_execution')
    return counts


def resolve_unresolved_proofs(
    *,
    cause: str,
    decision: str,
    limit: int = 500,
    include_dead_letters: bool = False,
    dry_run: bool = True,
    firestore_client: Any = None,
) -> int:
    """Operator re-drive for intents whose commit-time scope history cannot settle.

    ``retry`` re-queues proof (useful after a transient history outage).
    ``erase`` certifies the obligation: execution then erases only receipts that
    were in flight at the change, under the legal-hold fence. With
    ``include_dead_letters`` it also re-drives rows dead-lettered with ``cause``
    before parking existed. Returns the number of rows (to be) re-driven.
    """
    if cause not in UNRESOLVED_CAUSES or decision not in ('retry', 'erase'):
        raise ValueError('unsupported re-drive')
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    queue = client.collection(COLLECTION)
    rows = list(queue.where(filter=firestore.FieldFilter('proof_unresolved_cause', '==', cause)).limit(limit).stream())
    if include_dead_letters:
        rows += list(queue.where(filter=firestore.FieldFilter('dead_letter_error', '==', cause)).limit(limit).stream())
    if dry_run:
        return len(rows)
    now = _now()
    cleared = {
        'proof_unresolved_at': firestore.DELETE_FIELD,
        'proof_unresolved_cause': firestore.DELETE_FIELD,
        'dead_lettered_at': firestore.DELETE_FIELD,
        'dead_letter_error': firestore.DELETE_FIELD,
        'permanent_attempts': firestore.DELETE_FIELD,
    }
    moved = 0
    for row in rows:
        if decision == 'erase':
            changes = {**cleared, 'scope_verified': True, 'scope_proof': 'operator', 'execute_at': now}
        elif (row.to_dict() or {}).get('scope_verified') is True:
            changes = {**cleared, 'execute_at': now}
        else:
            changes = {**cleared, 'due_at': now}
        moved += _reschedule(row, changes)
    return moved
