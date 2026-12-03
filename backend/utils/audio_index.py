"""Pull a playback projection from the authenticated source's immutable objects."""

import logging
from collections import Counter as Counts
import time

from prometheus_client import Counter, Histogram

from database import record_projection_rebuild as jobs
from database.conversations import AudioFilesChanged, create_audio_files_from_chunks
from utils.batch_pipeline.record_projection_rebuild import projected_chunks, wake_v3
from utils.observability.fallback import record_fallback
from utils.sync.telemetry import bounded_exception_type
from utils.other import storage
from utils.other.playback_identity import PlaybackSourceChanged, resolve_sources

logger = logging.getLogger(__name__)

ATTEMPTS = Counter('omi_playback_index_derive_total', 'Completed source index checks', ['mode', 'caller', 'outcome'])
LATENCY = Histogram(
    'omi_playback_index_derive_seconds',
    'Source discovery and publication latency',
    ['caller'],
    buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 20, 40),
)
ADMISSION = Counter('omi_playback_index_admission_total', 'Deferred source checks', ['mode', 'caller', 'reason'])
MAX_CARD_SOURCES = 4


def list_sources(uid, cid):
    encoded = storage.list_audio_chunks(
        uid,
        cid,
        source_identity=True,
        include_archive=False,
        timeout=3,
        deadline=time.monotonic() + 8,
        max_count=4096,
        strict_frames=True,
    )
    return projected_chunks(uid, cid, encoded, validate_raw=True)


def compare(stored, files, sources):
    if not stored:
        return 'filled' if files else 'no_objects'

    # Keep a legacy (random) handle for the same unstamped group. An unstamped
    # part cannot prove object generations across a replacement or regrouping.
    def identity(part):
        return (
            part.get('source_fingerprint'),
            tuple(part.get('chunk_timestamps') or ()),
            part.get('duration'),
            part.get('chunk_spans'),
            part.get('playback_start'),
        )

    if [identity(f) for f in stored] == [identity(f) for f in files]:
        return 'match'
    previous = Counts(t for f in stored for t in f.get('chunk_timestamps') or ())
    current = Counts(t for f in files for t in f.get('chunk_timestamps') or ())
    if not previous or not previous < current or not all(f.get('source_fingerprint') for f in stored):
        return 'lost'
    try:
        for part in stored:
            resolve_sources(part, sources)
    except PlaybackSourceChanged:
        return 'lost'
    return 'grew'


def refresh(uid, cid, mode, caller, *, card_id=None, rearm=False, owner=None):
    """Return the disposition and only committed/previously stored metadata.

    DESIGN: Implicit state is the process-local demand admission/cooldown and
    raw proof cache. Neither authorizes a write. A complete listing can extend
    the fenced prior index; an incomplete or conflicting listing cannot shrink it.
    """
    outcome, result = 'error', []
    try:
        for _ in range(2):
            row, generation = owner or jobs.index_owner(uid, cid)
            owner = None
            if jobs.is_index_card(row) or (
                card_id
                and not (
                    row.get('recording') and any(c.get('conversation_id') == card_id for c in row.get('claims') or ())
                )
            ):
                outcome = 'held'
                break
            try:
                sources = list_sources(uid, cid)
            except (ValueError, TimeoutError):
                outcome = 'partial'
                break
            files = [f.model_dump() for f in create_audio_files_from_chunks(uid, cid, listed_chunks=sources)]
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
                and (outcome in {'filled', 'grew'} or (rearm and outcome == 'match'))
            ):
                try:
                    wake_v3(uid, cid)
                except Exception:
                    record_fallback(
                        component='audio_merge',
                        from_mode='v3_wake',
                        to_mode='stored_index',
                        reason='enqueue_failed',
                        outcome='degraded',
                    )
            break
    except jobs.IndexUnavailable as error:
        outcome = error.outcome
    except Exception as error:
        logger.warning('event=playback_index operation=refresh exception_type=%s', bounded_exception_type(error))
        outcome = 'error'
    ATTEMPTS.labels(mode, caller, outcome).inc()
    return outcome, result


def warm(uid, cid, caller):
    """Serve-mode write-time warmup. Artifact callers only see authoritative files."""
    outcome, files = refresh(uid, cid, 'serve', caller)
    return files if outcome in {'filled', 'grew', 'match'} else []


def check_open(uid, cid, mode, caller, missing_pieces=True):
    with LATENCY.labels(caller).time():
        return _check_open(uid, cid, mode, caller, missing_pieces)


def _check_open(uid, cid, mode, caller, missing_pieces):
    """A card owns windows; only its claimed recordings can gain source files."""
    try:
        row, generation = jobs.index_owner(uid, cid)
        if jobs.is_index_card(row):
            recording_ids: list[object] = row.get('v3_recording_ids') or []
            ids = list(
                dict.fromkeys(
                    rid for rid in recording_ids if isinstance(rid, str) and rid and '/' not in rid and rid != cid
                )
            )
            # Rotate across large cards on later opens without a durable cursor.
            if len(ids) > MAX_CARD_SOURCES:
                start = int(time.time() // 900) * MAX_CARD_SOURCES % len(ids)
                ids = ids[start:] + ids[:start]
            deadline = time.monotonic() + 8
            outcomes = []
            for rid in ids[:MAX_CARD_SOURCES]:
                if time.monotonic() >= deadline:
                    return 'partial'
                outcomes.append(refresh(uid, rid, mode, caller, card_id=cid, rearm=missing_pieces)[0])
            return 'partial' if any(o in RETRY for o in outcomes) else 'card'
        return refresh(uid, cid, mode, caller, owner=(row, generation))[0]
    except jobs.IndexUnavailable as error:
        outcome = error.outcome
    except Exception as error:
        logger.warning('event=playback_index operation=check_open exception_type=%s', bounded_exception_type(error))
        outcome = 'error'
    ATTEMPTS.labels(mode, caller, outcome).inc()
    return outcome


RETRY = {'error', 'partial', 'conflict'}
