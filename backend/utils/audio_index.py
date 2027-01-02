"""Pull a playback projection from the authenticated source's immutable objects."""

import asyncio
from collections import Counter as Counts
from functools import partial
from itertools import islice
import logging
import time

from google.api_core.exceptions import DeadlineExceeded
from prometheus_client import Counter, Histogram

from database import conversations as conversations_db
from database import record_projection_rebuild as jobs
from config import audio_archive
from config.playback_index import read_mode
from database.audio_timeline import COVERAGE_TOLERANCE_SECONDS, chunk_span
from database.conversations import AudioFilesChanged
from utils.executors import playback_inventory_executor, run_blocking
from utils.other.audio_frame_table import io_timeout
from utils.observability.fallback import record_fallback
from utils.other import raw_audio_read, storage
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
    'Playback index checks by open, card, child recording or warmup',
    ['mode', 'caller', 'outcome', 'scope', 'reason'],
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
REGIONAL_WINDOW = 12
NEWEST_CHUNKS = 8


def _regional_map(project, reads, *, deadline):
    """Only the dedicated synchronous open coordinator drives this loop.

    Keep at most one window of verified results, in receipt order. No worker
    that performs a blocking read waits for another worker.
    """

    async def read_window(window):
        async with asyncio.timeout(io_timeout(deadline)):
            return await asyncio.gather(*(run_blocking(playback_inventory_executor, project, read) for read in window))

    window = list(islice(reads, REGIONAL_WINDOW))
    if not window:
        return
    with asyncio.Runner() as runner:
        while window:
            yield from runner.run(read_window(window))
            window = list(islice(reads, REGIONAL_WINDOW))


def list_sources(uid, cid, *, deadline=None):
    # Only check_open supplies a deadline. Sync warmups retain serial discovery.
    regional_map = map if deadline is None else partial(_regional_map, deadline=deadline)
    if deadline is None:
        deadline = time.monotonic() + LISTING_BUDGET_SECONDS
    encoded = storage.list_audio_chunks(
        uid,
        cid,
        source_identity=True,
        include_archive=False,
        timeout=io_timeout(deadline, 3),
        deadline=deadline,
        max_count=4096,
    )
    io_timeout(deadline)
    if not audio_archive.admitted(uid, 'READ'):
        return encoded
    raw = validated_uncovered_packs(
        storage.get_private_cloud_sync_bucket(), uid, cid, encoded, deadline=deadline, regional_map=regional_map
    )
    sources = sorted([*encoded, *raw], key=lambda chunk: chunk['timestamp'])
    io_timeout(deadline)
    return sources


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
        return ('filled' if files else 'no_objects'), 'none'

    stored_parts = [_unpacked(part) for part in stored]
    derived_parts = [_unpacked(part) for part in files]
    if any(part is None for part in stored_parts):
        return 'lost', 'invalid_stored_spans'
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
        return 'match', 'none'
    if previous == current and previous_spans == current_spans:
        if not stamped:
            return 'unstamped', 'none'
        try:
            for part in stored_parts:
                resolve_sources(part, sources)
        except (PlaybackSourceChanged, KeyError, TypeError, ValueError):
            return 'lost', 'source_identity'
        return 'match', 'none'
    if previous and previous < current:
        if not stamped:
            return 'grew', 'none'
        try:
            for part in stored_parts:
                resolve_sources(part, sources)
        except (PlaybackSourceChanged, KeyError, TypeError, ValueError):
            return 'lost', 'source_identity'
        return 'grew', 'none'
    if not stamped:
        return 'unstamped', 'none'
    return 'lost', 'coverage' if files else 'empty_derived'


def _holds_all_audio(parts, files):
    """Whether the derived parts hold every second the stored parts claim, however either is split."""
    claimed, held = _coverage(parts)[1], _coverage(files)[1]
    if not claimed or any(not part.get('chunk_spans') for part in parts):
        return False
    union = []
    for start, end in held:
        if union and start <= union[-1][1] + COVERAGE_TOLERANCE_SECONDS:
            union[-1][1] = max(union[-1][1], end)
        else:
            union.append([start, end])
    # Saved spans are rounded to a millisecond, so allow that much at either edge.
    slack = COVERAGE_TOLERANCE_SECONDS * 1.5
    return all(any(lo - slack <= start and end <= hi + slack for lo, hi in union) for start, end in claimed)


def _superseded(uid, cid, stored, files, sources, deadline):
    """Whether a lost list's exact old sources are all still stored behind chunks with the same time.

    A list saved before encoding names raw packs. Encoding hides those packs from
    the listing and cuts the same audio differently, so neither the keys nor the
    fingerprint can match again. This only explains a loss. It never permits a
    write: an ordinary sync upload can put different sound under the same time,
    and nothing here ties the encoded bytes to the saved raw source.
    """
    parts = [part for part in map(_unpacked, stored) if part is not None]
    if len(parts) != len(stored) or not _holds_all_audio(parts, files) or not audio_archive.admitted(uid, 'READ'):
        return False
    if deadline is None:
        deadline = time.monotonic() + LISTING_BUDGET_SECONDS
    # A refused pack is left out, so a list that needs it stays lost.
    packs = raw_audio_read.list_packs(
        storage.get_private_cloud_sync_bucket(),
        uid,
        cid,
        fresh=True,
        deadline=deadline,
        max_count=4096,
        refusals=[],
        regional_map=partial(_regional_map, deadline=deadline),
    )
    saved_spans = set(_coverage(parts)[1])
    encoded = []
    for chunk in sources:
        span = None if chunk['path'].startswith('raw-live/') else chunk_span(chunk)
        if span:
            end = span['start'] + span['samples'] / span['sample_rate']
            if (round(span['start'], 3), round(end, 3)) in saved_spans:
                encoded.append(chunk)
    # Chunks arrive in capture order, and a new one can span exactly what an old pack
    # did. So also try the listing before each of the newest few, and the packs alone.
    views = []
    for count in dict.fromkeys([*range(len(encoded), max(0, len(encoded) - NEWEST_CHUNKS), -1), 0]):
        kept = encoded[:count]
        fragments = raw_audio_read.uncovered_raw_packs(packs, kept)
        views.append(sorted([*kept, *fragments], key=lambda chunk: chunk['timestamp']))

    def stored_still(part, view):
        try:
            return bool(resolve_sources(part, view))
        except (PlaybackSourceChanged, KeyError, TypeError, ValueError):
            return False

    return all(any(stored_still(part, view) for view in views) for part in parts)


def _loss_reason(uid, cid, stored, files, sources, deadline, reason):
    """Label a shadow loss. A failed diagnosis keeps the loss and its first reason."""
    try:
        return 'superseded_unproven' if _superseded(uid, cid, stored, files, sources, deadline) else reason
    except Exception as error:
        logger.warning('event=playback_index operation=diagnose exception_type=%s', _bounded_exception_type(error))
        return reason


def refresh(uid, cid, mode, caller, *, card_id=None, rearm=False, owner=None, deadline=None):
    """Return the disposition and only committed or previously stored metadata.

    DESIGN: Implicit state is the process-local demand admission and cooldown.
    Neither authorizes a write. Shadow never mutates or wakes the planner.
    Serve writes only a fill or verified growth under the privacy transaction.
    """
    scope = 'recording' if card_id else ('open' if owner is not None else 'warm')
    outcome, result, reason = 'error', [], 'none'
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
            prior = row.get('audio_files') or []
            try:
                sources = list_sources(uid, cid, deadline=deadline)
                files = [
                    part.model_dump()
                    for part in conversations_db.create_audio_files_from_chunks(uid, cid, listed_chunks=sources)
                ]
                comparison, compared = compare(prior, files, sources)
                if mode == 'shadow' and compared in {'coverage', 'source_identity'}:
                    compared = _loss_reason(uid, cid, prior, files, sources, deadline, compared)
            except (ValueError, OSError, DeadlineExceeded) as error:
                if isinstance(error, ValueError):
                    reason = 'validation'
                elif isinstance(error, TimeoutError):
                    reason = 'inventory_limit' if deadline is not None and time.monotonic() < deadline else 'deadline'
                elif isinstance(error, DeadlineExceeded) or type(error).__name__ in {
                    'Timeout',
                    'ReadTimeout',
                    'ConnectTimeout',
                }:
                    # Cloud Storage can surface transport timeouts as OSError.
                    reason = 'deadline'
                else:
                    raise
                outcome = 'partial'
                result = prior
                break
            reason = compared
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
    ATTEMPTS.labels(mode, caller, outcome, scope, reason).inc()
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
    deadline = time.monotonic() + LISTING_BUDGET_SECONDS
    scope = 'open'
    try:
        row, generation = jobs.index_owner(uid, cid)
        if jobs.is_index_card(row):
            scope = 'card'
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
            outcomes = []
            for rid in ids[:MAX_CARD_SOURCES]:
                if time.monotonic() >= deadline:
                    ATTEMPTS.labels(mode, caller, 'partial', scope, 'deadline').inc()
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
            ATTEMPTS.labels(mode, caller, outcome, scope, 'child' if outcome == 'partial' else 'none').inc()
            return outcome
        return refresh(uid, cid, mode, caller, owner=(row, generation), deadline=deadline)[0]
    except jobs.IndexUnavailable as error:
        outcome = error.outcome
    except Exception as error:
        logger.warning('event=playback_index operation=check_open exception_type=%s', _bounded_exception_type(error))
        outcome = 'error'
    ATTEMPTS.labels(mode, caller, outcome, scope, 'none').inc()
    return outcome
