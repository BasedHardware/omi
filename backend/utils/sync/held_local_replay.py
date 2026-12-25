"""Owner-authenticated local replay of allowance-held batch units (backend-sync and live-lane rejoin).

Allows an authenticated owner who chose local on-device transcription to list their own
``allowance_held`` batch units, fetch decrypted WAV bytes from staging without mutating
held state, and atomically commit locally transcribed segments into either a deterministic
new conversation (``backend-sync`` units) or the existing target conversation (live-lane
``record_origin`` units, deduplicated and rendered visible on Home).

Constraints upheld:
- Cross-account denial: every read, audio fetch, and commit enforces ``job['owner_id'] == uid``
  and returns 404 on mismatch without leaking foreign unit existence.
- Byte preservation: audio downloads never mutate held jobs; commit persists/rejoins the
  conversation BEFORE superseding ``allowance_held`` units, so any write error keeps all bytes.
- Idempotency & duplicate prevention: repeat commits with the same ``client_session_id`` or
  already-committed ``segment_ids`` return ``already_committed`` with the original conversation id,
  and live-lane rejoins deduplicate overlapping/repeated segments deterministically.
- Playback audio: with the owner's cloud sync on, each unit's audio joins the conversation before the
  unit is superseded. Nothing reads its staged copy afterwards.
- No quota or billing changes: never grants server STT credits or triggers server ASR.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import logging
import time
from typing import Any, Callable, Literal
import uuid

from google.api_core.exceptions import NotFound

from database import conversation_tombstones
from database import conversations as conversations_db
from database import redis_db
from database import users as users_db
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason
from database.batch_pipeline_recovery import deleted_head_update
from models.conversation import Conversation
from models.conversation_enums import ConversationSource
from models.structured import Structured
from models.transcript_segment import TranscriptSegment
from utils.batch_pipeline.contracts import WorkItem
from utils.conversations import lifecycle as conversation_lifecycle
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

ALLOWANCE_HELD = 'allowance_held'
ALLOWANCE_OWNERS = 'allowance_holds'
FENCED_STATE = 'privacy_blocked'
MAX_LIST_LIMIT = 100
MAX_COMMIT_UNITS = 100
MAX_COMMIT_SEGMENTS = 500


class HeldReplayError(Exception):
    """Base typed error for held-audio local replay composition."""

    def __init__(self, code: str, message: str = '', *, conversation_id: str | None = None):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.conversation_id = conversation_id


class HeldUnitNotFound(HeldReplayError):
    """Unit or target conversation absent or owned by another account (404)."""


class HeldUnitConflict(HeldReplayError):
    """Unit is already processed on the server or not in allowance_held state (409)."""


class HeldUnitValidationError(HeldReplayError):
    """Invalid cursor, mixed targets, or malformed segments (400)."""


def owner_key_for(uid: str) -> str:
    return hashlib.sha256(uid.encode()).hexdigest()


def parse_cursor(cursor: str | None) -> tuple[float, str] | None:
    if cursor is None or not cursor.strip():
        return None
    parts = cursor.split(':', 1)
    if len(parts) != 2 or not parts[1]:
        raise HeldUnitValidationError('invalid_cursor', 'cursor must be "<capture_at>:<segment_id>"')
    try:
        capture_at = float(parts[0])
    except ValueError as error:
        raise HeldUnitValidationError('invalid_cursor', 'cursor timestamp must be numeric') from error
    return (capture_at, parts[1])


def format_cursor(capture_at: float, segment_id: str) -> str:
    return f'{capture_at}:{segment_id}'


def _job_record_origin(job: dict[str, Any]) -> bool:
    binding = job.get('projection_binding')
    return isinstance(binding, dict) and bool(binding.get('record_origin'))


def _job_source_role(job: dict[str, Any]) -> str:
    policy = job.get('policy')
    if isinstance(policy, dict) and isinstance(policy.get('source_role'), str) and policy['source_role']:
        return policy['source_role']
    return 'admission' if _job_record_origin(job) else 'backend-sync'


def _job_language(job: dict[str, Any]) -> str:
    binding = job.get('projection_binding')
    if isinstance(binding, dict) and isinstance(binding.get('language'), str) and binding['language']:
        return binding['language']
    if isinstance(job.get('overflow_language'), str) and job['overflow_language']:
        return job['overflow_language']
    return 'en'


def _job_bp_id(job: dict[str, Any]) -> str | None:
    binding = job.get('projection_binding')
    if isinstance(binding, dict) and isinstance(binding.get('job_id'), str) and binding['job_id']:
        return binding['job_id']
    return None


def list_held_units(
    uid: str,
    *,
    store: Any,
    cursor: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Return one chronologically ordered page of ``uid``'s ``allowance_held`` units."""
    bounded = max(1, min(int(limit), MAX_LIST_LIMIT))
    after = parse_cursor(cursor)
    key = owner_key_for(uid)
    segment_ids: list[str] = store.allowance_page(key, after, bounded)
    if not segment_ids:
        return {'units': [], 'next_cursor': None}

    def _read_page(tx: Any) -> list[tuple[str, dict[str, Any]]]:
        rows: list[tuple[str, dict[str, Any]]] = []
        for seg_id in segment_ids:
            job = tx.get('jobs', seg_id)
            if job and job.get('owner_id') == uid and job.get('state') == ALLOWANCE_HELD:
                rows.append((seg_id, job))
        return rows

    rows = store.run(_read_page)
    units: list[dict[str, Any]] = []
    for seg_id, job in rows:
        record_origin = _job_record_origin(job)
        conv_id = job.get('conversation_id')
        units.append(
            {
                'segment_id': seg_id,
                'capture_at': float(job.get('capture_at') or 0.0),
                'duration_seconds': float(job.get('duration_seconds') or 0.0),
                'source_role': _job_source_role(job),
                'record_origin': record_origin,
                'target_conversation_id': conv_id if record_origin and isinstance(conv_id, str) and conv_id else None,
                'job_id': _job_bp_id(job),
                'language': _job_language(job),
            }
        )

    next_cursor = None
    if len(segment_ids) == bounded and rows:
        last_id, last_job = rows[-1]
        next_cursor = format_cursor(float(last_job.get('capture_at') or 0.0), last_id)
    return {'units': units, 'next_cursor': next_cursor}


def fetch_held_unit_audio(
    uid: str,
    segment_id: str,
    *,
    store: Any,
    artifacts: Any,
) -> bytes:
    """Return decrypted WAV bytes for one ``allowance_held`` unit owned by ``uid``.

    Never mutates job state or deletes stored bytes. Cross-account or missing units raise
    :class:`HeldUnitNotFound` before any GCS/decryption call runs. Units refused by the
    privacy guard after conversation deletion or a recording privacy change also raise
    :class:`HeldUnitNotFound`.
    """
    if not segment_id or '/' in segment_id or len(segment_id) > 128:
        raise HeldUnitNotFound('held_unit_not_found')

    job = store.run(lambda tx: tx.get('jobs', segment_id))
    if not job or job.get('owner_id') != uid or job.get('state') != ALLOWANCE_HELD:
        raise HeldUnitNotFound('held_unit_not_found')

    item = WorkItem.from_dict({**job, 'segment_id': segment_id})
    try:
        return artifacts.fetch_audio(item)
    except BatchPrivacyBlocked as error:
        if error.reason in (BatchPrivacyReason.CONVERSATION_DELETED, BatchPrivacyReason.RECORDING_PRIVACY_CHANGED):
            raise HeldUnitNotFound('held_unit_not_found') from error
        raise


def _segment_dedupe_key(segment: dict[str, Any]) -> tuple[float, float, str]:
    start = round(float(segment.get('start') or 0.0), 2)
    end = round(float(segment.get('end') or 0.0), 2)
    text = ' '.join(str(segment.get('text') or '').split()).lower()
    return (start, end, text)


def dedupe_and_merge_segments(existing: list[Any], incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deterministically merge and deduplicate transcript segments in chronological order."""
    seen: set[tuple[float, float, str]] = set()
    merged: list[dict[str, Any]] = []
    for raw in (*existing, *incoming):
        if not isinstance(raw, dict):
            continue
        text = str(raw.get('text') or '').strip()
        if not text:
            continue
        key = _segment_dedupe_key(raw)
        if key in seen:
            continue
        seen.add(key)
        merged.append(dict(raw))
    merged.sort(key=lambda seg: (float(seg.get('start') or 0.0), float(seg.get('end') or 0.0)))
    return merged


def _fallback_title(segments: list[dict[str, Any]]) -> str:
    joined = ' '.join(str(s.get('text') or '').strip() for s in segments if str(s.get('text') or '').strip())
    words = joined.split()[:8]
    title = ' '.join(words)[:100].strip()
    return title or 'Recovered Conversation'


def _normalize_incoming_segments(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for idx, seg in enumerate(segments):
        text = str(seg.get('text') or '').strip()
        if not text:
            continue
        provider = str(seg.get('stt_provider') or 'on_device:local')
        if not provider.startswith('on_device:'):
            provider = f'on_device:{provider}'
        normalized.append(
            {
                'id': str(seg.get('id') or f'local-{idx}'),
                'text': text,
                'speaker': str(seg.get('speaker') or 'SPEAKER_00'),
                'speaker_id': int(seg.get('speaker_id') or 0),
                'is_user': bool(seg.get('is_user', False)),
                'person_id': seg.get('person_id'),
                'start': float(seg.get('start') or 0.0),
                'end': float(seg.get('end') or 0.0),
                'translations': list(seg.get('translations') or []),
                'stt_provider': provider,
            }
        )
    return normalized


def deterministic_conversation_id(uid: str, client_session_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'omi:held-local-replay:{uid}:{client_session_id}'))


def default_persist_rejoin(
    uid: str,
    target_conversation_id: str,
    incoming_segments: list[dict[str, Any]],
    segment_ids: tuple[str, ...],
    *,
    language: str,
    started_at: datetime | None,
    finished_at: datetime | None,
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Attach deduplicated local transcript segments onto an existing owner conversation and show on Home."""
    conv = conversations_db.get_conversation(uid, target_conversation_id, firestore_client=firestore_client)
    if not conv or conv.get('deleted', False):
        raise HeldUnitNotFound('target_conversation_not_found')

    existing_units = set(conv.get('local_replay_unit_ids') or [])
    raw_segments = conv.get('transcript_segments')
    existing_segments: list[Any] = raw_segments if isinstance(raw_segments, list) else []
    merged_segments = dedupe_and_merge_segments(existing_segments, incoming_segments)

    structured = dict(conv.get('structured') or {})
    if not str(structured.get('title') or '').strip():
        structured['title'] = _fallback_title(merged_segments)
    if not str(structured.get('overview') or '').strip():
        structured['overview'] = ' '.join(s['text'] for s in merged_segments[:3])[:300]

    conv['transcript_segments'] = merged_segments
    conv['structured'] = structured
    conv['discarded'] = False
    conv['recording'] = False
    conv['home_hidden'] = False
    conv['home_hidden_reason'] = None
    conv['home_list_visible'] = True
    conv['has_content'] = True
    conv['summary_output_present'] = bool(str(structured.get('title') or '').strip())
    conv['language'] = conv.get('language') or language
    conv['local_replay_unit_ids'] = sorted(existing_units | set(segment_ids))
    if started_at and not conv.get('started_at'):
        conv['started_at'] = started_at
    if finished_at:
        conv['finished_at'] = finished_at

    conversation_lifecycle.create_completed_conversation(uid, conv)
    # Lifecycle updates may be suppressed by concurrent deletion. Check the
    # stored receipt before releasing any held jobs, once per batch.
    saved = conversations_db.get_conversation_raw_snapshot(
        uid, target_conversation_id, firestore_client=firestore_client, field_paths=['deleted', 'local_replay_unit_ids']
    )
    if not saved or saved.get('deleted'):
        raise HeldUnitNotFound('target_conversation_not_found')
    if not set(segment_ids).issubset(saved.get('local_replay_unit_ids') or ()):
        raise HeldUnitConflict('replay_not_persisted')
    return {
        'conversation_id': target_conversation_id,
        'home_visible': True,
        'segment_count': len(merged_segments),
        'title': structured['title'],
    }


def default_persist_create(
    uid: str,
    client_session_id: str,
    incoming_segments: list[dict[str, Any]],
    segment_ids: tuple[str, ...],
    *,
    language: str,
    started_at: datetime | None,
    finished_at: datetime | None,
    private_cloud_sync_enabled: bool = False,
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Create or idempotently reuse a conversation keyed deterministically by ``client_session_id``."""
    cid = deterministic_conversation_id(uid, client_session_id)
    # The read projection can hide a soft delete. After cascade erasure the
    # only remaining evidence is the separate deleted_conversations marker.
    existing = conversations_db.get_conversation_raw_snapshot(
        uid, cid, firestore_client=firestore_client, field_paths=['deleted']
    )
    if conversations_db.is_soft_deleted(existing) or conversation_tombstones.is_deleted(uid, cid):
        raise HeldUnitNotFound('target_conversation_not_found')
    if existing is not None:
        return default_persist_rejoin(
            uid,
            cid,
            incoming_segments,
            segment_ids,
            language=language,
            started_at=started_at,
            finished_at=finished_at,
            firestore_client=firestore_client,
        )

    now_dt = datetime.now(timezone.utc)
    start_dt = started_at or now_dt
    end_dt = finished_at or start_dt
    merged_segments = dedupe_and_merge_segments([], incoming_segments)
    title = _fallback_title(merged_segments)
    overview = ' '.join(s['text'] for s in merged_segments[:3])[:300]

    conv_obj = Conversation(
        id=cid,
        created_at=start_dt,
        started_at=start_dt,
        finished_at=end_dt,
        source=ConversationSource.omi,
        language=language or 'en',
        discarded=False,
        structured=Structured(title=title, overview=overview),
        transcript_segments=[TranscriptSegment(**seg) for seg in merged_segments],
        private_cloud_sync_enabled=private_cloud_sync_enabled,
    )
    data = conv_obj.model_dump()
    data['recording'] = False
    data['home_hidden'] = False
    data['home_hidden_reason'] = None
    data['home_list_visible'] = True
    data['has_content'] = True
    data['summary_output_present'] = True
    data['client_session_id'] = client_session_id
    data['local_replay_unit_ids'] = sorted(set(segment_ids))

    # Never overwrite a concurrent writer or count a refused create as a commit.
    if not conversation_lifecycle.create_completed_conversation(uid, data, idempotent=True):
        raise HeldUnitConflict('replay_not_persisted')
    return {
        'conversation_id': cid,
        'home_visible': True,
        'segment_count': len(merged_segments),
        'title': title,
    }


def _keeps_audio(job: dict[str, Any]) -> bool:
    # A native-record unit was cut from audio its live conversation already stores.
    binding = job.get('projection_binding') or {}
    return bool(binding.get('private_cloud_sync_enabled')) and not binding.get('native_record')


def store_replay_audio(uid: str, conversation_id: str, jobs: list[tuple[str, dict[str, Any]]], artifacts: Any) -> None:
    """Copy the units' staged audio to the conversation, as projection does for a unit the server transcribed.

    Chunk keys are stable, so a retried commit stores nothing twice. A storage failure that can pass raises:
    the units stay held and the phone commits again.
    """
    from utils.batch_pipeline.projection import projection_exception_transient
    from utils.batch_pipeline.record_projection_rebuild import persist_sync_playback
    from utils.sync.merge_audio import store_sync_audio_chunk

    row = conversations_db.get_conversation_raw_snapshot(
        uid, conversation_id, field_paths=['private_cloud_sync_enabled', 'recording', 'v3_derived']
    )
    if not row or not row.get('private_cloud_sync_enabled'):
        return
    for segment_id, job in jobs:
        try:
            wav = artifacts.fetch_audio(WorkItem.from_dict({**job, 'segment_id': segment_id}))
        except NotFound:
            logger.warning('event=held_local_replay outcome=audio_missing')
            continue
        level = job['projection_binding'].get('data_protection_level') or 'enhanced'
        store_sync_audio_chunk(
            uid, conversation_id, float(job['capture_at']), wav, level, retry_on=projection_exception_transient
        )
    persist_sync_playback(uid, conversation_id, row)


def replay_conversation_visible(uid: str, conversation_id: str) -> bool:
    """Whether a recorded replay target still exists and is not soft-deleted."""
    saved = conversations_db.get_conversation_raw_snapshot(uid, conversation_id, field_paths=['deleted'])
    if saved is None or conversations_db.is_soft_deleted(saved):
        return False
    # A non-cascade delete writes only the tombstone before it purges audio.
    return not conversation_tombstones.is_deleted(uid, conversation_id)


def _invalidate_held_summary_cache(uid: str) -> None:
    try:
        redis_db.delete_generic_cache(f'batch_held_audio_summary:{uid}')
    except Exception:
        record_fallback(
            component='redis_cache',
            from_mode='delete_held_summary_cache',
            to_mode='ttl_expiry',
            reason='redis_unavailable',
            outcome='degraded',
            log=logger,
        )


@dataclass(frozen=True)
class HeldLocalCommitOutcome:
    conversation_id: str
    outcome: Literal['committed', 'already_committed']
    committed_segment_ids: list[str]
    rejoined_existing: bool
    home_visible: bool
    segment_count: int | None = None


def _retire_deleted_target_units(
    store: Any,
    uid: str,
    target_conversation_id: str,
    unit_ids: tuple[str, ...],
    invalidate_fn: Callable[[str], None],
    now: float | None,
) -> int:
    """Fence held live-lane units whose owner deleted their conversation.

    Nothing else releases such a hold, so without this the units stay
    ``allowance_held`` forever. They become ``conversation_deleted`` dead heads,
    never owner-cancelled and never linked to a replay conversation.
    """
    retired_at = time.time() if now is None else now
    key = owner_key_for(uid)

    def _retire(tx: Any) -> int:
        retired = 0
        for seg_id in unit_ids:
            current = tx.get('jobs', seg_id)
            if (
                not current
                or current.get('owner_id') != uid
                or current.get('state') != ALLOWANCE_HELD
                or current.get('local_replay_conversation_id')
                or not _job_record_origin(current)
                or current.get('conversation_id') != target_conversation_id
            ):
                continue
            tx.put('jobs', seg_id, {**current, **deleted_head_update(retired_at)})
            retired += 1
        hold = tx.get(ALLOWANCE_OWNERS, key) if retired else None
        if hold:
            hold['held_count'] = max(0, int(hold.get('held_count') or 0) - retired)
            hold['active'] = hold['held_count'] > 0
            tx.put(ALLOWANCE_OWNERS, key, hold)
        return retired

    retired = store.run(_retire)
    if retired:
        invalidate_fn(uid)
    return retired


def commit_held_local_transcript(
    uid: str,
    *,
    segment_ids: list[str],
    segments: list[dict[str, Any]],
    client_session_id: str,
    target_conversation_id: str | None = None,
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
    language: str = 'en',
    store: Any,
    artifacts: Any = None,
    persist_rejoin: Callable[..., dict[str, Any]] | None = None,
    persist_create: Callable[..., dict[str, Any]] | None = None,
    invalidate_cache: Callable[[str], None] | None = None,
    now: float | None = None,
) -> HeldLocalCommitOutcome:
    """Commit locally transcribed segments for ``allowance_held`` units, then atomically supersede them.

    Preserves server bytes if conversation write fails. Repeat commits are idempotent.
    """
    unique_ids = tuple(dict.fromkeys(seg_id for seg_id in segment_ids if seg_id))
    if not unique_ids or len(unique_ids) > MAX_COMMIT_UNITS:
        raise HeldUnitValidationError('invalid_segment_ids', '1..100 segment_ids required')
    if not client_session_id or len(client_session_id) > 128:
        raise HeldUnitValidationError('invalid_client_session_id', 'client_session_id required')

    normalized_segments = _normalize_incoming_segments(segments)
    if not normalized_segments or len(normalized_segments) > MAX_COMMIT_SEGMENTS:
        raise HeldUnitValidationError('invalid_segments', '1..500 non-empty transcript segments required')

    # Step 1: Read and validate ownership + state of every unit before any write.
    def _load_units(tx: Any) -> dict[str, dict[str, Any] | None]:
        return {seg_id: tx.get('jobs', seg_id) for seg_id in unique_ids}

    loaded: dict[str, dict[str, Any] | None] = store.run(_load_units)
    jobs: list[tuple[str, dict[str, Any]]] = []
    for seg_id in unique_ids:
        job = loaded.get(seg_id)
        if not job or job.get('owner_id') != uid:
            raise HeldUnitNotFound('held_unit_not_found')
        jobs.append((seg_id, job))

    # Idempotent replay: all requested units were already committed locally under one conversation.
    existing_replay_cids = {job.get('local_replay_conversation_id') for _, job in jobs}
    if len(existing_replay_cids) == 1:
        replayed_cid = next(iter(existing_replay_cids))
        if isinstance(replayed_cid, str) and replayed_cid:
            # The fence is only an acknowledgement while the conversation it
            # points at is still visible; never report a deleted row as committed.
            if not replay_conversation_visible(uid, replayed_cid):
                raise HeldUnitNotFound('target_conversation_not_found')
            return HeldLocalCommitOutcome(
                conversation_id=replayed_cid,
                outcome='already_committed',
                committed_segment_ids=list(unique_ids),
                rejoined_existing=any(_job_record_origin(job) for _, job in jobs) or bool(target_conversation_id),
                home_visible=True,
            )

    # Reject units already transcribed on server or no longer held.
    for seg_id, job in jobs:
        state = job.get('state')
        if state == 'committed':
            raise HeldUnitConflict(
                'already_processed_on_server',
                conversation_id=job.get('conversation_id'),
            )
        if state != ALLOWANCE_HELD or job.get('local_replay_conversation_id'):
            raise HeldUnitConflict('unit_not_held')

    # Resolve live-lane target conversation (59->17 case) and forbid mixing multiple targets.
    live_targets = {
        job.get('conversation_id')
        for _, job in jobs
        if _job_record_origin(job) and isinstance(job.get('conversation_id'), str) and job.get('conversation_id')
    }
    if len(live_targets) > 1:
        raise HeldUnitValidationError(
            'mixed_target_conversations', 'cannot commit units from multiple live conversations'
        )
    inferred_target = next(iter(live_targets)) if live_targets else None
    if target_conversation_id and inferred_target and target_conversation_id != inferred_target:
        raise HeldUnitValidationError(
            'target_conversation_mismatch', 'target_conversation_id disagrees with live-lane unit target'
        )
    effective_target = target_conversation_id or inferred_target

    # Derive default capture bounds from the held units when caller omitted them.
    capture_starts = [float(job['capture_at']) for _, job in jobs if job.get('capture_at')]
    capture_ends = [
        float(job['capture_at']) + float(job.get('duration_seconds') or 0.0) for _, job in jobs if job.get('capture_at')
    ]
    effective_start = started_at or (
        datetime.fromtimestamp(min(capture_starts), timezone.utc) if capture_starts else None
    )
    effective_end = finished_at or (datetime.fromtimestamp(max(capture_ends), timezone.utc) if capture_ends else None)

    kept = [(seg_id, job) for seg_id, job in jobs if artifacts is not None and _keeps_audio(job)]
    if kept and not users_db.get_user_private_cloud_sync_enabled(uid):
        kept = []

    # Step 2: Persist / rejoin conversation FIRST. Any error leaves server held jobs untouched.
    rejoin_fn = persist_rejoin or default_persist_rejoin
    create_fn = persist_create or default_persist_create
    invalidate_fn = invalidate_cache or _invalidate_held_summary_cache
    if effective_target:
        try:
            persisted = rejoin_fn(
                uid,
                effective_target,
                normalized_segments,
                unique_ids,
                language=language,
                started_at=effective_start,
                finished_at=effective_end,
            )
        except HeldUnitNotFound as exc:
            if inferred_target and exc.code == 'target_conversation_not_found':
                _retire_deleted_target_units(store, uid, inferred_target, unique_ids, invalidate_fn, now)
            raise
        rejoined_existing = True
    else:
        persisted = create_fn(
            uid,
            client_session_id,
            normalized_segments,
            unique_ids,
            language=language,
            started_at=effective_start,
            finished_at=effective_end,
            private_cloud_sync_enabled=bool(kept),
        )
        rejoined_existing = False

    conversation_id = persisted['conversation_id']
    if kept:
        store_replay_audio(uid, conversation_id, kept, artifacts)
    commit_now = time.time() if now is None else now

    # Step 3: Atomically supersede the committed allowance_held units so server cannot double-process them.
    def _supersede(tx: Any) -> int:
        # Conversation persistence is outside this transaction. A competing
        # settlement must never turn a partial fence into a full acknowledgement.
        pending = []
        key = owner_key_for(uid)
        for seg_id in unique_ids:
            current = tx.get('jobs', seg_id)
            if not current or current.get('owner_id') != uid:
                raise HeldUnitNotFound('held_unit_not_found')
            if current.get('local_replay_conversation_id') == conversation_id:
                continue
            if current.get('local_replay_conversation_id') or current.get('state') != ALLOWANCE_HELD:
                raise HeldUnitConflict('unit_not_held', conversation_id=current.get('conversation_id'))
            pending.append((seg_id, current))

        released = len(pending)
        hold = tx.get(ALLOWANCE_OWNERS, key) if pending else None
        for seg_id, current in pending:
            updated = {
                **current,
                'state': FENCED_STATE,
                'token': '',
                'lease_until': 0.0,
                'merge_pending': False,
                'next': '',
                'privacy_blocked_at': commit_now,
                'privacy_blocked_reason': BatchPrivacyReason.OWNER_CANCELLED.value,
                'owner_cancelled_at': commit_now,
                'owner_cancelled_from': ALLOWANCE_HELD,
                'local_replayed_at': commit_now,
                'local_replay_conversation_id': conversation_id,
                'local_replay_session_id': client_session_id,
            }
            tx.put('jobs', seg_id, updated)
        if hold:
            hold['held_count'] = max(0, int(hold.get('held_count') or 0) - released)
            hold['active'] = hold['held_count'] > 0
            tx.put(ALLOWANCE_OWNERS, key, hold)
        return released

    store.run(_supersede)
    invalidate_fn(uid)

    return HeldLocalCommitOutcome(
        conversation_id=conversation_id,
        outcome='committed',
        committed_segment_ids=list(unique_ids),
        rejoined_existing=rejoined_existing,
        home_visible=bool(persisted.get('home_visible', True)),
        segment_count=int(persisted.get('segment_count', len(normalized_segments))),
    )
