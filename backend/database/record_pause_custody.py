"""Capture-level evidence for retired Listen sockets. Never authorizes a route.

The conversation survives receiver replacement. Its first seal and the first
terminal receipt on record_identity's unit zero survive retries and reseals.
Only committed transitions may increment counters. Missing observations hold
the gate until exposure, seal and receipt totals reconcile.
"""

import asyncio
import os

from prometheus_client import Counter

from config.record_audio import record_identity
from utils.observability.reasons import BackgroundSttCustodyOutcome, ReasonFamily, reason_label

EXPOSED = 'record_background_stt_exposed'
SEALED = 'record_background_stt_sealed'
LATE = 'record_background_stt_late'
OUTCOME = 'record_background_stt_outcome'

EXPOSURES = Counter(
    'omi_listen_background_stt_exposed_captures_total', 'Distinct captures with a retired vendor socket'
)
SEALS = Counter('omi_listen_background_stt_sealed_captures_total', 'First seal after background STT exposure')
FAULTS = Counter('omi_listen_background_stt_custody_faults_total', 'Incomplete capture telemetry, hold the gate')
FINALIZED = Counter(
    'omi_listen_background_stt_finalized_captures_total',
    'First terminal custody receipt for a paused capture',
    ['outcome'],
)
OUTCOMES = ('go_claimed', 'python_fallback_fresh', 'python_fallback_existing', 'unknown')
for _label in OUTCOMES:
    FINALIZED.labels(outcome=reason_label(ReasonFamily.LIVE_STT, _label, BackgroundSttCustodyOutcome))


def enabled():
    return os.getenv('LISTEN_BACKGROUND_STT_CUSTODY_METRICS_ENABLED', 'true').strip().lower() not in {
        'false',
        'off',
        '0',
        'no',
    }


def observe(counter):
    try:
        if enabled():
            counter.inc()
    except (Exception, asyncio.CancelledError):
        pass  # Telemetry must not change an already committed result.


def finalized(outcome):
    if outcome is not None and enabled():
        try:
            FINALIZED.labels(outcome=reason_label(ReasonFamily.LIVE_STT, outcome, BackgroundSttCustodyOutcome)).inc()
        except (Exception, asyncio.CancelledError):
            observe(FAULTS)


def _submit(fn, *args):
    # Neither the socket lock nor a worker's admission path waits on optional I/O.
    try:
        from utils.executors import db_executor, submit_with_context

        future = submit_with_context(db_executor, fn, *args)
        future.add_done_callback(lambda done: observe(FAULTS) if done.cancelled() else None)
    except (Exception, asyncio.CancelledError):
        observe(FAULTS)


def detached(uid, cid):
    if enabled():
        _submit(_expose, uid, cid)


def _expose(uid, cid):
    if not enabled():
        return
    try:
        from google.cloud import firestore
        from database._client import get_firestore_client, run_transactional

        client = get_firestore_client()
        ref = client.collection('users').document(uid).collection('conversations').document(cid)

        @firestore.transactional
        def commit(tx):
            snapshot = ref.get(
                transaction=tx,
                field_paths=[
                    EXPOSED,
                    LATE,
                    'deleted',
                    'discarded',
                    'record_lane_owner',
                    'record_audio_closed',
                    'record_audio_partial',
                ],
                timeout=2,
                retry=None,
            )
            row = snapshot.to_dict() or {}
            if row.get(EXPOSED) is True:
                return 'repeat_late' if row.get(LATE) is True else 'repeat'
            if row.get('deleted') or row.get('discarded') or row.get('record_lane_owner') != 'batch_live_v1':
                return 'missing'
            late = bool(row.get('record_audio_closed') or row.get('record_audio_partial'))
            if late:
                # Intake may already be terminal. Persist a gate veto even if this
                # process dies before its first increment. One aggregate, no IDs.
                veto = client.collection('listen_measurements').document('background_stt_custody')
                tx.set(veto, {'last_late_at': firestore.SERVER_TIMESTAMP})
            tx.update(ref, {EXPOSED: True, **({SEALED: True, LATE: True} if late else {})})
            return 'late' if late else 'first'

        result = run_transactional(client, commit)
        if result in ('first', 'late'):
            observe(EXPOSURES)
        if result == 'late':
            observe(SEALS)
        if result in ('late', 'repeat_late', 'missing'):
            observe(FAULTS)
    except (Exception, asyncio.CancelledError):
        observe(FAULTS)


def exposed(row):
    return row.get(EXPOSED) is True and enabled()


def seal_fields(row):
    if exposed(row) and row.get(SEALED) is not True:
        return {SEALED: True}
    return {}


def stamp(job, row, outcome):
    """Pure mutation of the receipt already being committed. No side effects on a transaction retry."""
    if OUTCOME not in job and (exposed(job) or exposed(row)):
        job[EXPOSED] = True
        job[OUTCOME] = outcome
        return outcome
    return None


def existing(binding, row, ledger):
    """A pre-existing Python receipt bypasses the normal unit write. Reconcile off the critical path."""
    if not (binding.native_record and binding.record_origin and exposed(row) and binding.target_conversation_id):
        return
    uid, cid = binding.owner_id, binding.target_conversation_id
    content, segment = record_identity(uid, cid)
    if content != binding.content_id or row.get('record_lane_owner') != 'batch_live_v1':
        return
    if (
        row.get('status') != 'completed'
        or row.get('record_audio_partial')
        or not row.get('record_audio_closed')
        or row.get('record_upload_sessions')
        or row.get('record_upload_failed')
    ):
        return
    outcome = (
        'python_fallback_existing'
        if ledger.get('job_id') == binding.job_id and ledger.get('dispatch_protocol') == 'batch_v1'
        else 'unknown'
    )
    return segment, outcome


def reconcile(store, binding, segment, outcome):
    if enabled():
        _submit(
            _reconcile,
            store,
            binding.owner_id,
            binding.target_conversation_id,
            segment,
            binding.privacy_generation,
            outcome,
        )


def _reconcile(store, uid, cid, segment, generation, outcome):
    if not enabled():
        return

    def commit(tx):
        job = tx.get('jobs', segment)
        if (
            not job
            or job.get('owner_id') != uid
            or job.get('privacy_generation') != generation
            or job.get('conversation_id') != cid
        ):
            return None
        if OUTCOME in job:
            return None
        tx.check_privacy(uid, (cid,), generation)
        result = stamp(job, {EXPOSED: True}, outcome)
        if result:
            tx.put('jobs', segment, job)
        return result

    try:
        finalized(store.run(commit))
    except (Exception, asyncio.CancelledError):
        observe(FAULTS)
