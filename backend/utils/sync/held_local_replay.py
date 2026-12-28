"""Owner-authenticated local replay of allowance-held batch units (backend-sync and live-lane rejoin).

Allows an authenticated owner who chose local on-device transcription to list their own
``allowance_held`` batch units, fetch decrypted WAV bytes from staging without mutating
held state, and atomically commit locally transcribed segments into either a deterministic
new conversation (``backend-sync`` units) or the existing target conversation (live-lane
``record_origin`` units, deduplicated and rendered visible on Home).

Constraints upheld:
- Cross-account denial: every read, audio fetch, and commit enforces ``job['owner_id'] == uid``
  and returns 404 on mismatch without leaking foreign unit existence.
- Byte preservation: audio downloads never mutate held jobs; new rows persist before release.
  Rejoins write the text and release held units in one transaction.
- Owner deletions: a line that touches a deleted interval is dropped. With no conversation left from before the last
  delete, so is every line recorded before it. What remains becomes a conversation of its own, and the recording is not
  written: a deleted part stays hidden and its erasure stays due. The same holds after that erasure. A request with
  nothing left retires its units for good.
- Idempotency & duplicate prevention: repeat commits with the same ``client_session_id`` or
  already-committed ``segment_ids`` return ``already_committed`` with the original conversation id,
  and live-lane rejoins deduplicate overlapping/repeated segments deterministically.
- No quota or billing changes: never grants server STT credits or triggers server ASR.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import time
from typing import Any, Callable, Iterable, Literal
import uuid

from config.batch_idle_backlog import trustworthy_capture
from config.capture_retention import RETAINED_AT
from database import conversation_tombstones, home_visibility_index, recurring_voice_privacy
from database.conversation_effect_fence import (
    ConversationEffectFenced,
    require_active_account,
    require_conversation_not_tombstoned,
)
from database import conversations as conversations_db
from database import redis_db
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason
from database.batch_pipeline_recovery import retire_deleted_held_units, stage_held_release
from database.batch_pipeline_shadow_hook import mirror_refresh
from database.batch_pipeline_store import FirestoreTransaction, defer_held_rejoin, held_replay_snapshot
from database.conversation_disclosure import instant, project_intervals
from database.recording_cuts import owner_deletions, written_by_merge
from models.conversation import Conversation
from models.conversation_enums import ConversationSource
from models.structured import Structured
from models.transcript_segment import TranscriptSegment
from utils.batch_pipeline.contracts import WorkItem
from utils.conversations import lifecycle as conversation_lifecycle
from utils.conversations.cloud_sync import setting_at_creation
from utils.conversations.lifecycle_clocks import utc
from utils.conversations.recorded_time import write_span
from utils.metrics import HELD_REPLAY_DELETED_TEXT
from utils.observability.fallback import record_fallback
from utils.other.owned_paths import is_sync_path_segment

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


class _OwnerDeletedText(HeldUnitNotFound):
    """Every line of the request lies in what the owner deleted."""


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
    # Only incoming lines are replay candidates. Two stored speakers can
    # already have separate lines with the same words and rounded times.
    merged = [dict(line) for line in existing if isinstance(line, dict)]
    seen = {_segment_dedupe_key(line) for line in merged}
    for raw in incoming:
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


def _separate_id(uid: str, recording_id: str, segment_ids: Iterable[str]) -> str:
    """Where the lines of these units go when they cannot join a recording its owner deleted from.

    The units name it, not the client session: a repeat from another phone or after a reinstall finds the same one.
    """
    return deterministic_conversation_id(uid, ':'.join([recording_id, *sorted(set(segment_ids))]))


@dataclass(frozen=True)
class _ReplayWrite:
    conversation_id: str
    segment_count: int
    source: dict[str, Any] | None = None
    patch: dict[str, Any] | None = None
    left_out: bool = False
    released: bool = False


def _validated_target_id(cid: Any) -> str:
    if (
        not isinstance(cid, str)
        or not cid.strip()
        or not is_sync_path_segment(cid)
        or len(cid.encode()) > 256
        or (cid.startswith('__') and cid.endswith('__'))
    ):
        raise HeldUnitValidationError('invalid_target_conversation_id')
    return cid


def _require_target(uid: str, cid: str, row: dict[str, Any]) -> None:
    if row.get('id', cid) != cid or any(row.get(key, uid) != uid for key in ('owner_uid', 'owner_id', 'uid')):
        raise HeldUnitNotFound('held_unit_not_found')
    if row.get('status') != 'completed' or RETAINED_AT in row or row.get('sync_merged_into'):
        raise HeldUnitConflict('replay_not_persisted')


def _outside(segments: list[Any], spans: list[Any], origin: datetime | None, early: float = 0.0) -> list[Any]:
    """The lines that touch none of ``spans``, by the rule transcripts are shown with. Offsets count from ``origin``,
    or from up to ``early`` seconds before it: then a line stays only if it touches nothing in either case."""
    if not spans or not segments:
        return segments
    # A line can be a single instant. It still lies inside or outside.
    numbered = [
        {'id': n, 'start': s['start'], 'end': max(s['end'], s['start'] + 0.001) + early} for n, s in enumerate(segments)
    ]
    first = origin - timedelta(seconds=early) if origin else None
    shown = project_intervals({'started_at': first, 'transcript_segments': numbered}, spans)
    if shown.incomplete:  # Times that cannot be compared: neither published nor taken for deleted.
        raise HeldUnitConflict('replay_not_persisted')
    return [segments[line['id']] for line in shown.row['transcript_segments']] if shown.row else []


def _is_purged(row: dict[str, Any]) -> bool:
    """A recording whose sound was erased because every conversation of it was deleted. It keeps what was deleted."""
    return bool(row.get('recording') and row.get('deleted') and row.get('v3_audio_erased'))


def _in_doubt(lines: list[Any], spans: list[Any], origin: datetime, early: float) -> bool:
    """Whether one of ``lines``, spoken up to ``early`` seconds before it says, may lie outside every deleted interval.
    It does not if one interval touches it at the first and at the last of these moments, and so at all between."""
    joined: list[dict[str, datetime]] = []  # Two that meet leave no room between them.
    for start, end in sorted((instant(span['start']), instant(span['end'])) for span in spans):
        if joined and start <= joined[-1]['end']:
            joined[-1]['end'] = max(joined[-1]['end'], end)
        else:
            joined.append({'start': start, 'end': end})
    for span in joined:
        outside = {
            id(line) for at in (origin, origin - timedelta(seconds=early)) for line in _outside(lines, [span], at)
        }
        lines = [line for line in lines if id(line) in outside]
    return bool(lines)


def _mark(client: Any, uid: str, cid: str, transaction: Any = None) -> dict[str, Any] | None:
    """A deletion mark. One that does not say when counts from the moment it was written, as in ``owner_deletions``."""
    marks = client.collection('users').document(uid).collection(conversation_tombstones.COLLECTION)
    mark = marks.document(cid).get(transaction=transaction)
    if not mark.exists:
        return None
    row = mark.to_dict() or {}
    return row if isinstance(row.get('deleted_at'), datetime) else {**row, 'deleted_at': mark.create_time}


def _deletions(
    client: Any, uid: str, rid: str, recording: dict[str, Any], transaction: Any = None
) -> tuple[list[Any], Any, Any]:
    """``(intervals, until, unsure)``: see ``owner_deletions``. Who deleted what lies between the last two is not known."""
    try:
        spans, until = owner_deletions(client, uid, recording, transaction)
        if not _is_purged(recording):
            return spans, until, None
        mark = _mark(client, uid, rid, transaction)
        if until is None or mark is None or written_by_merge(mark):
            raise ValueError('unknown_deleted_interval')
        return spans, until, None if mark.get('by_audio_purge') else max(until, mark['deleted_at'])
    except (AttributeError, KeyError, TypeError, ValueError) as error:  # Not known what was deleted.
        raise HeldUnitConflict('replay_not_persisted') from error


def _without_deleted(
    recording: dict[str, Any],
    deletions: tuple[list[Any], Any, Any],
    incoming: list[dict[str, Any]],
    origin: datetime | None,
    early: float | None = 0.0,
) -> list[dict[str, Any]]:
    """The incoming lines the owner did not delete. ``early``: see ``_outside``; None if their time is not known.
    A line that only perhaps was deleted is neither stored nor dropped: the units stay held."""
    spans, until, unsure = deletions
    if early is None:
        raise HeldUnitConflict('replay_not_persisted')
    if until and recording.get('v3_pending'):  # The builder may still make another conversation of it.
        raise HeldUnitConflict('replay_not_persisted')
    first = origin - timedelta(seconds=early) if origin else None
    if until and first and first < until:
        spans = [*spans, {'start': first, 'end': until}]
    kept = _outside(incoming, spans, origin, early)
    if early and origin:
        clear = {id(line) for line in kept}
        if _in_doubt([line for line in incoming if id(line) not in clear], spans, origin, early):
            raise HeldUnitConflict('replay_not_persisted')
    if not kept:
        raise _OwnerDeletedText('target_conversation_not_found')
    if unsure and first and any(first + timedelta(seconds=line['start']) < unsure for line in kept):
        raise HeldUnitConflict('replay_not_persisted')
    return kept


def _owner_deleted(client: Any, uid: str, cid: str, incoming: list[dict[str, Any]], origin: datetime | None) -> bool:
    """Whether the owner deleted this conversation after the last of these lines began."""
    mark = _mark(client, uid, cid)
    if mark is None or written_by_merge(mark) or mark.get('by_audio_purge'):
        return False
    if origin is None:  # The lines have no time.
        return False
    return origin + timedelta(seconds=max(line['start'] for line in incoming)) < mark['deleted_at']


def _current_target(
    tx: FirestoreTransaction, uid: str, cid: str, *, purged: bool = False
) -> tuple[dict[str, Any], datetime | None]:
    """The conversation as it is now. With ``purged`` also a recording that has only its deletions left."""
    snapshot = held_replay_snapshot(tx, uid, cid)
    row = snapshot.to_dict()
    purged = purged and _is_purged(row or {})
    try:
        require_active_account(tx.transaction, tx.client, uid)
        if not purged:
            require_conversation_not_tombstoned(tx.transaction, tx.client, uid, cid)
    except ConversationEffectFenced as error:
        raise HeldUnitNotFound('target_conversation_not_found') from error
    if not row or conversations_db.is_soft_deleted(row) and not purged:
        raise HeldUnitNotFound('target_conversation_not_found')
    _require_target(uid, cid, row)
    return row, snapshot.update_time


def _save_apart(
    uid: str,
    recording_id: str,
    client_session_id: str,
    incoming: list[dict[str, Any]],
    kept: list[dict[str, Any]],
    segment_ids: tuple[str, ...],
    *,
    language: str,
    started_at: datetime,
    early: float | None,
    locked: bool,
    release: Callable[[Any, str, dict[str, Any]], None],
    firestore_client: Any,
) -> _ReplayWrite:
    """Store ``kept`` as a conversation of its own and ``release`` the units with it, if the owner deleted nothing more
    meanwhile. Were the units released later, a failure in between would leave their words stored and still held."""
    cid = _separate_id(uid, recording_id, segment_ids)

    def authorize(transaction: Any) -> None:
        # A delete writes its mark, not always the recording, so the recording's version cannot show it.
        tx = FirestoreTransaction(firestore_client, '', transaction)
        recording, _ = _current_target(tx, uid, recording_id, purged=True)
        deletions = _deletions(firestore_client, uid, recording_id, recording, transaction)
        if (
            _without_deleted(recording, deletions, incoming, started_at, early) != kept
            or bool(recording.get('is_locked')) != locked
        ):
            raise HeldUnitConflict('replay_not_persisted')
        release(transaction, cid, recording)

    # The conversation is as long as its own lines. It does not span what was deleted.
    first, last = min(s['start'] for s in kept), max(s['end'] for s in kept)
    lines = [{**s, 'start': s['start'] - first, 'end': s['end'] - first} for s in kept]
    data = _new_conversation(
        uid,
        cid,
        client_session_id,
        dedupe_and_merge_segments([], lines),
        segment_ids,
        language=language,
        started_at=started_at + timedelta(seconds=first),
        finished_at=started_at + timedelta(seconds=last),
    )
    data['is_locked'] = locked  # Locked speech does not open because a part of its recording was deleted.
    if not conversation_lifecycle.create_completed_conversation(uid, data, idempotent=True, authorize=authorize):
        raise HeldUnitConflict('replay_not_persisted')  # The same request got here first. The next one is told so.
    return _ReplayWrite(cid, len(kept), left_out=len(kept) < len(incoming), released=True)


def _prepare_rejoin(
    uid: str,
    target_conversation_id: str,
    client_session_id: str,
    incoming_segments: list[dict[str, Any]],
    segment_ids: tuple[str, ...],
    *,
    language: str,
    started_at: datetime | None,
    finished_at: datetime | None,
    firestore_client: Any,
    release: Callable[[Any, str, dict[str, Any]], None] | None = None,
    group_start: datetime | None = None,
    early: float | None = 0.0,
) -> _ReplayWrite:
    """Prepare a patch from one snapshot. No writes or lifecycle effects before settlement.

    A recording its owner deleted from takes no patch. Its lines are stored apart, and that settles the units.
    """
    conv = conversations_db.get_conversation(
        uid, target_conversation_id, firestore_client=firestore_client, include_transcript_decode_status=True
    )
    if not conv or conversations_db.is_soft_deleted(conv) and not _is_purged(conv):
        raise HeldUnitNotFound('target_conversation_not_found')

    _require_target(uid, target_conversation_id, conv)
    deletions = _deletions(firestore_client, uid, target_conversation_id, conv)
    if deletions[0]:
        # Without a time the lines cannot be compared with the deleted intervals. Without ``release`` this is a
        # conversation made from the phone's own text, which has none.
        if started_at is None or release is None:
            raise HeldUnitConflict('replay_not_persisted')
        return _save_apart(
            uid,
            target_conversation_id,
            client_session_id,
            incoming_segments,
            _without_deleted(conv, deletions, incoming_segments, started_at, early),
            segment_ids,
            language=language,
            started_at=started_at,
            early=early,
            locked=bool(conv.get('is_locked')),
            release=release,
            firestore_client=firestore_client,
        )
    # Corrections anchor to original segment positions. A projected transcript
    # cannot be sorted or deduplicated back into the captured speech.
    if (
        conv.get('has_transcript_corrections')
        or conv.get('updated_at') is None
        or not conv.get('_recovery_transcript_decoded')
    ):
        raise HeldUnitConflict('replay_not_persisted')
    # The phone measures every batch from the replay group's first capture.
    # Without an explicit origin, legacy offsets already use the target clock.
    live_start = utc(conv.get('started_at'))
    group_start = utc(group_start)
    if group_start is not None and live_start is not None:
        offset = (group_start - live_start).total_seconds()
        # Copies: the caller still compares its own lines with the owner's deletes.
        incoming_segments = [
            {**line, 'start': line['start'] + offset, 'end': line['end'] + offset} for line in incoming_segments
        ]
        for line in incoming_segments:
            if line['start'] < 0:
                line['audio_alignment'] = 'unplaced'
                line['audio_capture_run'] = None
    existing_units = set(conv.get('local_replay_unit_ids') or [])
    merged = dedupe_and_merge_segments(conv.get('transcript_segments') or [], incoming_segments)
    patch: dict[str, Any] = {
        'transcript_segments': merged,
        'local_replay_unit_ids': sorted(existing_units.union(segment_ids)),
        'discarded': False,
        'recording': False,
        'home_hidden': False,
        'home_hidden_reason': None,
        'has_content': True,
        'summary_output_present': True,
    }
    if not conv.get('language'):
        patch['language'] = language
    if started_at and not conv.get('started_at'):
        patch['started_at'] = started_at
    # A replay batch can end before speech already saved by another batch.
    prior_end = utc(conv.get('finished_at'))
    replay_end = utc(finished_at)
    if replay_end and (not prior_end or replay_end > prior_end):
        patch['finished_at'] = replay_end
    return _ReplayWrite(target_conversation_id, len(merged), conv, patch)


def _stage_rejoin(tx: FirestoreTransaction, uid: str, plan: _ReplayWrite) -> None:
    cid = plan.conversation_id
    current, revision = _current_target(tx, uid, cid)
    if (
        plan.source is None
        or revision != plan.source['updated_at']
        or plan.patch is None
        or current.get('has_transcript_corrections')
    ):
        raise HeldUnitConflict('replay_not_persisted')
    # A delete writes its mark, not always the recording. The next attempt stores its lines apart.
    if _deletions(tx.client, uid, cid, plan.source, tx.transaction)[0]:
        raise HeldUnitConflict('replay_not_persisted')

    patch = dict(plan.patch)
    merged = patch['transcript_segments']
    patch.update(write_span({**plan.source, **patch}, arrival_at=datetime.now(timezone.utc)))

    # The Home commit hook invalidates transcript-only updates. Carry the two
    # stored leaves, never a projected user title or the entire structured map.
    structured = current.get('structured') or {}
    title, overview = structured.get('title'), structured.get('overview')
    patch['structured.title'] = title if str(title or '').strip() else _fallback_title(merged)
    patch['structured.overview'] = (
        overview if str(overview or '').strip() else ' '.join(s['text'] for s in merged[:3])[:300]
    )

    # Never write the hydrated document back. Preserve the storage codec and
    # recheck revoked speaker links on each attempt without offloading blobs.
    user = tx.client.collection('users').document(uid)
    level = current.get('data_protection_level')
    if level is None:
        profile: dict[str, Any] = user.get(transaction=tx.transaction).to_dict() or {}
        level = profile.get('data_protection_level') or 'enhanced'
        patch['data_protection_level'] = level
    if level not in ('standard', 'enhanced'):
        raise HeldUnitConflict('replay_not_persisted')
    encoded = conversations_db.encode_conversation_for_write(
        uid, {'transcript_segments': merged}, level, allow_offload=False
    )
    encoded['data_protection_level'] = level
    recurring_voice_privacy.filter_processing_write(tx.transaction, user, encoded)
    patch['transcript_segments'] = encoded['transcript_segments']
    patch['transcript_segments_compressed'] = encoded['transcript_segments_compressed']
    defer_held_rejoin(tx, uid, cid, home_visibility_index.stamp(patch, current))


def _new_conversation(
    uid: str,
    cid: str,
    client_session_id: str,
    segments: list[dict[str, Any]],
    segment_ids: tuple[str, ...],
    *,
    language: str,
    started_at: datetime,
    finished_at: datetime,
) -> dict[str, Any]:
    conv_obj = Conversation(
        id=cid,
        created_at=started_at,
        started_at=started_at,
        finished_at=finished_at,
        source=ConversationSource.omi,
        language=language or 'en',
        discarded=False,
        private_cloud_sync_enabled=setting_at_creation(uid),
        structured=Structured(
            title=_fallback_title(segments), overview=' '.join(s['text'] for s in segments[:3])[:300]
        ),
        transcript_segments=[TranscriptSegment(**seg) for seg in segments],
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
    return data


def default_persist_create(
    uid: str,
    client_session_id: str,
    incoming_segments: list[dict[str, Any]],
    segment_ids: tuple[str, ...],
    *,
    language: str,
    started_at: datetime | None,
    finished_at: datetime | None,
    firestore_client: Any = None,
) -> _ReplayWrite:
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
        return _prepare_rejoin(
            uid,
            cid,
            client_session_id,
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
    data = _new_conversation(
        uid,
        cid,
        client_session_id,
        merged_segments,
        segment_ids,
        language=language,
        started_at=start_dt,
        finished_at=end_dt,
    )

    # Never overwrite a concurrent writer or count a refused create as a commit.
    if not conversation_lifecycle.create_completed_conversation(uid, data, idempotent=True):
        raise HeldUnitConflict('replay_not_persisted')
    return _ReplayWrite(cid, len(merged_segments))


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
    persist_create: Callable[..., _ReplayWrite] | None = None,
    invalidate_cache: Callable[[str], None] | None = None,
    now: float | None = None,
) -> HeldLocalCommitOutcome:
    """Commit locally transcribed segments for ``allowance_held`` units, then atomically supersede them.

    Preserves server bytes if conversation write fails. Repeat commits are idempotent.
    """
    unique_ids = tuple(dict.fromkeys(seg_id for seg_id in segment_ids if seg_id))
    if not unique_ids or len(unique_ids) > MAX_COMMIT_UNITS or any(not is_sync_path_segment(key) for key in unique_ids):
        raise HeldUnitValidationError('invalid_segment_ids', '1..100 segment_ids required')
    if not client_session_id or len(client_session_id) > 128:
        raise HeldUnitValidationError('invalid_client_session_id', 'client_session_id required')

    if not is_sync_path_segment(uid):
        raise HeldUnitNotFound('held_unit_not_found')
    if target_conversation_id is not None:
        target_conversation_id = _validated_target_id(target_conversation_id)
    normalized_segments = _normalize_incoming_segments(segments)
    if not normalized_segments or len(normalized_segments) > MAX_COMMIT_SEGMENTS:
        raise HeldUnitValidationError('invalid_segments', '1..500 non-empty transcript segments required')

    # Step 1: Read and validate ownership + state of every unit before any write.
    def _load_units(tx: Any) -> tuple[list[tuple[str, dict[str, Any]]], str | None]:
        jobs: list[tuple[str, dict[str, Any]]] = []
        for seg_id in unique_ids:
            job = tx.get('jobs', seg_id)
            if not job or job.get('owner_id') != uid:
                raise HeldUnitNotFound('held_unit_not_found')
            jobs.append((seg_id, job))

        # A retry acknowledges only a complete, still-valid receipt in the
        # same snapshot as the owner's jobs.
        receipts = {job.get('local_replay_conversation_id') for _, job in jobs}
        if len(receipts) == 1 and (cid := next(iter(receipts))):
            cid = _validated_target_id(cid)
            current, _ = _current_target(tx, uid, cid)
            stored = current.get('local_replay_unit_ids') or ()
            for _, job in jobs:
                targets = {
                    target_conversation_id or cid,
                    job.get('conversation_id') if _job_record_origin(job) else cid,
                }
                if any(cid not in (target, _separate_id(uid, str(target), stored)) for target in targets):
                    raise HeldUnitValidationError('target_conversation_mismatch')
            if not set(unique_ids).issubset(stored):
                raise HeldUnitConflict('replay_not_persisted')
            # A released phone takes only the target it knows for an answer, also when its lines were stored apart.
            origins = [job['conversation_id'] for _, job in jobs if _job_record_origin(job)]
            return jobs, target_conversation_id or next(iter(origins), cid)
        return jobs, None

    jobs, replayed_cid = store.run(_load_units)
    if replayed_cid:
        return HeldLocalCommitOutcome(
            conversation_id=replayed_cid,
            outcome='already_committed',
            committed_segment_ids=list(unique_ids),
            rejoined_existing=any(_job_record_origin(job) for _, job in jobs) or bool(target_conversation_id),
            home_visible=True,
        )

    # Reject units already transcribed on server or no longer held.
    for _, job in jobs:
        state = job.get('state')
        if state == 'committed':
            raise HeldUnitConflict(
                'already_processed_on_server',
                conversation_id=job.get('conversation_id'),
            )
        if state != ALLOWANCE_HELD or job.get('local_replay_conversation_id'):
            raise HeldUnitConflict('unit_not_held')

    # Resolve live-lane target conversation (59->17 case) and forbid mixing multiple targets.
    live_targets = {_validated_target_id(job.get('conversation_id')) for _, job in jobs if _job_record_origin(job)}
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
    commit_now = time.time() if now is None else now
    effective_start = utc(started_at) or (
        datetime.fromtimestamp(min(capture_starts), timezone.utc) if capture_starts else None
    )
    effective_end = utc(finished_at) or (
        datetime.fromtimestamp(max(capture_ends), timezone.utc) if capture_ends else None
    )
    # Older phones count a line's offset from the first unit of the group, but send the start of a later one. So a
    # line can be earlier than the request says, but not earlier than the units it came from. A release can also have
    # replaced a time that was not valid with its own, and the phone took it from the list.
    legacy_clock = client_session_id.startswith('held-live-')
    timed = all(trustworthy_capture(job, commit_now) is not None for _, job in jobs)
    early: float | None = 0.0 if timed else None
    if timed and legacy_clock and effective_start:
        first_line = effective_start.timestamp() + min(line['start'] for line in normalized_segments)
        early = max(0.0, first_line - min(capture_starts))

    # Step 2: Create a standalone conversation or prepare an update to an existing one.
    create_fn = persist_create or default_persist_create
    invalidate_fn = invalidate_cache or _invalidate_held_summary_cache

    def _refuse_deleted(error: HeldUnitNotFound) -> None:
        """Close the units if their owner deleted what they cover. A row that a merge took away is no such proof, nor is
        a mark from before a line began."""
        if not inferred_target or error.code != 'target_conversation_not_found':
            return
        if not isinstance(error, _OwnerDeletedText) and not _owner_deleted(
            store.client, uid, inferred_target, normalized_segments, effective_start if timed else None
        ):
            raise HeldUnitConflict('replay_not_persisted') from error
        if retire_deleted_held_units(store.client, store.namespace, uid, inferred_target, unique_ids, commit_now):
            HELD_REPLAY_DELETED_TEXT.labels(outcome='refused').inc()
            invalidate_fn(uid)

    def receipt(cid: str) -> dict[str, Any]:
        return {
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
            'local_replay_conversation_id': cid,
            'local_replay_session_id': client_session_id,
        }

    released_rows: list[tuple[str, str]] = []

    def release(transaction: Any, cid: str, recording: dict[str, Any]) -> None:
        try:
            released_rows[:] = stage_held_release(
                transaction,
                store.client,
                store.namespace,
                uid,
                str(effective_target),
                unique_ids,
                receipt(cid),
                recording,
            )
        except BatchPrivacyBlocked as error:
            raise HeldUnitConflict('replay_not_persisted') from error
        if not released_rows:
            raise HeldUnitConflict('unit_not_held')

    if effective_target:
        try:
            write = _prepare_rejoin(
                uid,
                effective_target,
                client_session_id,
                normalized_segments,
                unique_ids,
                language=language,
                group_start=None if legacy_clock else started_at,
                early=early,
                started_at=effective_start,
                finished_at=effective_end,
                release=release,
                firestore_client=store.client,
            )
        except HeldUnitNotFound as error:
            _refuse_deleted(error)
            raise
        finally:
            if released_rows:  # Also when the answer to the commit was lost. This copies the rows as they are now.
                mirror_refresh(store.namespace, released_rows)  # A2 shadow: no-op unless shadow mode
        rejoined_existing = write.conversation_id == effective_target
    else:
        write = create_fn(
            uid,
            client_session_id,
            normalized_segments,
            unique_ids,
            language=language,
            started_at=effective_start,
            finished_at=effective_end,
            firestore_client=store.client,
        )
        rejoined_existing = False

    conversation_id = write.conversation_id

    # Step 3: Atomically supersede the committed allowance_held units so server cannot double-process them.
    def _supersede(tx: Any) -> int:
        # Re-read the binding before staging the patch and every receipt together.
        pending: list[tuple[str, dict[str, Any]]] = []
        key = owner_key_for(uid)
        for seg_id, original in jobs:
            current = tx.get('jobs', seg_id)
            if not current or current.get('owner_id') != uid:
                raise HeldUnitNotFound('held_unit_not_found')
            if _job_record_origin(current) != _job_record_origin(original) or (
                _job_record_origin(current) and current.get('conversation_id') != effective_target
            ):
                raise HeldUnitConflict('target_conversation_mismatch')
            if current.get('local_replay_conversation_id') == conversation_id:
                continue
            if current.get('local_replay_conversation_id') or current.get('state') != ALLOWANCE_HELD:
                raise HeldUnitConflict('unit_not_held', conversation_id=current.get('conversation_id'))
            pending.append((seg_id, current))

        released = len(pending)
        hold = tx.get(ALLOWANCE_OWNERS, key) if pending else None
        if write.patch is not None:
            _stage_rejoin(tx, uid, write)
        for seg_id, current in pending:
            tx.put('jobs', seg_id, {**current, **receipt(conversation_id)})
        if hold:
            hold['held_count'] = max(0, int(hold.get('held_count') or 0) - released)
            hold['active'] = hold['held_count'] > 0
            tx.put(ALLOWANCE_OWNERS, key, hold)
        return released

    if not write.released:
        try:
            store.run(_supersede)
        except HeldUnitNotFound as error:
            _refuse_deleted(error)
            raise
    if write.left_out:
        HELD_REPLAY_DELETED_TEXT.labels(outcome='part_left_out').inc()
    invalidate_fn(uid)

    return HeldLocalCommitOutcome(
        conversation_id=effective_target or conversation_id,
        outcome='committed',
        committed_segment_ids=list(unique_ids),
        rejoined_existing=rejoined_existing,
        home_visible=True,
        segment_count=write.segment_count,
    )
