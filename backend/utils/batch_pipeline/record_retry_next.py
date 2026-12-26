"""Append to a verified retry partial without reopening the original recording.

Only the existing coordinator may project the new inventory. Its page cursor and
sample coverage remain authoritative even after 24-hour poll retirement.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from uuid import uuid4

from google.cloud import firestore

from config import listen_reconnect, record_partial
from config.record_audio import record_identity
from database._client import run_transactional
from database.batch_pipeline_store import FirestoreTransaction
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.record_seal_worker import conversation_ref
from database import record_retry_partial as fence
from utils.batch_pipeline import record_retry_spans as spans
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.batch_pipeline.record_orphan_repair import row_state
from utils.batch_pipeline.record_partial import page_content
from utils.batch_pipeline.record_partial_audio import RATE, digest, union


@dataclass(frozen=True, repr=False)
class Candidate(fence.Candidate):
    nonce: str
    coordinator_digest: str
    audio_start: float
    audio_end: float


def _committed(tx, job, run):
    """Only accept a complete, bounded one-page plan. A completed ledger alone is insufficient."""
    count = run.get('units')
    if (
        run.get('complete') is not True
        or run.get('page') != 1
        or type(count) is not int
        or not 1 <= count <= record_partial.PAGE_UNITS
        or not fence.valid_digest(run.get('fingerprint'))
        or not fence.valid_digest(run.get('plan_digest'))
    ):
        return False
    uid, cid = job['owner_id'], job['conversation_id']
    content = page_content({**run, 'page': 0})
    key = 'bp_' + content
    ledger = tx.get('content', f'{uid}/{content}')
    intake = tx.get('intakes', key)
    ids = [digest([content, i]) for i in range(count)]
    if (
        ledger.get('status') != 'completed'
        or ledger.get('job_id') != key
        or ledger.get('dispatch_protocol') != 'batch_v1'
        or intake.get('owner_id') != uid
        or intake.get('conversation_id') != cid
        or intake.get('content_id') != content
        or intake.get('record_partial_parent') != job['segment_id']
        or intake.get('record_partial_generation') != run['generation']
        or intake.get('record_partial_page') != 0
        or intake.get('record_partial_content') != content
        or intake.get('segment_ids') != ids
    ):
        return False
    for segment in ids:
        unit = tx.get('jobs', segment)
        binding = unit.get('projection_binding') or {}
        if (
            unit.get('segment_id') != segment
            or unit.get('state') != 'committed'
            or unit.get('owner_id') != uid
            or unit.get('conversation_id') != cid
            or unit.get('privacy_generation') != job['privacy_generation']
            or unit.get('audio_erased_at')
            or binding.get('owner_id') != uid
            or binding.get('target_conversation_id') != cid
            or binding.get('content_id') != content
            or binding.get('job_id') != key
            or binding.get('privacy_generation') != job['privacy_generation']
            or binding.get('native_record') is not True
            or binding.get('record_origin') is not True
            or binding.get('private_cloud_sync_enabled') is not True
            or binding.get('data_protection_level') != 'enhanced'
            or any(
                binding.get(k) != job['record_snapshot'][k] for k in ('source', 'client_device_id', 'client_platform')
            )
            or binding.get('partial_record') is not True
            or list(binding.get('segment_ids') or ()) != ids
        ):
            return False
    return True


def _frames(start, end):
    if not all(type(v) in (int, float) and 0 < v < 1e11 and math.isfinite(v) for v in (start, end)):
        return None
    left = round(start * RATE)
    right = left + round((end - start) * RATE)
    return (left, right) if left < right else None


def _bound_window(row, job, producer, receipt, now):
    start, end = receipt.get('window_start'), receipt.get('window_end')
    actual = row.get('server_batch_audio_start'), row.get('server_batch_audio_end')
    snapshot = job.get('record_snapshot') or {}
    return (
        fence.aware(start)
        and fence.aware(end)
        and producer.get('retry_window_start') == start
        and producer.get('retry_window_end') == end
        and now - timedelta(days=29) < start <= row['started_at'] < row['finished_at'] <= end <= now
        and row.get('clock') in (None, 'legacy', 'live_capture')
        and row.get('capture_time_trust') != 'untrusted'
        and not row.get('audio_timeline')
        and row.get('recorded_start') == snapshot.get('started_at') == row['started_at']
        and row.get('recorded_end') == snapshot.get('finished_at') == row['finished_at']
        and snapshot.get('id') == row.get('id')
        and snapshot.get('source') == row.get('source')
        and snapshot.get('client_device_id') == row.get('client_device_id')
        and snapshot.get('client_platform') == row.get('client_platform')
        and snapshot.get('data_protection_level') == 'enhanced'
        and _frames(*actual) is not None
        and datetime.fromtimestamp(actual[0], timezone.utc) == row['started_at']
        and datetime.fromtimestamp(actual[1], timezone.utc) == row['finished_at']
    )


def _eligible(tx, current, uid, cid, content_id, now):
    row, session, _, generation, _, job = current
    content, parent = record_identity(uid, cid)
    mark = row.get('record_audio_partial')
    receipt = row.get('record_retry_partial')
    if not job or not isinstance(receipt, dict) or not record_partial.partial_barrier(row):
        return False
    proof = receipt.get('proof_sha256')
    producer = listen_reconnect.producer(row)
    run = job.get('partial_run') or {}
    previous = job.get('record_retry_last') or {}
    sequence = run.get('generation')
    if (
        row.get('status') != 'completed'
        or row.get('record_lane_owner') != 'batch_live_v1'
        or row.get('server_batch_audio_received') is not True
        or row.get('record_upload_pending')
        or producer.get('phase') != 'ended'
        or not all(
            fence.aware(x) and x <= now for x in (session.get('lease_expires_at'), producer.get('lease_expires_at'))
        )
        or not all(fence.aware(row.get(key)) for key in ('started_at', 'finished_at'))
        or not _bound_window(row, job, producer, receipt, now)
        or session.get('record_retry_window') != {'start': receipt['window_start'], 'end': receipt['window_end']}
        or not fence.aware(producer.get('boundary_at'))
        or producer['boundary_at'] < receipt['window_end']
        or type(row.get('record_upload_revision')) is not int
        or row['record_upload_revision'] <= 0
        or type(receipt.get('version')) is not int
        or receipt.get('version') != 1
        or type(receipt.get('privacy_generation')) is not int
        or receipt.get('privacy_generation') != generation
        or not fence.valid_digest(proof)
        or not fence.valid_digest(receipt.get('content_id'))
        or content_id in (receipt['content_id'], previous.get('content_id'))
        or mark.get('reason') != 'tail_lost_or_unproven'
        # Aged repair reconstructs the generic mark, dropping extension fields.
        or mark.get('retry_proof_sha256', proof) != proof
        or job.get('owner_id') != uid
        or job.get('conversation_id') != cid
        or job.get('record_content_id') != content
        or job.get('segment_id') != parent
        or job.get('privacy_generation') != generation
        or job.get('partial_coordinator') is not True
        or job.get('state') not in ('record_pending', 'partial_retired')
        or job.get('record_validated_byok')
        or not job.get('policy')
        or job['policy'].get('provider_reason') == 'byok'
        or type(sequence) is not int
        or sequence <= 0
        or mark.get('generation') != sequence
        or mark.get('applied_generation') != sequence
        or (previous and (type(previous.get('generation')) is not int or sequence <= previous['generation']))
    ):
        return False
    coverage = run.get('coverage')
    if not isinstance(coverage, list) or not coverage or len(coverage) > record_partial.MAX_SOURCES:
        return False
    try:
        if union(coverage) != coverage:
            return False
    except (ValueError, KeyError, TypeError):
        return False
    for claim in (receipt, previous) if previous else (receipt,):
        span = _frames(claim.get('audio_start'), claim.get('audio_end'))
        if not fence.valid_digest(claim.get('proof_sha256')) or not fence.valid_digest(claim.get('content_id')):
            return False
        if not span or not spans.proven(claim, coverage, receipt['audio_start']):
            return False
    return _committed(tx, job, run)


def _fits(row, coverage, audio_start, audio_end):
    # Moving the origin shifts already-projected speech. Reject all overlap,
    # including re-bundled older uploads, before changing the coordinator.
    receipt = row['record_retry_partial']
    span = _frames(audio_start, audio_end)
    if not span or not (
        receipt['window_start'].timestamp()
        <= row['server_batch_audio_start']
        <= audio_start
        < audio_end
        <= receipt['window_end'].timestamp()
    ):
        return False
    origin = receipt['audio_start']
    left = spans.frame_start(audio_start, origin)
    right = spans.frame_start(audio_end, origin)
    return not any(r['start'] < right and left < r['end'] for r in coverage)


def prepare(
    store,
    *,
    uid,
    cid,
    session_id,
    source,
    device_id,
    content_id,
    audio_start: float,
    audio_end: float,
    upload_session=None,
):
    if (
        upload_session is not None
        or source not in ('phone', 'omi')
        or not all(fence.valid_id(v) for v in (uid, cid, session_id, device_id))
        or not fence.valid_digest(content_id)
    ):
        return None
    nonce = uuid4().hex

    def reserve(tx):
        current = fence.read_authority(tx, uid, cid, session_id, source, device_id, content_id, subsequent=True)
        now = datetime.now(timezone.utc)
        if not current or not _eligible(tx, current, uid, cid, content_id, now):
            return None
        row, session, _, generation, pin, job = current
        run = job['partial_run']
        if not _fits(row, run['coverage'], audio_start, audio_end):
            return None
        if 'retry_nonce' in run and not (
            type(run.get('retry_expires_at')) in (int, float) and run['retry_expires_at'] <= now.timestamp()
        ):
            return None
        expiry = datetime.now(timezone.utc) + timedelta(seconds=listen_reconnect.LEASE_SECONDS)
        # Fences an old inventory CAS, including an hourly poll already listing objects.
        job['partial_run'] = {
            **run,
            'retry_nonce': nonce,
            'retry_expires_at': expiry.timestamp(),
            'next_inventory_at': expiry.timestamp(),
        }
        tx.put('jobs', job['segment_id'], job)
        receipt = row['record_retry_partial']
        return Candidate(
            uid,
            cid,
            session_id,
            source,
            device_id,
            content_id,
            receipt['window_start'],
            receipt['window_end'],
            generation,
            row['data_protection_level'],
            pin,
            expiry,
            row_state(row),
            row_state(session),
            {
                **{
                    k: row[k]
                    for k in (
                        'record_lane_owner',
                        'record_retry_partial',
                        'record_audio_partial',
                        'record_upload_revision',
                        'data_protection_level',
                        'private_cloud_sync_enabled',
                    )
                },
                'id': cid,
                'record_retry_coverage': run['coverage'],
                'started_at': receipt['window_start'],
                'finished_at': receipt['window_end'],
                'record_retry_current_start': row['started_at'],
                'record_retry_current_end': row['finished_at'],
                'privacy_generation': generation,
            },
            nonce,
            row_state(job),
            audio_start,
            audio_end,
        )

    try:
        return store.run(reserve)
    except BatchPrivacyBlocked:
        return None


def _check(tx, candidate, proof=None):
    c = candidate
    current = fence.read_authority(
        tx, c.uid, c.cid, c.session_id, c.source, c.device_id, c.content_id, expected=c, subsequent=True
    )
    now = datetime.now(timezone.utc)
    if not current or not _eligible(tx, current, c.uid, c.cid, c.content_id, now):
        return False
    row, session, _, _, _, job = current
    run = job['partial_run']
    if (
        run.get('retry_nonce') != c.nonce
        or row_state(job) != c.coordinator_digest
        or row_state(row) != c.row_digest
        or row_state(session) != c.session_digest
        or run['coverage'] != c.row.get('record_retry_coverage')
        or c.lease_expires_at <= datetime.now(timezone.utc)
    ):
        return False
    if proof is None:
        return True
    if not _fits(row, run['coverage'], proof['audio_start'], proof['audio_end']):
        return False
    if proof['proof_sha256'] in (
        row['record_retry_partial']['proof_sha256'],
        (job.get('record_retry_last') or {}).get('proof_sha256'),
    ):
        return False
    job['record_retry_last'] = {**proof, 'content_id': c.content_id, 'generation': run['generation']}
    # Leave the fingerprint and complete bit intact. Only a new inventory can
    # cause drain_partial to create the next plan, subtracting prior coverage.
    if not record_partial.minutes_unbroken(run.get('minutes'), now.timestamp()):
        run.pop('minutes', None)
    run.pop('retry_nonce')
    run.pop('retry_expires_at')
    run.pop('retired_at', None)
    run['next_inventory_at'] = now.timestamp()
    job.update(state='record_pending', available_at=now.timestamp())
    patch = {}
    if proof['audio_end'] > row['server_batch_audio_end']:
        end = datetime.fromtimestamp(proof['audio_end'], timezone.utc)
        job['record_snapshot']['finished_at'] = end
        patch = {
            'finished_at': end,
            'recorded_end': end,
            'server_batch_audio_end': proof['audio_end'],
            'record_audio_partial': {**row['record_audio_partial'], 'finished_at': end},
        }
    tx.put('jobs', job['segment_id'], job)
    tx.flush()
    if patch:
        tx.transaction.update(conversation_ref(tx.client, job), patch)
    return True


def check_authority(store, candidate) -> bool:
    try:
        return store.run(lambda tx: _check(tx, candidate))
    except BatchPrivacyBlocked:
        return False


def commit(
    store, candidate, *, audio_start: float, audio_end: float, proof_sha256: str, audio_spans: list[dict]
) -> bool:
    """Wake the same coordinator only. Success is not a phone acknowledgement."""
    span = _frames(audio_start, audio_end)
    if (
        not span
        or not spans.valid_spans(audio_spans, audio_start, audio_end)
        or not fence.valid_digest(proof_sha256)
        or audio_start != candidate.audio_start
        or audio_end != candidate.audio_end
    ):
        return False
    proof = dict(audio_spans=audio_spans, audio_start=audio_start, audio_end=audio_end, proof_sha256=proof_sha256)

    @firestore.transactional
    def wake(raw):
        return _check(FirestoreTransaction(store.client, store.namespace, raw), candidate, proof)

    try:
        with bump_conversation_epoch(candidate.uid, candidate.cid, writer=EpochWriter.TERMINAL_REPAIR):
            return run_transactional(store.client, wake, transient=True)
    except BatchPrivacyBlocked:
        return False
