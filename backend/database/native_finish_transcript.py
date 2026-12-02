"""First whole-record transcript receipt on the revision-scoped finalization job."""

from collections.abc import Mapping
from datetime import datetime

from google.cloud import firestore
from prometheus_client import Counter, Histogram

from config.batch_pipeline import Priority
from config.record_audio import record_identity
from database.conversation_finalization_schema import FINALIZATION_JOBS_COLLECTION
from utils.conversations.v3 import metrics
from utils.conversations.v3.finish_stamp import FINISH_STAMP_FIELD
from utils.conversations.v3.policy import NATIVE_MANUAL_INPUT_REVISION, NATIVE_MANUAL_STOP

FIELD = 'native_finish_transcript'
UNIT_IDENTITY = 'native_finish_identity'

LATENCY = Histogram(
    'omi_native_finish_to_durable_transcript_seconds',
    'Native Finish intent to the first durable whole-record transcript',
    ['lane', 'outcome', 'priority'],
    buckets=(5, 10, 20, 30, 45, 60, 90, 120, 180, 300, 450, 600, 900, 1800, 3600, 7200),
)
COVERAGE = Counter(
    'omi_native_finish_transcript_settlements_total',
    'Post-commit native Finish transcript coverage by outcome',
    ['outcome'],
)


def pending(stamp, now):
    at = stamp.get('at') if isinstance(stamp, Mapping) else None
    stamped = isinstance(at, datetime) and at.utcoffset() is not None and at <= now
    return {
        'state': 'pending' if stamped else 'pending_missing_intent_stamp',
        'intent_at': at if stamped else None,
        'updated_at': firestore.SERVER_TIMESTAMP,
    }


def identity(row):
    intent = row.get(NATIVE_MANUAL_STOP)
    if isinstance(intent, Mapping):
        job_id = intent.get('job_id')
        revision = intent.get('revision')
        if (
            isinstance(job_id, str)
            and job_id
            and '/' not in job_id
            and job_id == row.get('finalization_job_id')
            and type(revision) is int
            and revision > 0
            and revision == row.get('finalization_revision')
            and intent.get('finished_at') == row.get('finished_at')
        ):
            return {'job_id': job_id, 'revision': revision}
    return None


def matches_seal(row, jobs):
    revision = row.get('record_upload_revision')
    seal = row.get('record_sealed_at')
    return (
        type(revision) is int
        and revision > 0
        and seal
        and row.get('record_lane_owner') == 'batch_live_v1'
        and row.get('record_audio_closed') is True
        and not any(
            row.get(key)
            for key in (
                'deleted',
                'record_audio_partial',
                'record_upload_failed',
                'record_upload_sessions',
                'sync_merged_into',
            )
        )
        and all(
            job.get(NATIVE_MANUAL_INPUT_REVISION) == revision and job.get('record_sealed_at') == seal for job in jobs
        )
    )


def _lane(job):
    intent = job.get('provider_intent') or {}
    attempt = (job.get('provider_attempts') or [{}])[-1]
    if intent.get('settled_at') is not None and not intent.get('failure'):
        if intent.get('service') == 'soniox' and attempt.get('outcome', 'ok') == 'ok':
            return 'soniox'
        return 'unsupported'
    route = (job.get('stt_route') or {}).get('stt_route')
    return 'gpu' if route in (None, 'parakeet') else 'unsupported'


def prepare(client, transaction, binding, row, jobs, speech_jobs, state):
    """Read and fence the receipt before staging any writes in the caller."""
    finish = identity(row)
    if finish is None or not jobs or any(job.get(UNIT_IDENTITY) != finish for job in jobs):
        return None
    content, _ = record_identity(binding.owner_id, binding.target_conversation_id)
    if binding.content_id != content or binding.job_id != 'bp_' + content:
        return None
    ref = client.collection(FINALIZATION_JOBS_COLLECTION).document(finish['job_id'])
    job = ref.get(transaction=transaction).to_dict() or {}
    receipt = job.get(FIELD) or {}
    if (
        job.get('uid') != binding.owner_id
        or job.get('conversation_id') != binding.target_conversation_id
        or job.get('finalization_revision') != finish['revision']
        or job.get('finalization_outcome') != 'server_batch_capture'
        or receipt.get('state') not in ('pending', 'pending_missing_intent_stamp')
    ):
        return None
    patch = {**receipt, 'state': state, 'updated_at': firestore.SERVER_TIMESTAMP}
    if state == 'transcript':
        at = receipt.get('intent_at')
        stamp = row.get(FINISH_STAMP_FIELD)
        lanes = {_lane(job) for job in speech_jobs}
        if (
            not isinstance(at, datetime)
            or at.utcoffset() is None
            or not isinstance(stamp, Mapping)
            or stamp.get('at') != at
        ):
            patch['state'] = 'missing_intent_stamp'
        elif lanes not in ({'soniox'}, {'gpu'}):
            patch['state'] = 'unsupported_lane'
        else:
            priorities = [job.get('admitted_priority', job.get('priority')) for job in speech_jobs]
            if any(type(value) is not int or value not in (0, 1, 2) for value in priorities):
                patch['state'] = 'missing_priority'
            else:
                patch.update(lane=next(iter(lanes)), priority=Priority(max(priorities)).name.lower())
    return ref, patch


def observe(receipt, transaction):
    """Only the successful committer observes, using the Firestore server commit clock."""
    if receipt is None:
        return
    state = receipt['state']
    metrics.safe_metric(lambda: COVERAGE.labels(state).inc())
    if state == 'transcript':
        at = getattr(transaction, 'commit_time', None)
        if at is not None and at >= receipt['intent_at']:
            metrics.safe_metric(
                lambda: LATENCY.labels(receipt['lane'], state, receipt['priority']).observe(
                    (at - receipt['intent_at']).total_seconds()
                )
            )
