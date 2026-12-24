"""Register exactly one partial coordinator after a verified, fenced WAL retention."""

from datetime import datetime, timezone
import math

from google.cloud import firestore

from config.record_audio import record_identity
from database import mobile_late_metrics, record_retry_partial as fence
from utils.batch_pipeline import record_retry_spans as spans
from database._client import run_transactional
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import FirestoreTransaction
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.record_seal_worker import conversation_ref
from utils.batch_pipeline.record_orphan_repair import RegistrationReads, row_state
from utils.batch_pipeline.record_seal_nojob import registration
from utils.conversations.lifecycle import complete_retry_partial


def capture_digest(row):
    # The Firestore Commit hook mints a fresh Home invalidation id for our
    # producer claim after the transaction callback returns. It carries no
    # recording evidence. Bind every other field, including unknown fields.
    return row_state({k: v for k, v in row.items() if k != 'home_source_version'})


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
    upload_session=None
) -> fence.Candidate | None:
    return fence.prepare(
        store,
        uid=uid,
        cid=cid,
        session_id=session_id,
        source=source,
        device_id=device_id,
        content_id=content_id,
        upload_session=upload_session,
        audio_start=audio_start,
        audio_end=audio_end,
        digest=row_state,
        capture_digest=capture_digest,
    )


def _read(tx, candidate):
    return fence.read_authority(
        tx,
        candidate.uid,
        candidate.cid,
        candidate.session_id,
        candidate.source,
        candidate.device_id,
        candidate.content_id,
        expected=candidate,
    )


def _matches(candidate, row, session, now):
    return (
        candidate.lease_expires_at > now
        and session.get('record_retry_window') == {'start': candidate.started_at, 'end': candidate.finished_at}
        and capture_digest(row) == candidate.row_digest
        and row_state(session) == candidate.session_digest
    )


def check_authority(store, candidate) -> bool:
    def check(tx):
        result = _read(tx, candidate)
        return bool(
            result and result[-1] is None and _matches(candidate, result[0], result[1], datetime.now(timezone.utc))
        )

    try:
        return store.run(check)
    except BatchPrivacyBlocked:
        return False


def commit(
    store, candidate, *, audio_start: float, audio_end: float, proof_sha256: str, audio_spans: list[dict]
) -> bool:
    """Never ACK from this result. Only a later coverage proof can discharge phone custody."""
    if (
        not fence.valid_digest(proof_sha256)
        or not spans.valid_spans(audio_spans, audio_start, audio_end)
        or not all(type(x) in (int, float) and math.isfinite(x) for x in (audio_start, audio_end))
        or not candidate.started_at.timestamp() <= audio_start < audio_end <= candidate.finished_at.timestamp()
    ):
        return False
    started_at = datetime.fromtimestamp(audio_start, timezone.utc)
    finished_at = datetime.fromtimestamp(audio_end, timezone.utc)
    if not candidate.started_at <= started_at < finished_at <= candidate.finished_at:
        return False
    uid, cid = candidate.uid, candidate.cid
    content, segment = record_identity(uid, cid)
    receipt = {
        'version': 1,
        'proof_sha256': proof_sha256,
        'content_id': candidate.content_id,
        'privacy_generation': candidate.generation,
        'window_start': candidate.started_at,
        'window_end': candidate.finished_at,
        'audio_spans': audio_spans,
        'audio_start': audio_start,
        'audio_end': audio_end,
    }

    @firestore.transactional
    def register(raw):
        tx = FirestoreTransaction(store.client, store.namespace, raw)
        result = _read(tx, candidate)
        if not result:
            return False
        row, session, session_ref, generation, _, existing = result
        if existing is not None:
            return bool(
                row.get('status') == 'completed'
                and row.get('record_retry_partial') == receipt
                and existing.get('partial_coordinator') is True
                and existing.get('record_content_id') == content
                and existing.get('owner_id') == uid
                and existing.get('conversation_id') == cid
                and existing.get('privacy_generation') == generation
            )
        now = datetime.now(timezone.utc)
        if not _matches(candidate, row, session, now):
            return False
        revision = row.get('record_upload_revision', 0) + 1
        mark = {
            'version': 1,
            'reason': 'tail_lost_or_unproven',
            'finished_at': finished_at,
            'upload_revision': revision,
            'generation': 0,
            'applied_generation': 0,
            'finished_partial_at': now,
            'retry_proof_sha256': proof_sha256,
        }
        patch = {
            'started_at': started_at,
            'finished_at': finished_at,
            'recorded_start': started_at,
            'recorded_end': finished_at,
            'record_audio_closed': False,
            'record_audio_partial': mark,
            'record_upload_revision': revision,
            'record_retry_partial': receipt,
            'has_content': True,
            'server_batch_audio_received': True,
            'server_batch_audio_start': audio_start,
            'server_batch_audio_end': audio_end,
        }
        # Only a verified empty close can lack a row. Its fresh privacy walk and
        # absent-row read already participate in this registration transaction.
        reads = tx if candidate.late_reason == 'empty_closed' else RegistrationReads(tx, uid, cid)
        job = registration(reads, uid, cid, {**row, **patch}, server_flags=None)
        if (
            job['privacy_generation'] != generation
            or job.get('record_validated_byok')
            or job['policy'].get('provider_reason') == 'byok'
            or candidate.lease_expires_at <= datetime.now(timezone.utc)
        ):
            return False
        job.update(
            available_at=now.timestamp(),
            enqueued_at=now.timestamp(),
            partial_coordinator=True,
            partial_reason=mark['reason'],
        )
        if candidate.late_reason:
            from database.mobile_late_identity import reserve

            if not reserve(tx, uid, cid, candidate.session_id, candidate.content_id, candidate.late_files):
                return False
        tx.put('jobs', segment, job)
        tx.flush()
        ref = conversation_ref(store.client, job)
        session_patch: dict = {'lease_expires_at': now, 'updated_at': now}
        if candidate.late_reason:
            from config import mobile_late_upload

            if not mobile_late_upload.enabled():
                raise BatchPrivacyBlocked('late admission stopped')
            patch.update(server_batch_audio_closed=False, closed_batch_lease_review_at=None)
            session_patch.update(
                lifecycle_phase='completed',
                lifecycle_sequence=session['lifecycle_sequence'] + 1,
                listen_producer_token=row['listen_batch_producer']['token'],
                mobile_late_claim=None,
                mobile_late_upload=None,
            )
        complete_retry_partial(raw, ref, row, patch, now=now, create=candidate.late_reason == 'empty_closed')
        raw.update(session_ref, session_patch)
        return True

    try:
        with bump_conversation_epoch(uid, cid, writer=EpochWriter.TERMINAL_REPAIR):
            committed = run_transactional(store.client, register, transient=True)
        if committed and candidate.late_reason:
            mobile_late_metrics.observe('coordinator_registered')
        return committed
    except BatchPrivacyBlocked:
        return False
