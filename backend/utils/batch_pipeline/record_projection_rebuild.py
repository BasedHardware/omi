"""Socket-independent playback discovery and bounded original validation; no custody authority."""

import logging
import math
import time
from typing import Literal

from prometheus_client import Counter

from config import audio_archive, sync_playback_audio_files
from database import conversations as conversations_db, conversation_tombstones, record_projection_rebuild as jobs
from database._client import get_firestore_client
from utils.conversations.merge_skipped_audio import unreadable_reasons
from utils.other import storage, raw_audio_read
from utils.other.relay_archive_recovery import validated_uncovered_packs
from utils.other.relay_recovery_metrics import SAMPLES
from utils.observability.reasons import ReasonFamily, SyncPlaybackAudioFilesOutcome, reason_label

logger = logging.getLogger(__name__)
SYNC_PLAYBACK_AUDIO_FILES = Counter(
    'omi_sync_playback_audio_files_total',
    'Batch sync uploads projecting their stored chunks into the recording audio_files',
    ['outcome'],
)
SYNC_PLAYBACK_WAKE_KEY = 'sync-playback:'
MISSING_SLACK_SECONDS = 0.5  # Rounding between a chunk's own times and a merged span.


def projection_owner_gone(uid: str, conversation_id: str) -> bool:
    """Deletion intent and hard absence; the cold commit rechecks privacy atomically."""
    if conversation_tombstones.is_deleted(uid, conversation_id):
        return True
    doc = (
        get_firestore_client()
        .collection('users')
        .document(uid)
        .collection('conversations')
        .document(conversation_id)
        .get()
    )
    return not doc.exists


class RawProjectionInvalid(ValueError):
    """Strict validation refused retained raw audio for playback projection."""


def projected_chunks(
    uid, cid, chunks, *, validate_raw=False, diagnostics=None, reuse_manifest_bodies=False, skipped=None
):
    if not audio_archive.admitted(uid, 'READ'):
        return chunks
    if validate_raw:
        bucket = storage.get_private_cloud_sync_bucket()
        try:
            raw = validated_uncovered_packs(bucket, uid, cid, chunks)
        except ValueError as error:
            raise RawProjectionInvalid('strict raw playback validation failed') from error
        if diagnostics is not None:
            diagnostics['samples'] = sum(item['span']['samples'] for item in raw)
        return sorted([*chunks, *raw], key=lambda chunk: chunk['timestamp'])
    packs = storage.list_packs(
        storage.get_private_cloud_sync_bucket(),
        uid,
        cid,
        reuse_manifest_bodies=reuse_manifest_bodies,
        **({'skipped': skipped} if skipped is not None else {}),
    )
    return sorted([*chunks, *raw_audio_read.uncovered_raw_packs(packs, chunks)], key=lambda chunk: chunk['timestamp'])


def discover(
    uid,
    cid,
    *,
    strict_raw=False,
    fallback=None,
    validate_raw=False,
    diagnostics=None,
    reuse_manifest_bodies=False,
    on_listing=None,
    chunks_only=False,
    unreadable: set | None = None,
):
    """Snapshot before LIST; share the full rebuild with pusher's live cache.

    ``unreadable`` receives why stored pieces were left out whose time nothing listed covers.
    """
    owner = conversations_db.get_conversation_raw_snapshot(uid, cid, field_paths=['audio_files', 'deleted'])
    if owner is None or owner.get('deleted'):
        return None
    expected = owner.get('audio_files') or []
    if on_listing is not None:
        on_listing()
        if not chunks_only and audio_archive.admitted(uid, 'READ'):
            on_listing()  # The raw packs are a listing of their own.
    chunks = storage.list_audio_chunks(uid, cid, source_identity=True, include_archive=False)
    if chunks_only:
        files = conversations_db.create_audio_files_from_chunks(uid, cid, listed_chunks=chunks)
        return expected, chunks, files, True
    raw_complete = True
    skipped = [] if unreadable is not None else None
    try:
        listed = (
            projected_chunks(uid, cid, chunks, validate_raw=True, diagnostics=diagnostics)
            if validate_raw
            else projected_chunks(
                uid,
                cid,
                chunks,
                reuse_manifest_bodies=reuse_manifest_bodies and not strict_raw,
                skipped=skipped,
            )
        )
    except Exception:
        if strict_raw:
            raise
        raw_complete, listed = False, chunks
        if fallback is not None:
            fallback(
                component='pusher',
                from_mode='raw_audio',
                to_mode='encoded_audio_projection',
                reason='other',
                outcome='degraded',
            )
    if unreadable is not None and skipped:
        unreadable.update(unreadable_reasons(listed, skipped))
    files = conversations_db.create_audio_files_from_chunks(uid, cid, listed_chunks=listed)
    return expected, chunks, files, raw_complete


def _interval(part):
    """``(start, end)`` pairs of a listed audio file on the capture clock."""
    return [(float(span['start']), float(span['end'])) for span in part.get('chunk_spans') or []]


def missing_seconds(parts, listed) -> float:
    """Seconds of audio in ``parts`` that ``listed`` does not have. Audio without usable times counts as infinite."""
    stamps = {round(float(stamp), 3) for part in listed for stamp in part.get('chunk_timestamps') or []}
    covered = sorted(pair for part in listed for pair in _interval(part))
    missing = 0.0
    for part in parts:
        own = [round(float(stamp), 3) for stamp in part.get('chunk_timestamps') or []]
        if own and stamps.issuperset(own):
            continue  # The same stored pieces.
        spans = _interval(part)
        if not spans:
            return math.inf
        for start, end in spans:
            for left, right in covered:
                if right <= start or left >= end:
                    continue
                missing += max(0.0, left - start)
                start = min(end, right)
            missing += end - start
    return missing


def classify(
    uid: str, cid: str, *, unreadable: set | None = None
) -> Literal['gone', 'empty', 'complete', 'incomplete', 'deferred']:
    """Compare the saved list with stored audio, from object metadata only. The caller checked consent.

    ``unreadable`` receives why a stored piece is in neither the list nor the comparison.
    """
    if not audio_archive.admitted(uid, 'READ'):
        return 'deferred'  # Raw pieces would be invisible, not absent.
    discovery = discover(uid, cid, unreadable=unreadable)
    if discovery is None:
        return 'gone'
    expected, chunks, files, raw_complete = discovery
    if not raw_complete:
        return 'deferred'
    if not files:
        return 'deferred' if chunks else 'complete' if expected else 'empty'
    lost = missing_seconds([file.model_dump() for file in files], expected)
    return 'incomplete' if lost > MISSING_SLACK_SECONDS else 'complete'


def rebuild(
    uid: str, cid: str, *, repair: bool = False
) -> bool | Literal['no_objects', 'unchanged', 'wake_pending', 'too_large', 'would_shorten'] | None:
    """Full metadata rebuild with deletion/privacy and prior projection CAS.

    None retains debt for incomplete discovery. Uncovered originals are decoded
    under fixed budgets; no audio object is created, rewritten or deleted. ``repair`` (the queue job) also updates
    the finished cards' players and refuses a list that would drop audio the saved one has.
    """
    if projection_owner_gone(uid, cid):
        return False
    if not jobs.preflight_projection(uid, cid):
        return None  # Privacy/consent holds forbid original reads and retain debt.
    for _ in range(2):
        diagnostics = {}
        discovery = discover(uid, cid, strict_raw=True, validate_raw=True, diagnostics=diagnostics)
        if discovery is None:
            return False
        expected, chunks, files, _ = discovery
        if not files:
            return 'no_objects' if not chunks and audio_archive.admitted(uid, 'READ') else None
        payload = [af.model_dump() for af in files]
        if repair and missing_seconds(expected, payload) > MISSING_SLACK_SECONDS:
            return 'would_shorten'
        try:
            applied = jobs.apply_projection(
                uid,
                cid,
                {'audio_files': payload},
                expected_audio_files=expected,
                skip_unchanged=True,
                cards=repair,
            )
            if applied is True:
                SAMPLES.labels(stage='recovered').inc(diagnostics.get('samples', 0))
            return applied
        except conversations_db.AudioFilesChanged:
            continue
    raise RuntimeError('audio projection refresh exhausted')


def project_sync_playback(
    uid: str, cid: str, *, recording: bool, on_listing=None, chunks_only=False, guard=None
) -> str:
    """Turn the chunks a batch sync upload stored into the row's ``audio_files``.

    Pusher does this for the live lane and the legacy sync finalizer did it for legacy sync; the batch
    lane stored chunks without it, so a v3 card built from a sync recording had no player
    (``v3/planner.py`` reads ``recording.audio_files``). The prior-projection CAS keeps a concurrent
    pusher or an earlier part from being overwritten. The assignment's v3 wake ran before the chunks
    existed, so a changed recording is woken again under its own task name. Consent is checked before
    any object is listed. A hold, a partial listing or a lost CAS leaves cold repair debt
    unless the saver supplies a quiet guard. Returns a closed outcome label.
    """
    from database.conversations import audio_files_revision

    def defer():
        # A quiet saver must never schedule a repair which can wake the builder.
        if guard is None:
            jobs.mark_due(uid, cid)

    if not jobs.preflight_projection(uid, cid):
        # Consent, privacy or deletion forbids even listing the owner's objects; cold repair rechecks later.
        defer()
        return 'held'
    for _ in range(2):
        discovery = discover(
            uid,
            cid,
            **({'on_listing': on_listing} if on_listing is not None else {}),
            **({'chunks_only': True} if chunks_only else {}),
        )
        if discovery is None:
            return 'gone'
        expected, _, files, raw_complete = discovery
        if not files:
            return 'no_chunks'
        if not raw_complete:
            # A failed pack listing is partial coverage: never project it as the row's playback.
            defer()
            return 'deferred'
        payload = [af.model_dump() for af in files]
        if audio_files_revision(payload) == audio_files_revision(expected):
            if recording:
                _wake_v3(uid, cid)  # A replay after a lost wake still owes the card its pieces.
            return 'unchanged'
        try:
            applied = jobs.apply_projection(
                uid,
                cid,
                {'audio_files': payload},
                expected_audio_files=expected,
                **({'guard': guard} if guard is not None else {}),
                **({'chunks_only': True} if chunks_only else {}),
            )
        except conversations_db.AudioFilesChanged:
            continue
        if applied is False:
            return 'gone'
        if applied == 'too_large':
            # Not debt: listing again finds the same pieces. The count and this line say how often it happens.
            logger.warning('event=sync_playback_audio_files outcome=too_large parts=%d', len(payload))
            return 'too_large'
        if applied is None:
            # A privacy hold wrote nothing, or the write committed while a live producer still holds the row.
            defer()
        if recording:
            _wake_v3(uid, cid)
        return 'applied' if applied else 'deferred'
    defer()
    return 'deferred'


def _wake_v3(uid: str, cid: str, *, attempts: int = 3) -> None:
    """The audio_files write is committed: retry the wake as ``committed_sync_assignment`` does, then raise."""
    from utils.conversations.v3 import triggers as v3_triggers

    for attempt in range(attempts):
        try:
            v3_triggers.changed(uid, cid, source='playback_rebuild', wake_key=SYNC_PLAYBACK_WAKE_KEY + cid)
            return
        except Exception:
            if attempt + 1 == attempts:
                raise
            time.sleep(0.2 * (2**attempt))


def persist_sync_playback(uid: str, cid: str, row: dict, *, on_listing=None, chunks_only=False) -> str | None:
    """Best effort once the chunks are durable: a failure leaves cold repair debt and never raises.

    Returns the outcome, None when nothing is to be listed. Nothing drains the debt in production, so a caller that
    can ask again should do so on ``error``, ``deferred`` and ``held``.
    """
    if not sync_playback_audio_files.enabled() or row.get('v3_derived'):
        return None
    try:
        outcome = project_sync_playback(
            uid, cid, recording=row.get('recording') is True, on_listing=on_listing, chunks_only=chunks_only
        )
    except Exception as error:
        outcome = 'error'
        logger.warning('event=sync_playback_audio_files outcome=error exception_type=%s', type(error).__name__)
        try:
            jobs.mark_due(uid, cid)
        except Exception:
            pass
    SYNC_PLAYBACK_AUDIO_FILES.labels(
        outcome=reason_label(ReasonFamily.SYNC_PLAYBACK_AUDIO_FILES, outcome, SyncPlaybackAudioFilesOutcome)
    ).inc()
    return outcome
