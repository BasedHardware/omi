"""Estimate gaps in live words on a sample of zero-span vendor decisions. No audio input."""

from datetime import datetime, timezone
import json
import math
import random
import re
import time
import zlib

from google.cloud.firestore_v1 import FieldFilter
from prometheus_client import Counter

from database import _client, redis_db
from database.batch_account_authority_schema import account_recording_policy_denies, data_protection_denies
from database.batch_pipeline_reads import BudgetedSnapshot, budgeted_transaction
from models.pre_pairing_quarantine import PAIRING_READ_FIELDS, is_pre_pairing_quarantined
from utils import executors, omi_flags
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget
from utils.executor_marks import no_provider_call
from utils.sync.live_speech_dedupe import live_speech_bounds, live_speech_union

SAMPLE_FLAG_KEY = 'batch_zero_span_sample'
SAMPLE_RATE = 0.05
DAILY_LOOKUPS = 8_000  # At most six document reads per snapshot across all upload services.
_LANGUAGES = ('ja', 'ko', 'zh', 'ar', 'multi', 'other')
_DAY = 86_400
_LISTEN = re.compile(r'[0-9a-f]{32}:[0-9]+')
_EXCLUDED = (
    'deleted',
    'discarded',
    'deleted_spans',
    'send_blocked_spans',
    'sync_merged_into',
    'merge_job_id',
    'transcript_corrections_moved_to',
    'v3_backfill_deleted_copies',
    'v3_audio_erased',
    'v3_audio_purge_pending',
    'record_audio_removal_pending',
    'is_locked',
    'uses_custom_stt',
    'has_transcript_corrections',
)
_FIELDS = (
    *_EXCLUDED,
    *PAIRING_READ_FIELDS,
    'private_cloud_sync_enabled',
    'migration_status',
    'visibility',
    'data_protection_level',
    'recording',
    'capture_evidence.origin',
    'started_at',
    'finished_at',
    'transcript_segments',
    'transcript_segments_compressed',
)
PIECES = Counter(
    'omi_batch_pipeline_zero_span_sample_total', 'Sampled zero-span decisions by outcome.', ['language', 'outcome']
)
SECONDS = Counter(
    'omi_batch_pipeline_zero_span_sample_seconds_total', 'Seconds in matches and live gaps.', ['language', 'kind']
)

_EXCLUSION_OUTCOMES = (
    'excluded_account',
    'excluded_row_state',
    'excluded_consent_missing',
    'excluded_consent_off',
)

for _lang in _LANGUAGES:
    for _outcome in (
        'covered',
        'gap',
        'miss',
        *_EXCLUSION_OUTCOMES,
        'quota',
        'busy',
        'disabled',
        'invalid',
        'unavailable',
    ):
        PIECES.labels(_lang, _outcome)
    for _kind in ('matched', 'uncovered'):
        SECONDS.labels(_lang, _kind)


def observe(uid, target, language, start, duration):
    """Submit only scalar metadata. No queue, no waiting on a worker or network call."""
    if random.random() >= SAMPLE_RATE:
        return
    primary = language.partition('-')[0] if isinstance(language, str) else None
    lang = primary if primary in _LANGUAGES else 'other'
    try:
        executors.submit_with_context(executors.read_cache_shadow_executor, _sample, uid, target, lang, start, duration)
    except Exception:
        PIECES.labels(lang, 'busy').inc()


def _reserve(day):
    with redis_db.bounded_redis():
        return redis_db.reserve_rate_limit_slot(str(day), 'batch-zero-span-sample', DAILY_LOOKUPS, 2 * _DAY)[0]


@no_provider_call
def _sample(uid, target, lang, start, duration):
    try:
        outcome = _measure(uid, target, lang, start, duration)
    except Exception:
        # Neither a client exception nor a malformed transcript belongs in logs.
        outcome = 'unavailable'
    PIECES.labels(lang, outcome).inc()


def _measure(uid, target, lang, start, duration):
    rule = omi_flags.resolve(SAMPLE_FLAG_KEY, uid)
    if rule is not None and not rule.enabled:
        return 'disabled'
    if not uid or '/' in uid or (target and '/' in target) or not (0 < duration <= 7200 and math.isfinite(start)):
        return 'invalid'
    day = int(time.time()) // _DAY
    if not _reserve(day):
        return 'quota'
    row = _read(uid, target, start, start + duration, day)
    if row in _EXCLUSION_OUTCOMES:
        return row
    covered = _coverage(uid, row, start, start + duration) if row else 0
    if not covered:
        return 'miss'
    SECONDS.labels(lang, 'matched').inc(duration)
    uncovered = max(0, duration - covered)
    SECONDS.labels(lang, 'uncovered').inc(uncovered)
    return 'gap' if uncovered >= 1 else 'covered'


def _latest_before(conversations, end, recording, rpc):
    before = FieldFilter('started_at', '<', datetime.fromtimestamp(end, timezone.utc))
    query = conversations.where(filter=before).order_by('started_at', direction='DESCENDING')
    if recording:
        query = query.where(filter=FieldFilter('recording', '==', True)).order_by('__name__')
    return query.limit(1).select(_FIELDS).get(**rpc)


def _read(uid, target, start, end, day):
    client = _client.get_firestore_client()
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
            return 'excluded_account'
        conversations = owner.collection('conversations')
        if target:
            doc = conversations.document(target).get(field_paths=_FIELDS, **options())
            if not doc.exists:
                return {}
            row = doc.to_dict()
        else:
            docs = _latest_before(conversations, end, True, options())
            row = docs[0].to_dict() if docs else {}
            # Keep a possible source recording ahead of its derived cards.
            finished = row.get('finished_at')
            if not docs or (isinstance(finished, datetime) and finished.timestamp() <= start):
                docs = _latest_before(conversations, end, False, options())
                if not docs:
                    return {}
                row = docs[0].to_dict()
            doc = docs[0]
        if (
            any(row.get(key) for key in _EXCLUDED)
            or data_protection_denies(row)
            or is_pre_pairing_quarantined(row)
            or row.get('visibility', 'private') != 'private'
        ):
            return 'excluded_row_state'
        if row.get('recording') is not True and (row.get('capture_evidence') or {}).get('origin') != 'live':
            return {}
        # Listen stamps the session setting. Only the account has a default for a missing preference.
        consent = row.get('private_cloud_sync_enabled')
        if consent is False:
            return 'excluded_consent_off'
        if consent is not True:
            return 'excluded_consent_missing'
        if owner.collection('deleted_conversations').document(doc.id).get(field_paths=['deleted'], **options()).exists:
            return 'excluded_row_state'
    # Legacy Firestore lists cannot establish provider provenance with plaintext extras.
    segments = row.get('transcript_segments')
    if isinstance(segments, list):
        for segment in segments:
            segment.pop('provider_speaker', None)
    return row


def _lines(uid, row):
    raw = row.get('transcript_segments', [])
    if isinstance(raw, list) and not any('speaker_grouping_internal' in line for line in raw):
        return raw
    # Keep the storage secret out of the cold import path for model-only workers.
    from utils.conversations.speaker_grouping_storage import reveal_segments
    from utils.encryption import decrypt

    if isinstance(raw, str):
        raw = decrypt(raw, uid, strict=True)
        if row.get('transcript_segments_compressed'):
            raw = bytes.fromhex(raw)
    if isinstance(raw, bytes) and row.get('transcript_segments_compressed'):
        stream = zlib.decompressobj()
        raw = stream.decompress(raw, 8 << 20)
        if not stream.eof or stream.unused_data:
            raise ValueError
    lines = json.loads(raw) if isinstance(raw, (bytes, str)) else raw
    if not isinstance(lines, list):
        raise ValueError  # No pointer, part or archive reads.
    if not reveal_segments(lines, uid, report_rejection=False, strict_decryption=True):
        raise ValueError
    return lines


def _coverage(uid, row, start, end):
    """Union of half-open live line intervals, clipped to this one piece."""
    origin = row['started_at'].timestamp()
    live = []
    for line in _lines(uid, row):
        if line.get('deleted') or not isinstance(line.get('text'), str) or not any(c.isalnum() for c in line['text']):
            continue
        scope = (line.get('provider_speaker') or {}).get('scope') or line.get('speaker_id_scope') or ''
        bounds = live_speech_bounds(line, origin, pinned=False)
        if not bounds or bounds[0] >= end or bounds[1] <= start:
            continue
        if scope == 'ambiguous' or scope.startswith(('conversation:', 'legacy-conversation:')):
            raise ValueError
        if not _LISTEN.fullmatch(scope):
            continue
        # Offsets can establish overlap but cannot repair a malformed capture window.
        lo, hi = line.get('audio_capture_start'), line.get('audio_capture_end')
        explicit = lo is not None or hi is not None
        if not explicit:
            lo, hi = line.get('start'), line.get('end')
        if all(type(n) in (int, float) and math.isfinite(n) for n in (lo, hi)) and lo < hi:
            live.append(line)
        elif explicit:
            raise ValueError
    union, _ = live_speech_union(live, live_origin=origin, live_pinned=False)
    return sum(max(0, min(hi, end) - max(lo, start)) for lo, hi in union)
