"""Read-only: how much of an upload refused only for its device id does the server already hold? (SCA-9435)

A phone's device id can change on an app re-sign or OS update, and its older recordings are then refused.
This compares those files with the target's committed audio by exact packet hash and counts the answer.
Even a full match changes nothing: the caller still answers 409 and the phone keeps its copy, because a
shared platform cannot prove it is the same phone. It writes no audio, record or job; one Redis marker
keeps a retried file from being compared, and counted, again within the coverage memo's lifetime.
"""

import asyncio
import hashlib
import json
import logging
import threading
import time

from prometheus_client import Counter

from config.batch_pipeline_record_wal_handoff import device_shadow_enabled
from config.record_audio import record_identity
from database.batch_pipeline_privacy import BatchPrivacyBlocked, read_batch_owner_snapshot
from database.sync_record_wait_cache import cached_coverage_wait, remember_coverage_wait
from utils.batch_pipeline import record_wal_packet_diff as packets
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.record_wal_rollover import lifecycle_blocked
from utils.executors import db_executor, run_blocking, sync_executor

logger = logging.getLogger(__name__)

# The packet verdict's own words, except the three answers this exists to count.
_ANSWERS = {'matched': 'full', 'partial': 'partial', 'unmatched': 'none'}
# Says nothing about these bytes, so the next retry compares them again. A failed check waits out the memo:
# most fail the same way on every retry.
_RETRY = (packets.RETRYABLE - {'check_failed'}) | {'authority_refused', 'skip_not_ready'}

results = Counter(
    'omi_record_wal_handoff_device_shadow_total',
    'Expired uploads refused only for their device id: exact packets the record already holds (full, partial, none), '
    'or why that is unknown. session: the recording id names this conversation (bound) or an earlier one (rollover)',
    ['result', 'session'],
)
audio_seconds = Counter(
    'omi_record_wal_handoff_device_shadow_audio_seconds_total',
    'Audio seconds in those compared uploads that the record holds (matched) or lacks (unmatched)',
    ['outcome'],
)
for _result in _ANSWERS.values():
    for _session in ('bound', 'rollover'):
        results.labels(_result, _session)

# This upload was already counted within the memo's lifetime.
REPEAT = 'repeat'

# Separate from the packet diff's slot: this must never make a real upload's proof answer busy.
_slot = threading.BoundedSemaphore(1)


def same_platform(stored, sent) -> bool:
    """Both ids are ``{platform}_{hash}`` with one platform. A filter, never proof of one phone."""
    if not isinstance(stored, str) or not isinstance(sent, str) or stored == sent:
        return False
    platform, separator, _ = stored.partition('_')
    return bool(platform and separator) and sent.startswith(platform + '_')


def origin(view, uid, cid, source, device, session_id, *, other_session=False):
    """``(skip reason, session kind, session, authority, generation)``: is the device id the only mismatch?

    ``other_session`` also takes an id the recording was not started with, if the server bound it to this recording.
    """
    authority: dict = {}
    generation = read_batch_owner_snapshot(
        view.client,
        view.transaction,
        uid,
        conversation_ids=(cid,),
        expected_generation=None,
        snapshots=authority,
        read_budget=view.read_budget,
    )
    row = authority['conversations'][cid]
    stored = row.get('client_device_id')
    if row.get('source') != source or not same_platform(stored, device):
        return 'skip_platform', '-', {}, authority, generation
    external = row.get('external_data')
    stored_session = external.get('recording_origin_id') if isinstance(external, dict) else None
    if not session_id or not stored_session or (stored_session != session_id and not other_session):
        return 'skip_origin', '-', {}, authority, generation
    ref = view.client.collection('users').document(uid).collection('recording_sessions').document(session_id)
    binding = ref.get(transaction=view.transaction, timeout=view.read_budget.timeout(2), retry=None).to_dict() or {}
    if (
        binding.get('uid') != uid
        or binding.get('recording_session_id') != session_id
        or (stored_session != session_id and binding.get('conversation_id') != cid)
    ):
        return 'skip_origin', '-', {}, authority, generation
    session = 'bound' if binding.get('conversation_id') == cid else 'rollover'
    if lifecycle_blocked(row) or row.get('private_cloud_sync_enabled') is not True:
        return 'skip_lifecycle', session, binding, authority, generation
    return None, session, binding, authority, generation


def _authorize(view, uid, cid, source, device, session_id):
    """``(skip reason, session kind, comparison inputs)`` from one snapshot of the complete rows."""
    skipped, session, _, authority, generation = origin(view, uid, cid, source, device, session_id)
    if skipped:
        return skipped, session, None
    row = authority['conversations'][cid]
    stored = row['client_device_id']
    intake = view.get('intakes', 'bp_' + record_identity(uid, cid)[0])
    jobs = [view.get('jobs', segment) for segment in intake.get('segment_ids') or []]
    if (
        row.get('record_audio_closed') is not True
        or any(row.get(key) for key in ('record_audio_partial', 'record_upload_failed', 'record_wal_handoff_present'))
        or not jobs
        or any(job.get('state') != 'committed' or job.get('privacy_generation') != generation for job in jobs)
    ):
        return 'skip_not_ready', session, None
    return None, session, (stored, jobs, packets.current_attestation(intake, row), bool(intake.get('coalesce_group')))


def _compare(store, uid, cid, paths, source, device, session_id, artifacts, deadline):
    """``(result, session kind, packet verdict)``. Never raises."""
    session = '-'
    budget = ArtifactReadBudget(deadline, packets.MAX_MANIFEST_TOTAL, packets.MAX_OBJECTS)
    try:
        skipped, session, inputs = store.run_read_only(
            lambda view: _authorize(view, uid, cid, source, device, session_id), deadline=budget.deadline
        )
        if inputs is None:
            return skipped, session, None
        stored, jobs, attestation, coalesced = inputs
        # Read as the record's own device: every other authority check in the verdict still applies.
        verdict = packets.verdict(
            paths,
            uid,
            cid,
            source,
            stored,
            store,
            budget,
            attestation=attestation,
            jobs=jobs,
            artifacts=artifacts,
            coalesced=coalesced,
        )
        return _ANSWERS.get(verdict.state, verdict.state), session, verdict
    except BatchPrivacyBlocked:
        return 'skip_privacy', session, None
    except ArtifactReadLimit:
        return 'timed_out', session, None
    except Exception as error:
        logger.info('event=record_wal_device_shadow outcome=check_failed exception_type=%s', type(error).__name__)
        return 'check_failed', session, None


async def observe(**upload) -> str | None:
    """Count one refused upload. Never raises, and the caller's answer never depends on the result.

    The refusal waits at most ``DEADLINE_SECONDS`` in all, including time spent queued for a worker or on Redis.
    """
    if not device_shadow_enabled():
        return None
    seconds = packets.DEADLINE_SECONDS
    try:
        async with asyncio.timeout(seconds):
            return await _observe(deadline=time.monotonic() + seconds, **upload)
    except TimeoutError:
        results.labels('timed_out', '-').inc()
        return 'timed_out'
    except Exception as error:
        logger.info('event=record_wal_device_shadow outcome=not_run exception_type=%s', type(error).__name__)
        results.labels('check_failed', '-').inc()
        return 'check_failed'


async def _observe(*, store, uid, cid, content_id, paths, source, device, session_id, artifacts, deadline):
    scope = json.dumps([uid, cid, content_id, device, session_id])
    key = 'device_shadow_v1:' + hashlib.sha256(scope.encode()).hexdigest()
    if await run_blocking(db_executor, cached_coverage_wait, key):
        return REPEAT
    if not _slot.acquire(blocking=False):
        results.labels('skipped_busy', '-').inc()
        return 'skipped_busy'
    task = asyncio.ensure_future(
        run_blocking(sync_executor, _compare, store, uid, cid, paths, source, device, session_id, artifacts, deadline)
    )
    # A cancelled or timed-out request must not free the slot while its thread still reads.
    task.add_done_callback(lambda _: _slot.release())
    result, session, verdict = await asyncio.shield(task)
    if result not in _RETRY:
        # Before the count: a timeout here must not count one upload twice.
        await run_blocking(db_executor, remember_coverage_wait, key)
    results.labels(result, session).inc()
    matched = unmatched = 0.0
    if verdict is not None and result in _ANSWERS.values():
        matched, unmatched = verdict.matched_seconds, verdict.unmatched_seconds
        audio_seconds.labels('matched').inc(matched)
        audio_seconds.labels('unmatched').inc(unmatched)
    logger.info(
        'event=record_wal_device_shadow result=%s session=%s record=%s matched_seconds=%.1f unmatched_seconds=%.1f',
        result,
        session,
        record_identity(uid, cid)[0][:16],
        matched,
        unmatched,
    )
    return result
