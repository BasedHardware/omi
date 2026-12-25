"""Non-expiring, all-file WAL custody under the existing native record owner.

This protocol never enrolls a provider job. Per-file pending work and its wake
are committed with the bundle, and survive admission rollback and phone loss.
"""

import hashlib
import json
import re
import time
from datetime import datetime
from uuid import uuid4

from utils.conversations.fragment_visibility import is_completed_rule_discard
from utils.request_validation import parse_sync_filename_timestamp
from utils.sync.recording_session_target import TRAILING_AUDIO_SECONDS
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from google.cloud import firestore
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from prometheus_client import Counter
from config.account_cloud_sync import account_cloud_sync_setting
from config.record_wal_duplicate import (
    MAX_ORIGINALS,
    MERGE_TARGET_FIELD,
    DEVICE_ORIGINAL_FIELD,
    DEVICE_ORIGINAL_IDS_FIELD,
    ORIGINAL_FIELD,
    ORIGINAL_IDS_FIELD,
    PROJECTED_ORIGINAL_IDS_FIELD,
    RETAINED_DONORS_FIELD,
    SETTLED_FIELD,
)

from config.firestore_read_levers import lever_enabled
from config.record_audio import record_identity
from config.record_wal_storage import new_record_wal_route
from database.privacy_check_metrics import STATUS_SKIP
from database._client import run_transactional, get_data_plane_firestore_client
from database.batch_engine_pin import read_pin
from database.batch_pipeline_privacy import (
    assert_batch_write_allowed,
    BatchPrivacyBlocked,
    privacy_owner_key,
    read_batch_owner_snapshot,
)
from database.batch_pipeline_store import FirestoreTransaction
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, status_read_budget
from database import record_wal_capacity as capacity

SCHEMA = 'record_wal_handoff_v1'
VERSION = 1
JOB_PREFIX = 'bp_wh_'
BUNDLE_KIND = 'record_wal_bundle'
FILE_KIND = 'record_wal_file'
PENDING_REASON = 'source_alignment_pending'
SETTLED_REASON = 'source_alignment_settled'
ORIGINAL_ONLY = 'signed_rollover_original_v1'
FENCE_SECONDS = 600
FIRST_ACCEPTS = Counter(
    'omi_record_wal_handoff_first_accepts_total',
    'First acknowledged durable acceptances of an exact WAL bundle',
)


class HandoffConflict(RuntimeError):
    """Unresolved ownership or lost exact-request fence; keep the phone copy."""


class OriginalUnavailable(HandoffConflict):
    """No eligible conversation can expose this copy for playback."""


def identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def bundle_id(uid, cid, files):
    return JOB_PREFIX + identity([SCHEMA, uid, cid, files])


def file_identity(uid, cid, generation, entry):
    return identity([SCHEMA, uid, cid, generation, entry])


def intake_collection(client, namespace):
    # Existing admission receipt storage; only tagged WAL files own this index.
    return _ref(client, namespace, '_wal_schema').parent


def _ref(client, namespace, key):
    return FirestoreTransaction.intake_reference(client, namespace, key)


def _file_ref(client, namespace, file_id):
    return _ref(client, namespace, 'wal_file_' + file_id)


def check_owner_authority(
    client,
    tx,
    uid,
    cid,
    source,
    device,
    expected_generation=None,
    *,
    sampling_read_budget=None,
    allow_retained_merge=False,
    verify_upload_context=True,
):
    snapshots: dict = {}
    check = assert_batch_write_allowed
    options = {}
    if sampling_read_budget is not None:
        check = read_batch_owner_snapshot
        options['read_budget'] = sampling_read_budget
    generation = check(
        client,
        tx,
        uid,
        conversation_ids=(cid,),
        expected_generation=expected_generation,
        snapshots=snapshots,
        **options,
    )
    # SCA-9435: under bpp_owner_memo_enforce the owner memo (batch_pipeline_privacy)
    # certifies ids without walking their rows, so ``snapshots`` can come back empty
    # even for a certified (uid, cid). Phase 2 still needs the owner context, so we
    # read exactly the missing conversation/user document inside this transaction.
    # Deleted-conversation tombstones and privacy generation were already enforced by
    # the memo path; a stale row here would abort the transaction at commit.
    user = snapshots.get('user')
    conversations = snapshots.setdefault('conversations', {})
    row = conversations.get(cid)

    def read_row(ref):
        budget = status_read_budget.get()
        options = {'timeout': budget.timeout(10), 'retry': None} if budget is not None else {}
        return ref.get(transaction=tx, **options).to_dict() or {}

    if user is None:
        user = read_row(client.collection('users').document(uid))
        snapshots['user'] = user
    if row is None:
        row = read_row(client.collection('users').document(uid).collection('conversations').document(cid))
        conversations[cid] = row
    target_id = row.get(MERGE_TARGET_FIELD)
    successor = conversations.get(target_id)
    if successor is None and target_id:
        successor = read_row(client.collection('users').document(uid).collection('conversations').document(target_id))
        conversations[target_id] = successor
    if successor is None:
        successor = {}
    retained = (
        allow_retained_merge
        and row.get(SETTLED_FIELD) is True
        and row.get('deleted') is True
        and bool(target_id)
        and target_id == row.get('sync_merged_into')
        and successor.get('private_cloud_sync_enabled') is True
        and not successor.get('uses_custom_stt')
        and not successor.get('deleted')
        and not successor.get('sync_merged_into')
        and cid in (successor.get(RETAINED_DONORS_FIELD) or [])
    )
    if (
        not row
        or (row.get('deleted') or row.get('sync_merged_into'))
        and not retained
        or row.get('record_lane_owner') != 'batch_live_v1'
        or verify_upload_context
        and (row.get('source') != source or row.get('client_device_id') != device)
        or row.get('uses_custom_stt')
        or not row.get('private_cloud_sync_enabled')
        or not account_cloud_sync_setting(user)
    ):
        raise HandoffConflict('native owner context changed')
    return generation, user.get('data_protection_level', 'enhanced'), row


def has_receipts(uid, cid, *, firestore_client=None):
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    row = client.collection('users').document(uid).collection('conversations').document(cid).get().to_dict() or {}
    return bool(row.get('record_wal_handoff_present'))


def python_owns_recording(view, uid, content, content_id=None):
    """Per-recording WAL fence, re-read inside the writer's transaction.

    Python may write WAL custody for this recording when the owner is pinned to
    Python, or when no Go ``native_record`` fence (``engine == 'go'``) holds
    either of its content keys. A Go-pinned owner's Python-owned
    ``batch_live_v1`` recording still settles here. Go's ``_claim`` writes its
    fence on ``{uid}/{content}`` in a transaction that refuses a row with
    ``record_wal_handoff_present``, so both sides read what the other writes.
    """
    if read_pin(view.get('owners', privacy_owner_key(uid))).engine == 'python':
        return True
    keys = dict.fromkeys(key for key in (content, content_id) if key)
    return all(view.get('content', f'{uid}/{key}').get('engine') != 'go' for key in keys)


def _require_unsettled(row):
    if row.get(SETTLED_FIELD) is True:
        raise HandoffConflict('duplicate settlement owns the record')
    if row.get(ORIGINAL_FIELD):
        raise HandoffConflict('separate original owns the record')


def begin(client, namespace, uid, cid, files, source, device):
    """A scoped fence independent of RECORD_TOKEN_LEASE_MODE (including off)."""
    job_id = bundle_id(uid, cid, files)
    ref = _ref(client, namespace, job_id)
    token = uuid4().hex

    @track_queue_transaction(firestore.transactional)
    def acquire(tx):
        generation, protection, row = check_owner_authority(client, tx, uid, cid, source, device)
        previous = ref.get(transaction=tx).to_dict() or {}
        if previous and (previous.get('schema') != SCHEMA or previous.get('version') != VERSION):
            raise HandoffConflict('unsupported custody receipt schema')
        if previous and previous.get('privacy_generation') != generation:
            raise BatchPrivacyBlocked('privacy_generation_changed')
        if previous.get('state') == 'accepted':
            return previous
        _require_unsettled(row)
        file_rows = []
        new_files = []
        for entry in files:
            file_id = file_identity(uid, cid, generation, entry)
            prior = _file_ref(client, namespace, file_id).get(transaction=tx).to_dict() or {}
            # Existing reservations without a route already belong to the private bucket.
            # Rebundled files use the first reservation, independent of rollout changes.
            route = prior.get('archive_bucket') if prior else new_record_wal_route(uid)
            destination = {'archive_bucket': route} if route else {}
            file_rows.append({'file_id': file_id, **entry, 'receipt': prior.get('receipt'), **destination})
            if not prior:
                new_files.append((file_id, {**entry, **destination}))
        fence = {
            'schema': SCHEMA,
            'version': VERSION,
            'job_id': job_id,
            'kind': BUNDLE_KIND,
            'owner_id': uid,
            'owner_key': privacy_owner_key(uid),
            'conversation_id': cid,
            'source': source,
            'client_device_id': device,
            'privacy_generation': generation,
            'data_protection_level': protection,
            'base_upload_revision': int(row.get('record_upload_revision') or 0),
            'state': 'preparing',
            'fence_token': token,
            'fence_until': time.time() + FENCE_SECONDS,
            'files': file_rows,
        }
        # A fresh request may supersede an interrupted one. Only its exact token
        # may commit; concurrent writers share create-only media, never paid work.
        capacity.reserve(client, tx, uid, [entry for _, entry in new_files])
        for file_id, entry in new_files:
            tx.set(
                _file_ref(client, namespace, file_id),
                {
                    'schema': SCHEMA,
                    'version': VERSION,
                    'kind': capacity.RESERVATION_KIND,
                    'owner_id': uid,
                    'owner_key': privacy_owner_key(uid),
                    'conversation_id': cid,
                    'privacy_generation': generation,
                    'file_id': file_id,
                    'quota_bytes': entry['size'] + capacity.ENCRYPTION_OVERHEAD,
                    'wal_pending_since': time.time(),
                    **({'archive_bucket': entry['archive_bucket']} if entry.get('archive_bucket') else {}),
                },
            )
        tx.set(ref, fence)
        stage_queue_rows(tx, 'record_wal_handoff', 'in', len(new_files))
        return fence

    return run_transactional(client, acquire, transient=True)


def commit(client, namespace, fence, receipts, content_id=None):
    """CAS owner/privacy/fence; commit every original, work, wake and revision."""
    uid, cid, job_id = fence['owner_id'], fence['conversation_id'], fence['job_id']
    content, _ = record_identity(uid, cid)
    ref = _ref(client, namespace, job_id)

    @firestore.transactional
    def finish(tx):
        _, protection, row = check_owner_authority(
            client, tx, uid, cid, fence['source'], fence['client_device_id'], fence['privacy_generation']
        )
        if protection != fence['data_protection_level']:
            raise BatchPrivacyBlocked('data_protection_changed')
        if int(row.get('record_upload_revision') or 0) < fence['base_upload_revision']:
            raise HandoffConflict('record upload revision regressed')
        current = ref.get(transaction=tx).to_dict() or {}
        if current.get('state') == 'accepted':
            return current, False
        if not python_owns_recording(FirestoreTransaction(client, namespace, tx), uid, content, content_id):
            raise HandoffConflict('sync owner changed before WAL commit')
        _require_unsettled(row)
        if current.get('fence_token') != fence['fence_token'] or current.get('fence_until', 0) < time.time():
            raise HandoffConflict('exact request fence lost')
        if len(receipts) != len(fence['files']) or not receipts:
            raise HandoffConflict('all-file receipt required')
        entries = []
        for entry, receipt in zip(fence['files'], receipts):
            if (
                not receipt.get('generation')
                or not receipt.get('crc32c')
                or receipt.get('size') != entry['size']
                or receipt.get('sha256') != entry['sha256']
                or receipt.get('file_id') != entry['file_id']
                or receipt.get('name') != entry['name']
                or not receipt.get('stored_size')
            ):
                raise HandoffConflict('unverified original file')
            file_ref = _file_ref(client, namespace, entry['file_id'])
            prior = file_ref.get(transaction=tx).to_dict() or {}
            route = entry.get('archive_bucket')
            if route != prior.get('archive_bucket') or (
                route and not receipt['uri'].startswith(f'gs://{route}/record-wal/{uid}/{cid}/{entry["file_id"]}/')
            ):
                raise HandoffConflict('immutable WAL route conflict')
            if prior.get('receipt') and prior['receipt'] != receipt:
                raise HandoffConflict('immutable file receipt conflict')
            entries.append((entry, receipt, file_ref, prior))
        now = time.time()
        revision = int(row.get('record_upload_revision') or 0) + 1
        common = {
            'schema': SCHEMA,
            'version': VERSION,
            'owner_id': uid,
            'owner_key': privacy_owner_key(uid),
            'conversation_id': cid,
            'privacy_generation': fence['privacy_generation'],
        }
        # All reads above, all writes below (including on retries).
        for entry, receipt, file_ref, prior in entries:
            if prior.get('receipt'):
                continue  # A rebundled file keeps its one obligation and wake.
            file_id = entry['file_id']
            work = {
                **common,
                'file_id': file_id,
                'state': 'pending',
                'reason': PENDING_REASON,
                'created_at': now,
                'pending_since': now,
                'upload_revision': revision,
            }
            tx.set(
                file_ref,
                {
                    **common,
                    'kind': FILE_KIND,
                    'file_id': file_id,
                    'receipt': receipt,
                    'uri': receipt['uri'],
                    'obligation': work,
                    'outbox': work,
                    'wal_pending_since': prior.get('wal_pending_since', now),
                    **({'archive_bucket': entry['archive_bucket']} if entry.get('archive_bucket') else {}),
                    **({'quota_bytes': prior['quota_bytes']} if 'quota_bytes' in prior else {}),
                },
            )
        accepted = {
            **fence,
            'state': 'accepted',
            'accepted_at': now,
            'upload_revision': revision,
            'files': [{**entry, 'receipt': receipt} for entry, receipt, _, _ in entries],
        }
        accepted.pop('fence_token', None)
        accepted.pop('fence_until', None)
        tx.set(ref, accepted)
        conversation = client.collection('users').document(uid).collection('conversations').document(cid)
        tx.update(conversation, {'record_upload_revision': revision, 'record_wal_handoff_present': True})
        return accepted, True

    accepted, first_accept = run_transactional(client, finish, transient=True)
    if first_accept:
        FIRST_ACCEPTS.inc()
    return accepted


def check_fence(client, namespace, fence):
    @firestore.transactional
    def check(tx):
        _, protection, row = check_owner_authority(
            client,
            tx,
            fence['owner_id'],
            fence['conversation_id'],
            fence['source'],
            fence['client_device_id'],
            fence['privacy_generation'],
        )
        if protection != fence['data_protection_level']:
            raise BatchPrivacyBlocked('data_protection_changed')
        _require_unsettled(row)
        current = _ref(client, namespace, fence['job_id']).get(transaction=tx).to_dict() or {}
        if current.get('fence_token') != fence['fence_token'] or current.get('fence_until', 0) < time.time():
            raise HandoffConflict('exact request fence lost')

    return run_transactional(client, check)


def settle(client, namespace, uid, job_id, method):
    """Phase 2: settle every still-pending file of one accepted bundle.

    Runs only after phase 1 committed every exact original. Re-checks owner,
    privacy generation and upload context; a changed context keeps the files
    held. Releases each file's pending-capacity reservation and removes it from
    pending discovery (``wal_pending_since``). The originals stay retained.
    Idempotent: a settled bundle is returned unchanged.
    """
    ref = _ref(client, namespace, job_id)

    @track_queue_transaction(firestore.transactional)
    def run(tx):
        bundle = ref.get(transaction=tx).to_dict() or {}
        if bundle.get('owner_id') != uid or bundle.get('state') != 'accepted':
            raise HandoffConflict('settlement needs an accepted bundle')
        if bundle.get('schema') != SCHEMA or bundle.get('version') != VERSION:
            raise HandoffConflict('unsupported custody receipt schema')
        if bundle.get('settled_at'):
            return bundle
        _, protection, row = check_owner_authority(
            client,
            tx,
            uid,
            bundle['conversation_id'],
            bundle['source'],
            bundle['client_device_id'],
            bundle['privacy_generation'],
        )
        if protection != bundle['data_protection_level']:
            raise BatchPrivacyBlocked('data_protection_changed')
        _require_unsettled(row)
        rows = []
        for entry in bundle['files']:
            file_ref = _file_ref(client, namespace, entry['file_id'])
            data = file_ref.get(transaction=tx).to_dict() or {}
            if data.get('kind') != FILE_KIND or data.get('owner_id') != uid or not data.get('receipt'):
                raise HandoffConflict('settlement needs every committed original')
            rows.append((file_ref, data))
        pending = [
            (file_ref, data) for file_ref, data in rows if (data.get('obligation') or {}).get('state') == 'pending'
        ]
        charges = [data['quota_bytes'] for _, data in pending if 'quota_bytes' in data]
        ledgers = capacity.read_ledgers(client, tx, uid) if charges else None
        # All reads above, all writes below (including on retries).
        now = time.time()
        for file_ref, data in pending:
            kept = {k: v for k, v in data.items() if k not in {'outbox', 'wal_pending_since', 'quota_bytes'}}
            obligation = {**data['obligation'], 'state': 'settled', 'settled_at': now, 'settlement': method}
            tx.set(file_ref, {**kept, 'obligation': obligation})
            stage_queue_rows(tx, 'record_wal_handoff', 'done', accepted_at=data.get('wal_pending_since'))
        if ledgers is not None:
            capacity.write_release(tx, *ledgers, charges)
        settled = {**bundle, 'settled_at': now, 'settlement': method}
        tx.set(ref, settled)
        return settled

    return run_transactional(client, run, transient=True)


def abandon(client, namespace, fence):
    """Release this request's preparing fence and capacity reservation.

    Called by the handoff caller after ``commit`` raised ``HandoffConflict``:
    a Go fence landed between routing and commit, the upload revision
    regressed, or another writer superseded this exact-request fence. Only
    touches rows this request still owns. An ``accepted`` bundle or a
    reassigned fence leaves this a no-op (returns ``False``). On release the
    freshly uploaded objects can safely be deleted by the caller.
    """
    uid, job_id = fence['owner_id'], fence['job_id']
    ref = _ref(client, namespace, job_id)

    @track_queue_transaction(firestore.transactional)
    def run(tx):
        current = ref.get(transaction=tx).to_dict() or {}
        if current.get('state') == 'accepted':
            return False
        if not current or current.get('fence_token') != fence.get('fence_token'):
            return False
        file_rows = []
        for entry in fence['files']:
            file_ref = _file_ref(client, namespace, entry['file_id'])
            data = file_ref.get(transaction=tx).to_dict() or {}
            if data.get('kind') == FILE_KIND or data.get('receipt'):
                # A concurrent commit landed this file; keep the row and its
                # obligation intact.
                return False
            file_rows.append((file_ref, data))
        charges = [data['quota_bytes'] for _, data in file_rows if 'quota_bytes' in data]
        ledgers = capacity.read_ledgers(client, tx, uid) if charges else None
        # All reads above, all writes below (including on retries).
        if ledgers is not None:
            capacity.write_release(tx, *ledgers, charges)
        for file_ref, data in file_rows:
            if 'wal_pending_since' in data:
                stage_queue_rows(
                    tx,
                    'record_wal_handoff',
                    'done',
                    accepted_at=data.get('wal_pending_since'),
                    disposition='abandoned',
                )
            tx.delete(file_ref)
        tx.delete(ref)
        return True

    return run_transactional(client, run, transient=True)


def settled_result():
    # Same body as the covered 200 (``batch_coverage.covered_response``): no new
    # transcript, because the record already holds this audio's transcript.
    return {'new_memories': [], 'updated_memories': [], 'failed_segments': 0, 'total_segments': 0, 'errors': []}


def status(receipt):
    if receipt.get('settled_at'):
        return {
            'job_id': receipt['job_id'],
            'status': 'completed',
            'total_files': len(receipt['files']),
            'total_segments': 0,
            'processed_segments': 0,
            'successful_segments': 0,
            'failed_segments': 0,
            'result': settled_result(),
            'poll_after_ms': 0,
            'lane': 'backfill',
            'reason_code': 'original_stored' if receipt.get('settlement') == ORIGINAL_ONLY else SETTLED_REASON,
        }
    # Not yet settled: phase 2 settles at upload time when the record covers
    # every file; otherwise the originals stay held with a pending obligation.
    return {
        'job_id': receipt['job_id'],
        'status': 'processing',
        'total_files': len(receipt['files']),
        'total_segments': 0,
        'processed_segments': 0,
        'successful_segments': 0,
        'failed_segments': 0,
        'poll_after_ms': 300000,
        'lane': 'backfill',
        'reason_code': PENDING_REASON,
    }


def accepted_bundle(view, uid, cid, files, generation, revision, source, device):
    """Only a whole, previously committed manifest can answer a replay under a Go pin."""
    job = bundle_id(uid, cid, files)
    bundle = view.get('intakes', job)
    entries = bundle.get('files') or []
    if (
        bundle.get('state') != 'accepted'
        or bundle.get('kind') != BUNDLE_KIND
        or bundle.get('schema') != SCHEMA
        or bundle.get('version') != VERSION
        or bundle.get('job_id') != job
        or bundle.get('owner_id') != uid
        or bundle.get('conversation_id') != cid
        or bundle.get('source') != source
        or bundle.get('client_device_id') != device
        or bundle.get('privacy_generation') != generation
        or not 0 < bundle.get('upload_revision', 0) <= revision
        or len(entries) != len(files)
    ):
        return None
    for entry, original in zip(entries, files):
        file_id = file_identity(uid, cid, generation, original)
        receipt = entry.get('receipt') or {}
        if (
            entry.get('file_id') != file_id
            or receipt.get('file_id') != file_id
            or not receipt.get('generation')
            or not receipt.get('crc32c')
            or any(receipt.get(key) != original[key] for key in ('name', 'sha256', 'size'))
            or view.get('intakes', 'wal_file_' + file_id).get('receipt') != receipt
        ):
            return None
    return status(bundle)


def _bounds(row):
    bounds = [row.get(field) for field in ('started_at', 'finished_at')]
    if not all(isinstance(t, datetime) and t.utcoffset() is not None for t in bounds):
        return None
    return [t.timestamp() for t in bounds]


def original_in_target(first, target, entry):
    """Erasing the first recording does not sweep the later recording's archive."""
    before, own = _bounds(first), _bounds(target)
    if not before or not own or not original_after(first, entry):
        return False
    return before[1] <= own[0] <= entry['capture_start'] and (
        entry['capture_start'] + entry['sample_count'] / 16000 <= own[1]
    )


def original_after(first, entry):
    """Whether this file holds none of the first recording's audio."""
    before = _bounds(first)
    if not before or not isinstance(entry, dict):
        return False
    first_start, first_end = before
    capture = entry.get('capture_start')
    samples = entry.get('sample_count')
    # Receipt names repeat the capture time after the unique file ID.
    # The decoder reads the first clock and staging reads the last one.
    name = entry.get('name')
    if not isinstance(name, str) or (type(capture) is not int and type(capture) is not float):
        return False
    try:
        if parse_sync_filename_timestamp(name, enforce_window=False) != capture:
            return False
    except (ValueError, ArithmeticError):
        return False
    return (
        type(samples) is int
        and samples > 0
        and entry.get('sample_rate') == 16000
        and 0 < first_start <= first_end
        and first_end + TRAILING_AUDIO_SECONDS < capture
    )


def original_blocked(row):
    # Deleted intervals may remain on a recording whose other claims still need audio.
    return (
        is_pre_pairing_quarantined(row)
        or is_completed_rule_discard(row)
        or row.get('status') in ('failed', 'merging')
        or bool(row.get('merge_job_id'))
        or any(
            row.get(k)
            for k in (
                'deleted',
                'deleted_spans',
                'v3_backfill_deleted_copies',
                'is_locked',
                'discarded',
                'v3_audio_purge_pending',
                'record_audio_removal_pending',
                'v3_claims_transferred_to',
                'sync_merged_into',
                'dream_duplicate_of',
            )
        )
    )


def original_card(client, tx, uid, cid, row, generation):
    """Return the unique reciprocal, visible V3 claimant, or None for an ordinary row."""
    if original_blocked(row):
        raise OriginalUnavailable('original unavailable')
    if not row.get('recording'):
        if row.get('home_hidden') or row.get('v3_derived') or row.get('claims'):
            raise OriginalUnavailable('unsupported original target')
        return None
    claims = row.get('claims')
    if not isinstance(claims, list) or not claims or not all(isinstance(c, dict) for c in claims):
        raise OriginalUnavailable('no visible claim')
    card_id = claims[0].get('conversation_id')
    if (
        not isinstance(card_id, str)
        or not card_id
        or card_id == cid
        or '/' in card_id
        or any(c.get('conversation_id') != card_id for c in claims)
    ):
        raise OriginalUnavailable('ambiguous original claim')
    deadline = time.monotonic() + 3
    if poll_budget := status_read_budget.get():
        deadline = min(deadline, poll_budget.deadline)
    snapshots = {}
    read_batch_owner_snapshot(
        client,
        tx,
        uid,
        conversation_ids=(card_id,),
        expected_generation=generation,
        snapshots=snapshots,
        read_budget=ArtifactReadBudget(deadline, 0, 0),
    )
    card = snapshots['conversations'].get(card_id) or {}
    if (
        original_blocked(card)
        or card.get('id') != card_id
        or card.get('recording')
        or card.get('home_hidden')
        or card.get('v3_derived') is not True
        or card.get('status') != 'completed'
        or cid not in (card.get('v3_recording_ids') or [])
        or not any(piece.get('recording_id') == cid for piece in card.get('recording_pieces') or [])
    ):
        raise OriginalUnavailable('visible original binding unavailable')
    return card


def published_ids(row):
    if original_blocked(row) or row.get('recording') or row.get('home_hidden'):
        return []
    if row.get('v3_derived'):
        return original_ids(
            {ORIGINAL_FIELD: MAX_ORIGINALS, ORIGINAL_IDS_FIELD: row.get(PROJECTED_ORIGINAL_IDS_FIELD, [])}
        )
    return original_ids(row)


def original_ids(row, field=ORIGINAL_IDS_FIELD):
    """Only list accepted handles. The count also covers in-flight reservations."""
    ids = row.get(field, [])
    count = row.get(DEVICE_ORIGINAL_FIELD if field == DEVICE_ORIGINAL_IDS_FIELD else ORIGINAL_FIELD, 0)
    if (
        type(count) is not int
        or not isinstance(ids, list)
        or not 0 <= len(ids) <= count <= MAX_ORIGINALS
        or not all(isinstance(key, str) and re.fullmatch(rf'{JOB_PREFIX}[0-9a-f]{{64}}', key) for key in ids)
        or len(set(ids)) != len(ids)
    ):
        raise HandoffConflict('invalid original index')
    return ids


def read_status(client, namespace, uid, job_id, *, poll: bool = False, read_only=None):
    result = _read_verified(client, namespace, uid, job_id, poll=poll, playback_cid=None, read_only=read_only)
    return result if isinstance(result, dict) else None


def read_original_audio(client, namespace, uid, cid, job_id) -> bytes | None:
    """Only an owner's separate accepted original may supply playback bytes."""
    if not cid:
        return None
    result = _read_verified(client, namespace, uid, job_id, poll=False, playback_cid=cid)
    return result if isinstance(result, bytes) else None


def _read_verified(client, namespace, uid, job_id, *, poll, playback_cid, read_only=None):
    def read(view):
        tx = view.transaction
        receipt = view.get('intakes', job_id)
        if receipt.get('owner_id') != uid or receipt.get('state') != 'accepted':
            return None
        if playback_cid is not None and (
            receipt.get('original_card_id') != playback_cid or receipt.get('schema') != ORIGINAL_ONLY
        ):
            return None
        if receipt.get('version') != VERSION:
            raise HandoffConflict('unsupported custody receipt version')
        if ORIGINAL_ONLY in (receipt.get('schema'), receipt.get('purpose'), receipt.get('settlement')):
            entries = receipt.get('files')
            if (
                not all(receipt.get(k) == ORIGINAL_ONLY for k in ('schema', 'purpose', 'settlement'))
                or receipt.get('kind') != FILE_KIND
                or receipt.get('job_id') != job_id
                or not receipt.get('settled_at')
                or not receipt.get('receipt')
                or not isinstance(entries, list)
                or len(entries) != 1
            ):
                raise HandoffConflict('incomplete retained original')
            key = identity([ORIGINAL_ONLY, uid, receipt['conversation_id'], receipt['privacy_generation'], entries[0]])
            if receipt.get('file_id') != key or job_id != JOB_PREFIX + key:
                raise HandoffConflict('retained original identity changed')
            recordings = []
            for cid in (receipt['first_conversation_id'], receipt['conversation_id']):
                _, protection, row = check_owner_authority(
                    client,
                    tx,
                    uid,
                    cid,
                    receipt['source'],
                    receipt['client_device_id'],
                    receipt['privacy_generation'],
                    sampling_read_budget=view.read_budget,
                )
                if protection != receipt['data_protection_level'] or original_blocked(row):
                    raise HandoffConflict('original no longer available')
                recordings.append(row)
            first, row = recordings
            if playback_cid is None and not original_in_target(first, row, entries[0]):
                raise HandoffConflict('original recording interval ambiguous')
            card = original_card(client, tx, uid, receipt['conversation_id'], row, receipt['privacy_generation'])
            if receipt.get('original_card_id') != (card or row).get('id') or job_id not in published_ids(card or row):
                raise HandoffConflict('original no longer discoverable')
            binding = row.get('external_data') or {}
            if (
                job_id not in original_ids(row)
                or binding.get('recording_session_id') != receipt.get('recording_session_id')
                or binding.get('recording_origin_id') != receipt.get('recording_origin_id')
                or row.get('record_upload_revision') != receipt.get('upload_revision')
            ):
                raise HandoffConflict('original custody removed')
            return receipt
        elif receipt.get('schema') != SCHEMA:
            raise HandoffConflict('unsupported custody receipt schema')
        elif poll and lever_enabled('bpp_status_skip', uid):
            STATUS_SKIP.labels('wal_receipt').inc()
        else:
            assert_batch_write_allowed(
                client,
                tx,
                uid,
                conversation_ids=(receipt['conversation_id'],),
                expected_generation=receipt['privacy_generation'],
                read_budget=view.read_budget,
                allow_token_mint=view.read_budget is None,
            )
        return status(receipt)

    @firestore.transactional
    def unbounded(tx):
        return read(FirestoreTransaction(client, namespace, tx))

    def fetch():
        # Both authority reads around original verification share the poll deadline.
        return read_only(read) if read_only is not None else run_transactional(client, unbounded)

    result = fetch()
    if not result or result.get('schema') != ORIGINAL_ONLY:
        return result
    from utils.other.record_wal_readback import retained_pcm

    try:
        pcm = retained_pcm(result)
    except Exception as error:
        raise HandoffConflict('retained original verification failed') from error
    if fetch() != result:
        raise HandoffConflict('retained original authority changed during verification')
    return pcm if playback_cid is not None else status(result)
