"""Pull a playback projection from the authenticated source's immutable objects."""

import asyncio
from collections import Counter as Counts
from contextlib import contextmanager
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
from database.conversations import AudioFilesChanged
from config.record_drain import RAW_CAPTURE_NO_MANIFEST
from utils.executors import (
    ExecutorSaturatedError,
    playback_inventory_executor,
    playback_sibling_executor,
    run_blocking,
    submit_with_context,
)
from utils.other.audio_frame_table import BROKEN_PACK_REFUSALS, FRAME_TABLE_REFUSALS, io_timeout
from utils.other.audio_raw_read_metrics import ChecksumMismatch, CoverageMismatch, DecodeError, DecryptError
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
    'Playback index checks by open, card, child recording or warmup',
    ['mode', 'caller', 'outcome', 'scope', 'reason'],
)
LATENCY = Histogram(
    'omi_playback_index_derive_seconds',
    'Source discovery and publication latency',
    ['caller'],
    buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 20, 40),
)
STAGES = Histogram(
    'omi_playback_index_stage_seconds',
    'Playback discovery wall time per stage, including failed stages',
    ['stage', 'result'],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8),
)
MISMATCH = Counter(
    'omi_playback_index_mismatch_total',
    'Shape of a rejected stamped comparison, without identifying sources',
    ['scope', 'reason', 'shape'],
)
RETRY = frozenset({'error', 'partial', 'conflict', 'lost'})
PUBLISHED = frozenset({'filled', 'grew', 'match', 'unstamped'})
MAX_CARD_SOURCES = 4
LISTING_BUDGET_SECONDS = 8.0
REGIONAL_WINDOW = 12


def _validation_reason(error):
    # Only constant refusal codes leave this function. Exception text can
    # contain paths, metadata or identifiers.
    message = str(error)
    if message in FRAME_TABLE_REFUSALS:
        return FRAME_TABLE_REFUSALS[message]
    if message in BROKEN_PACK_REFUSALS:
        return message.replace(' ', '_')
    for kind, code in (
        (CoverageMismatch, 'sample_coverage'),
        (ChecksumMismatch, 'checksum'),
        (DecodeError, 'decode'),
        (DecryptError, 'decrypt'),
    ):
        if isinstance(error, kind):
            return code
    return {
        RAW_CAPTURE_NO_MANIFEST: 'manifest_not_unique',
        'gapped capture has no unique custody manifest': 'manifest_not_unique',
        'regional raw-live media digest mismatch': 'regional_digest',
        'regional raw-live inventory scope mismatch': 'regional_scope',
        'raw-live receipt bucket is outside configured storage': 'receipt_bucket',
        'recovery source owner mismatch': 'recovery_owner',
        'recovery source is not positioned custody audio': 'recovery_metadata',
        'recovery manifest sample rate mismatch': 'recovery_rate',
        'recovery decoded frame coverage mismatch': 'recovery_coverage',
        'projection frame identity mismatch': 'projection_identity',
    }.get(message, 'validation')


def _transport_timeout(error):
    return isinstance(error, (TimeoutError, DeadlineExceeded)) or type(error).__name__ in {
        'Timeout',
        'ReadTimeout',
        'ConnectTimeout',
    }


@contextmanager
def _stage(name):
    start = time.monotonic()
    result = 'ok'
    try:
        yield
    except Exception as error:
        result = 'timeout' if _transport_timeout(error) else 'validation' if isinstance(error, ValueError) else 'error'
        raise
    finally:
        STAGES.labels(name, result).observe(time.monotonic() - start)


def _owner(uid, cid):
    with _stage('owner'):
        return jobs.index_owner(uid, cid)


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
    with _stage('encoded'):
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
        storage.get_private_cloud_sync_bucket(),
        uid,
        cid,
        encoded,
        deadline=deadline,
        regional_map=regional_map,
        stage=_stage,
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


def compare(stored, files, sources, *, scope=None):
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
    same = previous == current and previous_spans == current_spans
    growth = bool(previous) and previous < current
    if not stamped:
        return ('grew' if growth else 'unstamped'), 'none'
    if same or growth:
        try:
            for part in stored_parts:
                resolve_sources(part, sources)
        except (PlaybackSourceChanged, KeyError, TypeError, ValueError):
            if scope:
                MISMATCH.labels(scope, 'source_identity', 'added_keys' if growth else 'same_spans').inc()
            return 'lost', 'source_identity'
        return ('grew' if growth else 'match'), 'none'
    if scope and files:
        if previous == current:
            shape = 'changed_spans'
        elif previous > current:
            shape = 'missing_keys'
        elif previous_spans and previous_spans == current_spans:
            shape = 'retimed_keys'
        else:
            shape = 'replaced_keys'
        MISMATCH.labels(scope, 'coverage', shape).inc()
    return 'lost', 'coverage' if files else 'empty_derived'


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
            row, generation = owner or _owner(uid, cid)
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
            except (ValueError, OSError, DeadlineExceeded) as error:
                if isinstance(error, ValueError):
                    reason = _validation_reason(error)
                elif isinstance(error, TimeoutError):
                    reason = 'inventory_limit' if deadline is not None and time.monotonic() < deadline else 'deadline'
                elif _transport_timeout(error):
                    # Cloud Storage can surface transport timeouts as OSError.
                    reason = 'deadline'
                else:
                    raise
                outcome = 'partial'
                result = row.get('audio_files') or []
                break
            with _stage('projection'):
                files = [
                    part.model_dump()
                    for part in conversations_db.create_audio_files_from_chunks(uid, cid, listed_chunks=sources)
                ]
                prior = row.get('audio_files') or []
                comparison, reason = compare(prior, files, sources, scope=scope)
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


def _check_children(uid, cid, ids, mode, caller, missing_pieces, deadline):
    def check(rid):
        return refresh(uid, rid, mode, caller, card_id=cid, rearm=missing_pieces, deadline=deadline)[0]

    # Only overlap read-only comparisons. Serve keeps writes and wakes ordered.
    pending = iter(ids[:MAX_CARD_SOURCES])
    outcomes = []
    for rid in pending:
        if time.monotonic() >= deadline:
            return 'partial', 'deadline'
        sibling = next(pending, None) if mode == 'shadow' else None
        if sibling is None:
            outcomes.append(check(rid))
            continue
        try:
            future = submit_with_context(playback_sibling_executor, check, sibling)
        except ExecutorSaturatedError:
            outcomes.append(check(rid))
            if time.monotonic() >= deadline:
                return 'partial', 'deadline'
            outcomes.append(check(sibling))
        else:
            outcomes.append(check(rid))
            try:
                outcomes.append(future.result(timeout=max(0, deadline - time.monotonic())))
            except TimeoutError:
                # A running read still has the original deadline and cannot write.
                future.cancel()
                return 'partial', 'deadline'
    if any(item in RETRY for item in outcomes):
        return 'partial', 'child_lost' if 'lost' in outcomes else 'child'
    if 'no_objects' in outcomes:
        return 'no_objects', 'none'
    return 'card', 'none'


def _check_open(uid, cid, mode, caller, missing_pieces):
    """A card owns windows; only its claimed recordings can gain source files."""
    deadline = time.monotonic() + LISTING_BUDGET_SECONDS
    scope = 'open'
    try:
        row, generation = _owner(uid, cid)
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
            outcome, reason = _check_children(uid, cid, ids, mode, caller, missing_pieces, deadline)
            ATTEMPTS.labels(mode, caller, outcome, scope, reason).inc()
            return outcome
        return refresh(uid, cid, mode, caller, owner=(row, generation), deadline=deadline)[0]
    except jobs.IndexUnavailable as error:
        outcome = error.outcome
    except Exception as error:
        logger.warning('event=playback_index operation=check_open exception_type=%s', _bounded_exception_type(error))
        outcome = 'error'
    ATTEMPTS.labels(mode, caller, outcome, scope, 'none').inc()
    return outcome
