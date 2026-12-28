"""Estimate gaps in live words on a sample of zero-span vendor decisions. No audio input."""

from datetime import datetime, timezone
import json
import math
import random
import re
import time
import zlib

from prometheus_client import Counter

from utils.executor_marks import no_provider_call

SAMPLE_FLAG_KEY = 'batch_zero_span_sample'
SAMPLE_RATE = 0.05
DAILY_LOOKUPS = 10_000  # Five reads per slot, across all upload services.
_DAY = 86_400
_LISTEN = re.compile(r'[0-9a-f]{32}:[0-9]+')
_EXCLUDED = (
    'deleted',
    'discarded',
    'deleted_spans',
    'send_blocked_spans',
    'sync_merged_into',
    'v3_audio_erased',
    'v3_audio_purge_pending',
    'record_audio_removal_pending',
    'is_locked',
    'uses_custom_stt',
    'has_transcript_corrections',
)
_FIELDS = (
    *_EXCLUDED,
    'data_protection_level',
    'recording',
    'capture_evidence.origin',
    'started_at',
    'transcript_segments',
    'transcript_segments_compressed',
)
PIECES = Counter(
    'omi_batch_pipeline_zero_span_sample_total', 'Sampled zero-span decisions by outcome.', ['language', 'outcome']
)
SECONDS = Counter(
    'omi_batch_pipeline_zero_span_sample_seconds_total', 'Seconds in matches and live gaps.', ['language', 'kind']
)


def observe(uid, target, language, start, duration):
    """Submit only scalar metadata. No queue, no waiting on a worker or network call."""
    if random.random() >= SAMPLE_RATE:
        return
    lang = language if language in ('ja', 'ko', 'zh', 'ar', 'multi') else 'other'
    try:
        from utils.executors import read_cache_shadow_executor, submit_with_context

        submit_with_context(read_cache_shadow_executor, _sample, uid, target, lang, start, duration)
    except Exception:
        PIECES.labels(lang, 'busy').inc()


def _reserve(day):
    from database.redis_db import bounded_redis, reserve_rate_limit_slot

    with bounded_redis():
        return reserve_rate_limit_slot(str(day), 'batch-zero-span-sample', DAILY_LOOKUPS, 2 * _DAY)[0]


@no_provider_call
def _sample(uid, target, lang, start, duration):
    try:
        outcome = _measure(uid, target, lang, start, duration)
    except Exception:
        # Neither a client exception nor a malformed transcript belongs in logs.
        outcome = 'unavailable'
    PIECES.labels(lang, outcome).inc()


def _measure(uid, target, lang, start, duration):
    from utils import omi_flags

    # Never initiate a flag-store read for an optional measurement.
    snapshot = omi_flags.cached_snapshot()
    rule = snapshot.rules.get(SAMPLE_FLAG_KEY)
    if rule is not None and not omi_flags.evaluate(rule, uid).enabled:
        return 'disabled'
    if not uid or '/' in uid or (target and '/' in target) or not (0 < duration <= 7200 and math.isfinite(start)):
        return 'invalid'
    day = int(time.time()) // _DAY
    if not _reserve(day):
        return 'quota'
    row = _read(uid, target, start + duration, day)
    if row is None:
        return 'excluded'
    if not row:
        return 'miss'
    covered = _coverage(uid, row, start, start + duration)
    if not covered:
        return 'miss'
    SECONDS.labels(lang, 'matched').inc(duration)
    SECONDS.labels(lang, 'uncovered').inc(max(0, duration - covered))
    return 'matched'


def _latest_before(conversations, end, rpc):
    from google.cloud.firestore_v1 import FieldFilter

    before = FieldFilter('started_at', '<', datetime.fromtimestamp(end, timezone.utc))
    query = conversations.where(filter=before).order_by('started_at', direction='DESCENDING').limit(1)
    return query.select(_FIELDS).get(**rpc)


def _read(uid, target, end, day):
    from database._client import get_firestore_client
    from database.batch_account_authority_schema import account_recording_policy_denies, data_protection_denies
    from database.batch_pipeline_reads import BudgetedSnapshot, budgeted_transaction
    from utils.batch_pipeline.artifact_reads import ArtifactReadBudget

    client = get_firestore_client()
    owner = client.collection('users').document(uid)
    tx = BudgetedSnapshot(client, max_attempts=1, read_only=True)
    budget = ArtifactReadBudget(time.monotonic() + 1.5, 0, 0)

    def options():
        if int(time.time()) // _DAY != day:
            raise TimeoutError
        return dict(transaction=tx, timeout=budget.timeout(0.6), retry=None)

    with budgeted_transaction(client, tx, budget, write=False):
        refs = [
            owner,
            client.collection('account_deletions').document(uid),
            client.collection('legal_holds').document(uid),
        ]
        policy = ('private_cloud_sync_enabled', 'data_protection_level', 'migration_status')
        checks = {doc.reference.path: doc for doc in client.get_all(refs, field_paths=policy, **options())}
        user = checks[owner.path].to_dict()
        if (
            user is None
            or data_protection_denies(user)
            or account_recording_policy_denies(user)
            or any(checks[r.path].exists for r in refs[1:])
        ):
            return None
        conversations = owner.collection('conversations')
        if target:
            doc = conversations.document(target).get(field_paths=_FIELDS, **options())
            if not doc.exists:
                return {}
        else:
            docs = _latest_before(conversations, end, options())
            if not docs:
                return {}
            doc = docs[0]
        row = doc.to_dict()
        if any(row.get(key) for key in _EXCLUDED) or data_protection_denies(row):
            return None
        if row.get('recording') is not True and (row.get('capture_evidence') or {}).get('origin') != 'live':
            return {}
        if owner.collection('deleted_conversations').document(doc.id).get(field_paths=['deleted'], **options()).exists:
            return None
        return row


def _lines(uid, row):
    raw = row.get('transcript_segments', [])
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        from utils.encryption import decrypt

        raw = decrypt(raw, uid, strict=True)
        if row.get('transcript_segments_compressed'):
            raw = bytes.fromhex(raw)
    if isinstance(raw, bytes) and row.get('transcript_segments_compressed'):
        stream = zlib.decompressobj()
        raw = stream.decompress(raw, 8 << 20)
        if not stream.eof or stream.unused_data:
            raise ValueError
    if not isinstance(raw, (bytes, str)):
        raise ValueError  # No pointer, part or archive reads.
    lines = json.loads(raw)
    if not isinstance(lines, list):
        raise ValueError
    return lines


def _coverage(uid, row, start, end):
    """Union of half-open live line intervals, clipped to this one piece."""
    origin = row['started_at'].timestamp()
    intervals = []
    for line in _lines(uid, row):
        if line.get('deleted') or not _LISTEN.fullmatch(line.get('speaker_id_scope') or ''):
            continue
        if not isinstance(line.get('text'), str) or not any(c.isalnum() for c in line['text']):
            continue
        lo, hi = line.get('audio_capture_start'), line.get('audio_capture_end')
        relative = lo is None and hi is None
        if relative:
            lo, hi = line.get('start'), line.get('end')
        if not all(type(n) in (int, float) and math.isfinite(n) for n in (lo, hi)):
            continue
        if relative:
            lo, hi = origin + lo, origin + hi
        lo, hi = max(lo, start), min(hi, end)
        if lo < hi:
            intervals.append((lo, hi))
    covered, through = 0.0, start
    for lo, hi in sorted(intervals):
        covered += max(0, hi - max(lo, through))
        through = max(through, hi)
    return covered
