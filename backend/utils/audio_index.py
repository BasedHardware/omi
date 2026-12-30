"""Pull a playback projection from the authenticated source's immutable objects."""

from collections import Counter as Counts
import logging
import time

from prometheus_client import Counter, Histogram

from database import conversations as conversations_db
from database import record_projection_rebuild as jobs
from config import audio_archive
from config.playback_index import read_mode
from database.conversations import AudioFilesChanged
from utils.observability.fallback import record_fallback
from utils.other import storage
from utils.other.playback_identity import PlaybackSourceChanged, resolve_sources
from models.playback_spans import InvalidPackedSpans, unpack_audio_file
from utils.conversations.v3 import triggers as v3_triggers
from utils.other.relay_archive_recovery import validated_uncovered_packs

logger = logging.getLogger(__name__)


def _bounded_exception_type(error: BaseException) -> str:
    name = error.__class__.__name__
    return name if name.replace('_', '').isalnum() and len(name) <= 64 else 'Exception'


ATTEMPTS = Counter(
    'omi_playback_index_derive_total',
    'Completed source index checks',
    ['mode', 'caller', 'outcome'],
)
LATENCY = Histogram(
    'omi_playback_index_derive_seconds',
    'Source discovery and publication latency',
    ['caller'],
    buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 20, 40),
)
RETRY = frozenset({'error', 'partial', 'conflict'})
PUBLISHED = frozenset({'filled', 'grew', 'match', 'unstamped'})
MAX_CARD_SOURCES = 4
LISTING_BUDGET_SECONDS = 8.0


def list_sources(uid, cid, *, deadline=None):
    remaining = LISTING_BUDGET_SECONDS if deadline is None else max(0.0, deadline - time.monotonic())
    if remaining <= 0:
        raise TimeoutError('playback index listing budget exhausted')
    encoded = storage.list_audio_chunks(
        uid,
        cid,
        source_identity=True,
        include_archive=False,
        timeout=min(3.0, remaining),
        deadline=time.monotonic() + remaining,
        max_count=4096,
    )
    if not audio_archive.admitted(uid, 'READ'):
        return encoded
    raw = validated_uncovered_packs(storage.get_private_cloud_sync_bucket(), uid, cid, encoded)
    return sorted([*encoded, *raw], key=lambda chunk: chunk['timestamp'])


def _unpacked(part):
    try:
        return unpack_audio_file(part) if isinstance(part, dict) else part
    except InvalidPackedSpans:
        return None


def _coverage(files):
    timestamps = Counts()
    spans = []
    for raw in files or ():
        part = _unpacked(raw)
        if part is None:
            continue
        timestamps.update(part.get('chunk_timestamps') or ())
        for span in part.get('chunk_spans') or ():
            if isinstance(span, dict):
                spans.append((span.get('start'), span.get('end')))
            else:
                spans.append(span)
    return timestamps, tuple(sorted(spans, key=lambda item: (item[0] is None, item)))


def compare(stored, files, sources):
    """Compare source coverage, not part counts. Legacy unstamped rows are not lost."""
    if not stored:
        return 'filled' if files else 'no_objects'

    stored_parts = [_unpacked(part) for part in stored]
    derived_parts = [_unpacked(part) for part in files]
    if any(part is None for part in stored_parts):
        return 'lost'
    stored_parts = [part for part in stored_parts if part is not None]
    previous, previous_spans = _coverage(stored_parts)
    current, current_spans = _coverage(derived_parts)
    stamped = all(part.get('source_fingerprint') for part in stored_parts)

    def identity(part):
        return (
            part.get('source_fingerprint'),
            tuple(part.get('chunk_timestamps') or ()),
            part.get('duration'),
            tuple(
                (span.get('start'), span.get('end')) if isinstance(span, dict) else span
                for span in (part.get('chunk_spans') or ())
            ),
            part.get('playback_start'),
        )

    if [identity(part) for part in stored_parts] == [identity(part) for part in derived_parts]:
        return 'match'
    if previous == current and previous_spans == current_spans:
        if not stamped:
            return 'unstamped'
        try:
            for part in stored_parts:
                resolve_sources(part, sources)
        except (PlaybackSourceChanged, KeyError, TypeError, ValueError):
            return 'lost'
        return 'match'
    if previous and previous < current:
        if not stamped:
            return 'grew'
        try:
            for part in stored_parts:
                resolve_sources(part, sources)
        except (PlaybackSourceChanged, KeyError, TypeError, ValueError):
            return 'lost'
        return 'grew'
    if not stamped:
        return 'unstamped'
    return 'lost'


def refresh(uid, cid, mode, caller, *, card_id=None, rearm=False, owner=None, deadline=None):
    """Return the disposition and only committed or previously stored metadata.

    DESIGN: Implicit state is the process-local demand admission and cooldown.
    Neither authorizes a write. Shadow never mutates or wakes the planner.
    Serve writes only a fill or verified growth under the privacy transaction.
    """
    outcome, result = 'error', []
    try:
        for _ in range(2):
            row, generation = owner or jobs.index_owner(uid, cid)
            owner = None
            if (
                jobs.source_publication_held(row)
                or jobs.is_index_card(row)
                or (
                    card_id
                    and not (
                        row.get('recording')
                        and any(c.get('conversation_id') == card_id for c in row.get('claims') or ())
                    )
                )
            ):
                outcome = 'held'
                result = row.get('audio_files') or []
                break
            try:
                sources = list_sources(uid, cid, deadline=deadline)
            except (ValueError, TimeoutError):
                outcome = 'partial'
                result = row.get('audio_files') or []
                break
            files = [
                part.model_dump()
                for part in conversations_db.create_audio_files_from_chunks(uid, cid, listed_chunks=sources)
            ]
            prior = row.get('audio_files') or []
            comparison = compare(prior, files, sources)
            if mode == 'serve' and comparison in {'filled', 'grew'}:
                try:
                    result = jobs.apply_index(uid, cid, row, generation, files)
                except AudioFilesChanged:
                    outcome = 'conflict'
                    continue
            else:
                result = prior
            outcome = comparison
            if (
                mode == 'serve'
                and row.get('recording')
                and (outcome in {'filled', 'grew'} or (rearm and outcome in {'match', 'unstamped'}))
            ):
                try:
                    jobs_wake(uid, cid)
                except Exception:
                    record_fallback(
                        component='audio_merge',
                        from_mode='v3_wake',
                        to_mode='stored_index',
                        reason='enqueue_failed',
                        outcome='degraded',
                    )
                    try:
                        jobs.mark_due(uid, cid)
                    except Exception:
                        record_fallback(
                            component='audio_merge',
                            from_mode='v3_wake',
                            to_mode='durable_repair',
                            reason='other',
                            outcome='degraded',
                        )
            break
    except jobs.IndexUnavailable as error:
        outcome = error.outcome
    except Exception as error:
        logger.warning('event=playback_index operation=refresh exception_type=%s', _bounded_exception_type(error))
        outcome = 'error'
    if mode == 'serve' and outcome not in PUBLISHED and outcome not in {'no_objects', 'held', 'gone'}:
        try:
            jobs.mark_due(uid, cid)
        except Exception:
            record_fallback(
                component='audio_merge',
                from_mode='playback_index_serve',
                to_mode='durable_repair',
                reason='other',
                outcome='degraded',
            )
    ATTEMPTS.labels(mode, caller, outcome).inc()
    return outcome, result


def jobs_wake(uid, cid):
    v3_triggers.changed(uid, cid, source='playback_rebuild', wake_key='sync-playback:' + cid)


def warm(uid, cid, caller):
    """Serve-mode write-time warmup. Artifact callers only see authoritative files."""
    outcome, files = refresh(uid, cid, 'serve', caller)
    if outcome in PUBLISHED:
        return files
    return files or []


def warm_or_rebuild_sync(uid, cid, *, db=None):
    if read_mode() == 'serve':
        return warm(uid, cid, 'sync')
    return (db or conversations_db).rebuild_playback_list(uid, cid, caller='sync_finalize')


def check_open(uid, cid, mode, caller, missing_pieces=True):
    with LATENCY.labels(caller).time():
        return _check_open(uid, cid, mode, caller, missing_pieces)


def _check_open(uid, cid, mode, caller, missing_pieces):
    """A card owns windows; only its claimed recordings can gain source files."""
    try:
        row, generation = jobs.index_owner(uid, cid)
        if jobs.is_index_card(row):
            recording_ids = row.get('v3_recording_ids')
            ids = list(
                dict.fromkeys(
                    rid
                    for rid in (recording_ids if isinstance(recording_ids, list) else ())
                    if isinstance(rid, str) and rid and '/' not in rid and rid != cid
                )
            )
            if not ids:
                piece_ids = []
                for piece in row.get('recording_pieces') or ():
                    if not isinstance(piece, dict):
                        continue
                    rid = piece.get('recording_id')
                    if isinstance(rid, str) and rid and '/' not in rid:
                        piece_ids.append(rid)
                ids = list(dict.fromkeys(piece_ids))
            if len(ids) > MAX_CARD_SOURCES:
                start = int(time.time() // 900) * MAX_CARD_SOURCES % len(ids)
                ids = ids[start:] + ids[:start]
            deadline = time.monotonic() + LISTING_BUDGET_SECONDS
            outcomes = []
            for rid in ids[:MAX_CARD_SOURCES]:
                if time.monotonic() >= deadline:
                    ATTEMPTS.labels(mode, caller, 'partial').inc()
                    return 'partial'
                outcomes.append(
                    refresh(uid, rid, mode, caller, card_id=cid, rearm=missing_pieces, deadline=deadline)[0]
                )
            if any(item in RETRY for item in outcomes):
                outcome = 'partial'
            elif any(item == 'no_objects' for item in outcomes):
                outcome = 'no_objects'
            else:
                outcome = 'card'
            ATTEMPTS.labels(mode, caller, outcome).inc()
            return outcome
        return refresh(uid, cid, mode, caller, owner=(row, generation))[0]
    except jobs.IndexUnavailable as error:
        outcome = error.outcome
    except Exception as error:
        logger.warning('event=playback_index operation=check_open exception_type=%s', _bounded_exception_type(error))
        outcome = 'error'
    ATTEMPTS.labels(mode, caller, outcome).inc()
    return outcome
