"""Resolve stored conversation audio before processing reads speaker identity.
Capture IDs restart across providers and uploads; the pure resolver unifies them.
Encrypted embeddings bound repeat work; missing audio abstains and manual receipts govern projections.
"""

from __future__ import annotations

from config.transcription_final_pass import authoritative_for
from config.batch_conversation_speakers import (
    BATCH_CONVERSATION_SCOPE,
    enabled as batch_speakers_enabled,
    has_batch_authority,
    sync_off_enabled,
    original_evidence_enabled,
)
from utils.conversations.speaker_clips import MAX_CLIP_SECONDS, SAMPLE_RATE, verified_clip as _verified_clip
from utils.conversations.speaker_clips import verified_speech_seconds
from utils.conversations.speaker_embed_order import paced_clips
from utils.conversations.speaker_sync_store import in_store, single_store_placements
from utils.conversations.speaker_window_cohort import per_window_evidence
from utils.conversations import speaker_budget, speaker_label_rerun
from utils.speakers import processing as speaker_evidence

import bisect
from collections import Counter
from collections.abc import Sequence
import json
import logging
import math
import os
import struct
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Tuple

import config.speaker_match_scores as match_scores

import httpx
import numpy as np

import database.speaker_resolution_updates as identity_updates_db
import database.conversations as conversations_db
import database.users as users_db
from database.audio_timeline import COVERAGE_TOLERANCE_SECONDS
from models.conversation import Conversation, ConversationSpeakers
from models.transcript_segment import SpeakerIdentityStatus, TranscriptSegment
from utils.conversations.audio_placement import (
    AudioPlacement,
    PreparedAudioCoverage,
    locate,
    manifest_inventory as _manifest_inventory,
    prepare_audio_coverage,
    text_window_refusal,
)
from utils.conversations.audio_inventory import (
    chunk_actual_bounds as _chunk_actual_bounds,
    finite_number as _finite_number,
    strict_pair_refusal,
    unreconciled_extents as _unreconciled_extents,
    window_covered as _window_covered,
)
from utils.conversations.speaker_grouping_shadow import compare_and_select
from utils.conversations.speaker_resolution_inputs import (
    manual_speakers as _manual_speakers,
    measured_embedding_seconds,
    transcript_membership,
    batch_provider_keys,
    owner_comparison_receipt,
    ResolutionVoiceprints,
    started_at as _started_at,
    manifest_span_load as _manifest_span_load,
)
from utils.manual_speaker_assignments import apply_manual_assignments, manual_rejected_speakers
from utils.conversations.final_pass_split import derived_piece_ids
from utils.metrics import (
    OMI_AUDIO_PLACEMENT_TOTAL,
    OMI_CONVERSATION_SPEAKER_RESOLUTION_REASONS_TOTAL,
    OMI_CONVERSATION_SPEAKER_RESOLUTION_TOTAL,
    OMI_CONVERSATION_SPEAKER_RESOLUTION_VOICES,
)
from utils.observability.owner_recognition import record_owner_identity_repair
from utils.observability import owner_recognition_diagnostics as owner_diagnostics
from utils.observability.owner_identity_retry import (
    identity_pass,
    record_retry,
    resolver_reason as retry_resolver_reason,
    resolver_trace,
)
from utils.observability.fallback import record_fallback
from utils.llm.known_spellings import reuse_people_for_spellings
from utils.other.audio_chunks import (
    AudioChunkReadSession,
    iter_audio_chunk_pcm,
)
from utils.other.storage import (
    download_owner_evidence_cache as download_speaker_embedding_cache,
    upload_owner_evidence_cache as upload_speaker_embedding_cache,
)
from utils.speaker_tag_prompts.clips import pcm_to_wav, trim_pcm16
from utils.stt.conversation_speakers import (
    MIN_EMBED_SECONDS,
    OWNER_IDENTITY,
    RESOLUTION_VERSION,
    Identity,
    resolve_conversation_speakers,
    significant_capture_speaker_ids,
    unit_voice_vector,
)
from utils.stt.owner_profile import load_owner_embedding, validated_embedding
from utils.stt.speaker_embedding import extract_embedding_from_bytes, speaker_embedding_configured
from utils.conversations.sync_off_speakers import resolve_sync_off
from utils.stt.speaker_identity import OMI_SPEAKER_ID_SENTINEL
from utils.speaker_permissions import named_speaker_prompts_allowed
from utils.stt.voiceprints import usable_person_voiceprint
from utils.speakers import auto_enroll
from database import speaker_auto_enroll as auto_enroll_db

logger = logging.getLogger(__name__)

EMBED_TIMEOUT_SECONDS = 10.0
# Consecutive embedding failures that mean the diarizer is down, not one bad clip.
MAX_CONSECUTIVE_EMBED_FAILURES = 3
CACHE_FORMAT_VERSION = 1
MATCH_SOURCE = 'conversation_voice'
# Participants are only counted once voice evidence placed this much of the speech.
MIN_RESOLVED_COVERAGE = 0.9
CAPTURE_SPAN_KEY_PREFIX = 'capture-span:'
MAX_ADVISORY_PLACEMENTS = 1500
MAX_PLACEMENT_SPANS = 10000
# Ring-drained pendant audio arrives as ~10s objects, so the teaching budget of 32
# proves only the first minutes of a long recording. The read deadline still applies.
PER_WINDOW_MAX_DOWNLOADS = 600
# Proving more windows than can be embedded loses them all: keep time per proven window.
PER_WINDOW_EMBED_RESERVE_SECONDS = 0.25
PER_WINDOW_MAX_PCM_BYTES = 128 * 1024 * 1024


def resolver_reason(reason: str) -> None:
    public = (
        'disabled' if reason in {'global_disabled', 'skip_automatic_non_claimed', 'final_record_bypass'} else reason
    )
    speaker_evidence.reason(reason)
    retry_resolver_reason(public)
    owner_diagnostics.resolver_reason(public)


def resolution_enabled() -> bool:
    return os.getenv('CONVERSATION_SPEAKER_RESOLUTION_ENABLED', 'true').strip().lower() != 'false'


def _max_new_embeddings() -> int:
    return int(os.getenv('CONVERSATION_SPEAKER_RESOLUTION_MAX_EMBEDDINGS', '1500'))


# --- embedding cache ---------------------------------------------------------

CacheEntries = Dict[str, Tuple[float, np.ndarray]]


def encode_cache(
    entries: CacheEntries,
    evidence_seconds: Optional[Mapping[str, float]] = None,
    enrollment_bindings: Optional[Mapping] = None,
) -> bytes:
    ids = list(entries)
    optional_header = {}
    try:
        if evidence_seconds is not None:
            optional_header = {
                'evidence_seconds': {k: round(v, 3) for k, v in evidence_seconds.items() if k in entries}
            }
    except Exception:
        match_scores.record_failure(logger, reason='malformed_doc')
    energies = speaker_evidence.energy_metadata()
    header = json.dumps(
        {
            'v': CACHE_FORMAT_VERSION,
            **({'energies': energies} if energies else {}),
            **optional_header,
            'ids': ids,
            'durations': [round(entries[i][0], 3) for i in ids],
            'dim': int(entries[ids[0]][1].size) if ids else 0,
            **(
                {
                    'enrollment_model': auto_enroll.MODEL,
                    'enrollment_binding_version': 2,
                    'enrollment_bindings': enrollment_bindings,
                }
                if enrollment_bindings is not None and ids and all(entries[i][1].size == auto_enroll.DIM for i in ids)
                else {}
            ),
        }
    ).encode()
    matrix = np.vstack([entries[i][1].reshape(1, -1) for i in ids]).astype('<f2').tobytes() if ids else b''
    return struct.pack('>I', len(header)) + header + matrix


def decode_cache(data: Optional[bytes], evidence_seconds: Optional[Dict[str, float]] = None) -> CacheEntries:
    if not data or len(data) < 4:
        return {}
    try:
        (length,) = struct.unpack('>I', data[:4])
        header = json.loads(data[4 : 4 + length])
        if header.get('v') != CACHE_FORMAT_VERSION or not header.get('ids'):
            return {}
        speaker_evidence.restore_energy(header.get('energies'))
        if evidence_seconds is not None:
            try:
                evidence_seconds.update(header.get('evidence_seconds') or {})
            except Exception:
                match_scores.record_failure(logger, reason='malformed_doc')
        dim = int(header['dim'])
        matrix = np.frombuffer(data[4 + length :], dtype='<f2').astype(np.float32).reshape(len(header['ids']), dim)
        return {sid: (float(d), matrix[i]) for i, (sid, d) in enumerate(zip(header['ids'], header['durations']))}
    except (json.JSONDecodeError, ValueError, struct.error, KeyError, TypeError):
        return {}


# --- inputs ------------------------------------------------------------------


def _duration(segment: TranscriptSegment) -> float:
    return max(0.0, float(segment.end) - float(segment.start))


def load_voiceprints_for_resolution(
    uid: str, *, allow_audio_repair: bool = True, require_complete: bool = False
) -> Dict[str, np.ndarray]:
    prints = ResolutionVoiceprints()
    try:
        owner = load_owner_embedding(uid, users=users_db, allow_audio_repair=allow_audio_repair)
        if owner is not None:
            prints[OWNER_IDENTITY] = owner.reshape(-1)
    except Exception as error:
        logger.warning('event=speaker_resolution_owner_profile outcome=failed exception_type=%s', type(error).__name__)
        if require_complete:
            raise
        prints.complete = False
    # Owner recognition is plan-independent: an entitlement read failure fails
    # closed for person prints only, never for the owner's own voiceprint (ruling: R-20261002-01).
    try:
        named_allowed = named_speaker_prompts_allowed(uid)
    except Exception as error:
        logger.warning('event=speaker_resolution_entitlement outcome=failed exception_type=%s', type(error).__name__)
        if require_complete:
            raise
        prints.complete = False
        return prints
    if not named_allowed:
        return prints
    try:
        people = users_db.get_people(uid)
        enrollment_allowed = (
            auto_enroll_db.context(uid) if any(p.get(auto_enroll.POOL_FIELD) for p in people or []) else {}
        )
        reuse_people_for_spellings(uid, people)
    except Exception as error:
        logger.warning(
            'event=speaker_resolution_person_profiles outcome=failed exception_type=%s', type(error).__name__
        )
        if require_complete:
            raise
        prints.complete = False
        return prints
    for person in people or []:
        embedding = validated_embedding(
            usable_person_voiceprint(person, uid=uid, auto_enroll_allowed=enrollment_allowed)
            if enrollment_allowed
            else usable_person_voiceprint(person)
        )
        if (
            embedding is not None
            and person.get('id')
            and (OWNER_IDENTITY not in prints or embedding.size == prints[OWNER_IDENTITY].size)
        ):
            prints[person['id']] = embedding.reshape(-1)
    return prints


@dataclass
class EmbeddingDiagnostics:
    clip_skips: int = 0
    clip_too_short: int = 0
    chunk_boundary: int = 0
    embed_failures: int = 0
    clips: int = 0
    attempted: int = 0


def _embed_missing(
    uid: str,
    conversation: Conversation,
    pending: List[TranscriptSegment],
    cache: CacheEntries,
    deadline: float,
    *,
    placements: Optional[Mapping[str, AudioPlacement]] = None,
    keys: Optional[Mapping[str, str]] = None,
    session: Optional[AudioChunkReadSession] = None,
    diagnostics: Optional[EmbeddingDiagnostics] = None,
    evidence_seconds: Optional[Dict[str, float]] = None,
    measured_windows: Optional[Dict[str, Tuple[float, float]]] = None,
    max_attempts: Optional[int] = None,
) -> Tuple[int, str]:
    """Embed ``pending`` segments from stored audio into ``cache``; returns (count, stop reason)."""
    diagnostics = diagnostics if diagnostics is not None else EmbeddingDiagnostics()
    started_at = _started_at(conversation)
    if started_at is None or not pending:
        return 0, 'none'
    if placements is None:

        def window_of(segment: TranscriptSegment) -> Tuple[float, float]:
            return (started_at + segment.start, started_at + segment.end)

        # Chunk placement bisects on midpoints, so order by midpoint, not start.
        pending = sorted(pending, key=lambda s: s.start + s.end)
        midpoints = [started_at + (s.start + s.end) / 2.0 for s in pending]
    else:

        def window_of(segment: TranscriptSegment) -> Tuple[float, float]:
            placement = placements.get(segment.id) if segment.id is not None else None
            if placement is None or placement.window is None:
                raise RuntimeError('embeddable segment lacks a trusted placement window')
            return placement.window

        pending = sorted(pending, key=lambda s: sum(window_of(s)))
        midpoints = [(window_of(s)[0] + window_of(s)[1]) / 2.0 for s in pending]
    done: set[str] = set()
    limit = _max_new_embeddings()
    embedded = 0
    failures = 0

    def store_of(segment: TranscriptSegment) -> Optional[str]:
        placement = placements.get(segment.id) if placements and segment.id is not None else None
        return placement.store if placement else None

    def wanted(start: float, next_start: Optional[float]) -> bool:
        index = bisect.bisect_left(midpoints, start)
        return index < len(midpoints) and (next_start is None or midpoints[index] < next_start)

    base_ids: set[str] = set()

    def base_clips():
        if session is not None:

            def cached_chunks(read_session: AudioChunkReadSession):
                chunks = sorted(read_session.chunks, key=lambda c: c.get('span', {}).get('start', c['timestamp']))
                for index, chunk in enumerate(chunks):
                    if time.monotonic() > deadline:
                        return
                    chunk_start = chunk.get('span', {}).get('start', chunk['timestamp'])
                    following = chunks[index + 1] if index + 1 < len(chunks) else None
                    next_start = following.get('span', {}).get('start', following['timestamp']) if following else None
                    if wanted(chunk_start, next_start):
                        pcm, _ = read_session.cache.get(chunk['path'], (None, 'missing_blob'))
                        if pcm:
                            yield chunk_start, pcm

            iterator = cached_chunks(session)
        else:
            # Rollback/legacy sync path retains its single-midpoint-chunk policy.
            iterator = iter_audio_chunk_pcm(uid, conversation.id, wanted, sample_rate=SAMPLE_RATE)
        for chunk_start, pcm in iterator:
            chunk_end = chunk_start + len(pcm) / (SAMPLE_RATE * 2)
            first = bisect.bisect_left(midpoints, chunk_start)
            last = bisect.bisect_left(midpoints, chunk_end)
            for segment in pending[first:last]:
                # Chunks here mix stores; these assemble from their own store below.
                if store_of(segment):
                    continue
                abs_start, abs_end = window_of(segment)
                begin, end = max(abs_start, chunk_start), min(abs_end, chunk_end)
                if end - begin > MAX_CLIP_SECONDS:
                    middle = (begin + end) / 2.0
                    begin, end = middle - MAX_CLIP_SECONDS / 2, middle + MAX_CLIP_SECONDS / 2
                if end - begin < MIN_EMBED_SECONDS:
                    if session is None:
                        diagnostics.clip_skips += 1
                        if abs_end - abs_start >= MIN_EMBED_SECONDS:
                            diagnostics.chunk_boundary += 1
                        else:
                            diagnostics.clip_too_short += 1
                    continue
                clip = trim_pcm16(pcm, SAMPLE_RATE, begin - chunk_start, end - chunk_start)
                if session is not None:
                    if len(clip) < MIN_EMBED_SECONDS * SAMPLE_RATE * 2:
                        continue
                    if segment.id is not None:
                        base_ids.add(segment.id)
                actual_start = chunk_start + max(0, int(round((begin - chunk_start) * SAMPLE_RATE))) / SAMPLE_RATE
                yield segment, clip, (actual_start, actual_start + len(clip) / (SAMPLE_RATE * 2))

    def verified(segment: TranscriptSegment):
        assert session is not None  # Passed as the fallback only for a verified read session.
        windows: List[Tuple[float, float]] = []
        clip, reason = _verified_clip(session, *window_of(segment), windows=windows, store=store_of(segment))
        if clip is None:
            diagnostics.clip_skips += 1
            diagnostics.clip_too_short += reason == 'clip_too_short'
            diagnostics.chunk_boundary += reason == 'chunk_boundary'
        return (segment, clip, (windows[0][0], windows[-1][1])) if clip is not None and windows else None

    def speech_seconds(segment: TranscriptSegment) -> float:
        assert session is not None  # Ranking runs only with the verified fallback.
        return verified_speech_seconds(session, *window_of(segment), store_of(segment), segment.speaker_word_seconds)

    with httpx.Client(timeout=EMBED_TIMEOUT_SECONDS) as client:
        if session is not None and time.monotonic() > deadline:
            return embedded, 'budget'
        if session is not None and limit <= 0:
            return embedded, 'max_embeddings'
        fallback = verified if session is not None else None
        for segment, clip, measured_window in paced_clips(
            base_clips(), pending, base_ids, fallback, lambda: deadline - time.monotonic(), speech_seconds
        ):
            segment_id = segment.id
            if segment_id is None or segment_id in done:
                continue
            diagnostics.clips += 1
            if time.monotonic() > deadline:
                return embedded, 'budget'
            if embedded >= limit or (max_attempts is not None and diagnostics.attempted >= max_attempts):
                return embedded, 'max_embeddings'
            diagnostics.attempted += 1
            speaker_evidence.capture_energy(segment_id, clip)
            try:
                vector = extract_embedding_from_bytes(
                    pcm_to_wav(clip, SAMPLE_RATE), client=client, timeout=EMBED_TIMEOUT_SECONDS
                )
            except Exception as error:
                failures += 1
                diagnostics.embed_failures += 1
                logger.warning(
                    'event=conversation_speaker_embed outcome=failed exception_type=%s', type(error).__name__
                )
                if failures >= MAX_CONSECUTIVE_EMBED_FAILURES:
                    return embedded, 'diarizer_unavailable'
                continue
            failures = 0
            cache_key = keys.get(segment_id, segment_id) if keys is not None else segment_id
            if evidence_seconds is not None:
                try:
                    evidence_seconds[cache_key] = len(clip) / (SAMPLE_RATE * 2)
                except Exception:
                    match_scores.record_failure(logger)
            cache[cache_key] = (_duration(segment), np.asarray(vector, dtype=np.float32).reshape(-1))
            if measured_windows is not None:
                measured_windows[segment_id] = measured_window
            done.add(segment_id)
            embedded += 1
    if session is not None and time.monotonic() > deadline:
        return embedded, 'budget'
    return embedded, 'complete'


def _verified_read_session(
    uid: str,
    conversation: Conversation,
    audio_files: Any,
    pending: List[TranscriptSegment],
    placements: Mapping[str, AudioPlacement],
    deadline: float,
) -> Optional[AudioChunkReadSession]:
    """Prove each window from generation-pinned PCM within one shared I/O budget.

    Validate the inventory once, then decode only objects that could intersect
    the requested windows. A failed window abstains; previously proven windows
    remain usable when another window is missing, ambiguous or over budget.
    """
    # Superseded by per-window abstention for the per_window_evidence cohort
    per_window = per_window_evidence(uid, conversation.transcript_segments)
    owner_diagnostics.resolver_counts(
        inventory_mode='per_window' if per_window else 'strict', audio_store='conversation_id'
    )
    session = AudioChunkReadSession(uid, conversation.id, SAMPLE_RATE)
    read_cap = session.deadline  # the fixed read cap; a stop before the resolver's deadline is not out of time
    stopped = []

    def read_stop():  # the first stop names it; later refused windows keep that label
        if not stopped:
            stopped.append(True)
            owner_diagnostics.read_stop(
                session.deadline if session.deadline < read_cap else float('inf'), time.monotonic()
            )

    session.deadline = min(session.deadline, deadline)
    if per_window:
        session.max_downloads = PER_WINDOW_MAX_DOWNLOADS
        session.max_pcm_bytes = PER_WINDOW_MAX_PCM_BYTES
    if not session.in_budget():
        resolver_reason('read_budget')
        read_stop()
        return None
    chunks = session.chunks
    if session.limit_hit or len(chunks) > MAX_ADVISORY_PLACEMENTS:
        resolver_reason('read_budget' if session.limit_hit else 'listing_limit')
        if session.limit_hit:
            read_stop()
        return None
    for chunk in chunks:
        generation = chunk.get('generation')
        if not isinstance(generation, int) or isinstance(generation, bool) or generation <= 0:
            resolver_reason('inventory_metadata_invalid')
            return None
        if _finite_number(chunk.get('timestamp')) is None or not isinstance(chunk.get('path'), str):
            resolver_reason('inventory_metadata_invalid')
            return None
        span = chunk.get('span')
        if span is not None and not isinstance(span, Mapping):
            resolver_reason('inventory_metadata_invalid')
            return None
    expected = _manifest_inventory(audio_files)
    if expected is None:
        resolver_reason('manifest_inventory_invalid')
        return None
    manifest_present = (
        isinstance(audio_files, Sequence) and not isinstance(audio_files, (str, bytes)) and len(audio_files) > 0
    )
    owner_diagnostics.inventory_counts(
        conversation.id, audio_files if manifest_present else (), len(expected), len(chunks)
    )
    if manifest_present and not per_window:
        if len(expected) != len(chunks):
            resolver_reason('inventory_count_mismatch')
            return None
        predicate = strict_pair_refusal(expected, chunks)
        if predicate:
            owner_diagnostics.resolver_counts(inventory_predicate=predicate)
            resolver_reason('inventory_pair_mismatch')
            return None
    bounds_by_path = {}
    for chunk in chunks:
        bounds = _chunk_actual_bounds(chunk)
        if bounds is None:
            resolver_reason('inventory_metadata_invalid')
            return None
        bounds_by_path[chunk['path']] = bounds
    unreconciled = _unreconciled_extents(expected, chunks) if manifest_present and per_window else []
    verified: set[str] = set()
    decoded: Dict[str, Tuple[float, float]] = {}
    rejected_extents: List[Tuple[float, float]] = []
    refusals: Counter = Counter()
    first_refusal = None
    for segment in pending:
        if per_window:
            session.deadline = min(session.deadline, deadline - PER_WINDOW_EMBED_RESERVE_SECONDS * (len(verified) + 1))
        placement = placements.get(segment.id) if segment.id is not None else None
        window = placement.window if placement is not None else None
        if window is None:
            first_refusal = first_refusal or 'no_proven_window'
            refusals['no_proven_window'] += 1
            continue
        if any(start < window[1] and end > window[0] for start, end in unreconciled):
            owner_diagnostics.resolver_counts(inventory_predicate='unreconciled_extent')
            first_refusal = first_refusal or 'inventory_pair_mismatch'
            refusals['inventory_pair_mismatch'] += 1
            continue
        extents = []
        refusal = None
        for chunk in chunks:
            if placement and placement.store and not in_store(chunk, placement.store):
                continue
            start, upper_end = bounds_by_path[chunk['path']]
            # Unknown Opus durations are deliberately unbounded: never assume
            # the next filename proves the previous object's end/non-overlap.
            if start >= window[1] or (upper_end is not None and upper_end <= window[0]):
                continue
            extent = decoded.get(chunk['path'])
            if extent is None:
                pcm = session.fetch(chunk['path'])
                if pcm is None or len(pcm) % 2 or session.limit_hit:
                    # fetch caches before the decoded-proof checks. Rejected
                    # bytes must not reach a later boundary-assembled clip.
                    session.cache[chunk['path']] = (None, 'decode_failed')
                    refusal = (
                        'read_budget'
                        if session.limit_hit
                        else {
                            'missing_blob': 'blob_missing',
                            'decode_failed': 'blob_decode_failed',
                            'download_failed': 'blob_read_failed',
                        }.get(session.reason, 'blob_decode_failed')
                    )
                    if session.limit_hit:
                        read_stop()
                    break
                duration = len(pcm) / (SAMPLE_RATE * 2)
                if isinstance(chunk.get('span'), Mapping):
                    if upper_end is None or abs(duration - (upper_end - start)) > 0.002:
                        session.cache[chunk['path']] = (None, 'decode_failed')
                        rejected_extents.append((start, max(upper_end or start, start + duration)))
                        refusal = 'decoded_duration_mismatch'
                        break
                # Actual decoded samples, rather than a declared rounded end,
                # are the authority for coverage and overlap checks.
                extent = (start, start + duration)
                decoded[chunk['path']] = extent
            extents.append(extent)
        if refusal is None:
            for index, first in enumerate(extents):
                if any(
                    min(first[1], second[1], window[1]) - max(first[0], second[0], window[0])
                    > COVERAGE_TOLERANCE_SECONDS
                    for second in extents[index + 1 :]
                ):
                    refusal = 'decoded_overlap'
                    break
        if refusal is None and not _window_covered(extents, *window):
            refusal = 'decoded_coverage_hole'
        if refusal is None and segment.id is not None:
            verified.add(segment.id)
        else:
            first_refusal = first_refusal or refusal
            refusals[refusal or 'no_proven_window'] += 1
    # A contradiction discovered later also revokes earlier provisional proof.
    # Keep its observed extent even after its PCM is removed from the cache.
    verified.difference_update(
        segment_id
        for segment_id, placement in placements.items()
        if (window := placement.window) is not None
        and any(start < window[1] and end > window[0] for start, end in rejected_extents)
    )
    logger.info(
        'event=conversation_speaker_audio_evidence pending=%d verified=%d refused=%d '
        'downloads=%d bytes=%d read_budget_hit=%s reason=%s refusals=%s',
        len(pending),
        len(verified),
        len(pending) - len(verified),
        getattr(session, 'downloads', 0),
        getattr(session, 'bytes', 0),
        session.limit_hit,
        first_refusal or 'none',
        dict(refusals),
    )
    if not verified:
        resolver_reason(first_refusal or 'no_proven_window')
        if per_window:
            session.release_pcm()
        return None
    session.verified_segment_ids = verified
    return session


# --- stage -------------------------------------------------------------------


def _capture_trusted(segments: List[TranscriptSegment]) -> bool:
    """One capture scope means one diarization, so its ids already name voices."""
    scopes = {s.speaker_id_scope for s in segments if s.speaker_id != OMI_SPEAKER_ID_SENTINEL}
    return len(scopes) <= 1


def _without_resolution(
    conversation: Conversation,
    outcome: str,
    *,
    reason: str = 'none',
    force_unavailable: bool = False,
    diagnostics: Optional[Mapping[str, Any]] = None,
) -> None:
    segments = conversation.transcript_segments
    speaker_evidence.reason(outcome)
    owner_diagnostics.resolver_counts(**(diagnostics or {}))
    # Independent sync batches can each accept an owner in isolation. Without
    # conversation audio there is no evidence that their capture IDs name the
    # same voice. Withdraw only automatic claims when several scoped voices
    # claim the owner; the transactional manual receipt is reapplied on write.
    sync_owners = {
        (segment.speaker_id_scope, segment.speaker_id)
        for segment in segments
        if segment.is_user and (segment.speaker_id_scope or '').startswith('sync:')
    }
    if len(sync_owners) > 1:
        for segment in segments:
            if segment.is_user and segment.speaker_match_source == 'sync_embedding':
                segment.is_user = False
                segment.person_id = None
                segment.speaker_identity_status = SpeakerIdentityStatus.ambiguous
                segment.speaker_match_source = MATCH_SOURCE
    if not force_unavailable and _capture_trusted(segments):
        conversation.speaker_resolution = ConversationSpeakers(
            status='capture',
            version=RESOLUTION_VERSION,
            participant_speaker_ids=significant_capture_speaker_ids(segments),
        )
    else:
        conversation.speaker_resolution = ConversationSpeakers(status='unavailable', version=RESOLUTION_VERSION)
    OMI_CONVERSATION_SPEAKER_RESOLUTION_TOTAL.labels(outcome=outcome).inc()
    OMI_CONVERSATION_SPEAKER_RESOLUTION_REASONS_TOTAL.labels(outcome=outcome, reason=reason).inc()
    # A silent early return made a successful processing run indistinguishable
    # from a completed conversation-wide resolution. Keep this bounded and
    # anonymous: the conversation's captured speaker ids are not identities.
    fields = diagnostics or {}
    logger.info(
        'event=conversation_speaker_resolution outcome=%s status=%s segments=%d reason=%s stop=%s '
        'embeddable=%d pending=%d cache_hits=%d new_embeddings=%d valid_vectors=%d clip_skips=%d '
        'embed_failures=%d eligible=%d short=%d speech_seconds=%.3f excluded_id=%d excluded_speaker=%d '
        'requested=%d successful=%d invalid_vectors=%d missing_vectors=%d stale=%d clips=%d',
        outcome,
        conversation.speaker_resolution.status,
        len(segments),
        reason,
        fields.get('stop', 'none'),
        *(
            fields.get(key, 0)
            for key in (
                'embeddable',
                'pending',
                'cache_hits',
                'new_embeddings',
                'valid_vectors',
                'clip_skips',
                'embed_failures',
                'eligible',
                'short',
                'speech_seconds',
                'excluded_id',
                'excluded_speaker',
                'requested',
                'successful',
                'invalid_vectors',
                'missing_vectors',
                'stale',
                'clips',
            )
        ),
    )


def apply_speaker_resolution(
    conversation: Conversation,
    speaker_ids: Mapping[str, int],
    identities: Mapping[int, Identity],
    identity_statuses: Mapping[int, str],
    *,
    owner_voiceprint_available: bool,
    contradicted_segment_ids: Optional[set[str]] = None,
    scope: Optional[str] = None,
) -> None:
    scope = scope or f'conversation:{conversation.id}'
    origin = _started_at(conversation)
    contradicted = contradicted_segment_ids or set()
    preserved_voices = {
        new_id
        for segment in conversation.transcript_segments
        if not owner_voiceprint_available
        and segment.is_user
        and segment.id is not None
        and not (segment.id in contradicted and segment.speaker_label_source == 'auto')
        and (new_id := speaker_ids.get(segment.id)) is not None
        and (
            ((identity := identities.get(new_id)) is not None and not identity.is_user)
            or identity_statuses.get(new_id) == SpeakerIdentityStatus.no_match
        )
    }
    for segment in conversation.transcript_segments:
        if segment.id in contradicted and segment.speaker_label_source == 'auto':
            segment.is_user = False
            segment.person_id = None
            segment.speaker_identity_status = SpeakerIdentityStatus.unknown
            segment.speaker_match_source = None
            segment.speaker_label_source = None
        new_id = speaker_ids.get(segment.id) if segment.id else None
        if new_id is None:
            continue
        segment_scope = segment.speaker_id_scope or ''
        if (
            segment.audio_source is None
            and origin is not None
            and segment_scope.startswith(('sync:', 'final:batch:'))
            and not segment_scope.startswith(BATCH_CONVERSATION_SCOPE)
            and segment_scope not in ('sync:', 'final:batch:')
            and segment.audio_alignment != 'unplaced'
            and math.isfinite(segment.start)
            and math.isfinite(segment.end)
            and 0 <= segment.start < segment.end
        ):
            segment.audio_source = {
                'type': 'sync',
                'start': origin + segment.start,
                'end': origin + segment.end,
            }
        segment.assign_resolved_speaker(new_id, scope)
        identity = identities.get(new_id)
        if new_id in preserved_voices:
            # A reduced roster cannot reject an established owner or establish
            # the owner-versus-person margin for any segment of its voice. Keep
            # unlabeled members unlabeled. Manual receipts still win on write.
            continue
        if identity is not None:
            segment.is_user = identity.is_user
            segment.person_id = identity.person_id
            segment.speaker_identity_status = (
                SpeakerIdentityStatus.user if identity.is_user else SpeakerIdentityStatus.not_user
            )
            segment.speaker_match_source = MATCH_SOURCE
            segment.speaker_label_source = 'auto'
        elif new_id in identity_statuses:
            if identity_statuses[new_id] == SpeakerIdentityStatus.unknown:
                # No new identity evidence (missing prints/short audio) cannot
                # revoke an existing decision, including a prior partial pass.
                continue
            # refactor: superseded by utils.speakers.evidence.project_labels when SPEAKER_EVIDENCE_MODE=serve
            # Manual voices are absent; persistence reapplies the latest receipt.
            segment.is_user = False
            segment.person_id = None
            segment.speaker_identity_status = identity_statuses[new_id]
            segment.speaker_match_source = MATCH_SOURCE
            segment.speaker_label_source = None


_IDENTITY_FIELDS = (
    'id',
    'speaker_id',
    'speaker_id_scope',
    'is_user',
    'person_id',
    'speaker_identity_status',
    'speaker_match_source',
    'speaker_label_source',
)


def _apply_receipt_overlay(conversation: Conversation, receipt: Mapping[str, Any]) -> bool:
    """Replay the receipt onto the in-memory transcript; returns whether it bit."""
    current = [
        {field: getattr(segment, field) for field in _IDENTITY_FIELDS} for segment in conversation.transcript_segments
    ]
    speakers = receipt.get('speakers') or {}
    overrides = receipt.get('segments') or {}
    rejected = set(manual_rejected_speakers(receipt))
    matched = any(
        segment['id'] in overrides or str(segment['speaker_id']) in speakers or segment['speaker_id'] in rejected
        for segment in current
    )
    labeled_segments = apply_manual_assignments(current, dict(receipt))
    for segment, labeled in zip(conversation.transcript_segments, labeled_segments):
        segment.is_user = labeled['is_user']
        segment.person_id = labeled['person_id']
        segment.speaker_identity_status = labeled['speaker_identity_status']
        segment.speaker_match_source = labeled['speaker_match_source']
        segment.speaker_label_source = labeled['speaker_label_source']
    return matched


@owner_diagnostics.observe_resolver
def resolve_speakers_for_processing(
    uid: str,
    conversation: Any,
    *,
    budget_seconds: Optional[float] = None,
    max_embedding_attempts: Optional[int] = None,
    allow_owner_audio_repair: bool = True,
    final_pass_runner=None,
    skip_automatic: bool = False,
    claim_state: Optional[str] = None,
) -> bool:
    """Resolve voices and return whether the manual receipt was read and applied."""
    trace = resolver_trace()
    owner_diagnostics.resolver_counts(path=speaker_budget.current_path())
    if trace is not None and trace.pass_name == 'first':
        record_retry('first', 'entry', 'candidate')
    if not isinstance(conversation, Conversation) or not conversation.transcript_segments:
        if trace is not None and trace.pass_name == 'first':
            record_retry('first', 'skipped', 'empty_transcript')
        return False
    if trace is not None and trace.pass_name == 'first':
        record_retry('first', 'eligible', 'candidate')
    resolution = conversation.speaker_resolution
    if resolution is not None and has_batch_authority(conversation.transcript_segments):
        membership = transcript_membership(conversation.transcript_segments)
        if resolution.status == 'resolved' and resolution.input_membership_sha256 != membership:
            # A terminal whole-pass obligation may suppress new inference, but
            # its old snapshot cannot certify newly appended/rebased text.
            # This is speaker-result metadata, not a conversation lifecycle state.
            conversation.speaker_resolution = resolution = ConversationSpeakers(
                status='unavailable', version=resolution.version
            )
        resolution.input_membership_sha256 = membership
    evidence_token = None if skip_automatic else speaker_evidence.begin(conversation)
    try:
        updates = [s.speaker_match_scores for s in conversation.transcript_segments if s.speaker_match_scores]
        if updates:
            conversation.speaker_match_scores = match_scores.merge(conversation.speaker_match_scores, updates)
    except Exception:
        match_scores.record_failure(logger, reason='malformed_doc')
    began = time.monotonic()
    limit = speaker_budget.limit_seconds(began, budget_seconds)
    owner_diagnostics.resolver_counts(limit_s=round(limit))
    receipt: Mapping[str, Any] = {}
    receipt_read = False
    receipt_applied = False
    # Automatic abstention preserves existing labels on every exit, including
    # the no-resolution path's withdrawal of conflicting sync owner claims.
    preserved = [
        (s, {field: getattr(s, field) for field in (*_IDENTITY_FIELDS, 'speaker')})
        for s in conversation.transcript_segments
        if text_window_refusal(s.start, s.end) is not None
    ]
    try:
        receipt = conversations_db.get_manual_speaker_receipt(uid, conversation.id)
        receipt_read = True
        if receipt.get('speakers') or receipt.get('segments'):
            try:
                _apply_receipt_overlay(conversation, receipt)
            except Exception as error:
                logger.warning(
                    'event=conversation_speaker_resolution outcome=manual_receipt_failed exception_type=%s',
                    type(error).__name__,
                )
        # Batch authority survives admission rollback and subsequent resolution.
        batch_record = has_batch_authority(conversation.transcript_segments)
        batch_resolution = (conversation.private_cloud_sync_enabled or sync_off_enabled()) and batch_speakers_enabled(
            conversation.transcript_segments
        )
        # The kill switch also stops linking/naming when speaker evidence serves.
        if batch_record and not batch_resolution and not skip_automatic:
            # Legacy owner-safe abstention; manual receipts still win below.
            trusted = _capture_trusted(conversation.transcript_segments)
            _without_resolution(conversation, 'batch_authoritative', force_unavailable=not trusted)
            resolution = conversation.speaker_resolution
            if trusted and resolution is not None:
                resolution.participant_speaker_ids = significant_capture_speaker_ids(
                    [
                        segment
                        for segment in conversation.transcript_segments
                        if segment.speaker_match_source != 'batch_abstention'
                    ]
                )
        # Other final-pass authorities retain their existing bypass.
        final_record = (batch_record and not batch_resolution) or (
            not batch_record
            and authoritative_for(uid)
            and all(
                (segment.speaker_id_scope or '').startswith('final:') for segment in conversation.transcript_segments
            )
        )
        enabled = resolution_enabled()
        gate = owner_diagnostics.resolver_gate(
            skip_automatic, batch_record and not batch_resolution, final_record, enabled
        )
        if gate:
            resolver_reason(gate)
        if enabled and not final_record and not skip_automatic:
            if conversation.speaker_resolution is not None:
                conversation.speaker_resolution.owner_profile_compared = None
            _resolve(
                uid,
                conversation,
                receipt=receipt,
                max_embedding_attempts=max_embedding_attempts,
                allow_owner_audio_repair=allow_owner_audio_repair,
                deadline=began + limit,
            )
            speaker_label_rerun.offer(
                uid, conversation, elapsed=time.monotonic() - began, limit=limit, budget_seconds=budget_seconds
            )
    except Exception as error:
        resolver_reason('other')
        record_fallback(
            component='other',
            from_mode='conversation_speaker_resolution',
            to_mode='capture_speaker_ids',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        logger.warning(
            'event=conversation_speaker_resolution outcome=failed uid=%s conversation=%s exception_type=%s',
            uid,
            conversation.id,
            type(error).__name__,
        )
        if resolution_enabled() and not any(
            (segment.speaker_id_scope or '').startswith('final:batch:') for segment in conversation.transcript_segments
        ):
            _without_resolution(conversation, 'failed')
    finally:
        for segment, labels in preserved:
            for field, value in labels.items():
                setattr(segment, field, value)
        if trace is not None:
            record_retry(trace.pass_name, 'resolver_exit', trace.reason)
        # The persistence transaction reapplies this receipt, but the summary
        # prompt is built first. A resolved voice may include earlier unlabeled
        # fragments; apply the same authority to the in-memory transcript.
        # Resolution can run for minutes, so read the receipt again: a manual
        # "me" saved meanwhile must reach notes and memories, not only the
        # stored transcript. A failed re-read keeps the receipt already read.
        if receipt_read:
            try:
                receipt = conversations_db.get_manual_speaker_receipt(uid, conversation.id)
            except Exception as error:
                logger.warning(
                    'event=conversation_speaker_resolution outcome=manual_receipt_reread_failed exception_type=%s',
                    type(error).__name__,
                )
        if receipt_read and (receipt.get('speakers') or receipt.get('segments')):
            try:
                receipt_applied = _apply_receipt_overlay(conversation, receipt)
            except Exception as error:
                logger.warning(
                    'event=conversation_speaker_resolution outcome=manual_receipt_failed exception_type=%s',
                    type(error).__name__,
                )
        elif receipt_read:
            receipt_applied = True  # A successful read confirmed there is no manual receipt.
        if not skip_automatic:
            speaker_evidence.finish(evidence_token, uid, conversation, receipt if receipt_read else None)
        # The whole pass is the last automatic authority, after the evidence
        # projection, and must have a successfully read manual receipt.
        if receipt_read and resolution_enabled() and budget_seconds is None:
            from utils.conversations.final_pass_batch import run_batch_final_pass

            (final_pass_runner or run_batch_final_pass)(
                uid,
                conversation,
                receipt,
                load_prints=load_voiceprints_for_resolution,
                apply=apply_speaker_resolution,
                requeue=None,
            )
        resolution = conversation.speaker_resolution
        if (
            not skip_automatic
            and resolution_enabled()
            and resolution is not None
            and batch_speakers_enabled(conversation.transcript_segments)
        ):
            resolution.input_membership_sha256 = transcript_membership(conversation.transcript_segments)
    return receipt_applied


def completed_identity_retry_skip_reason(raw: Optional[Mapping[str, Any]]) -> Optional[str]:
    if not raw:
        return 'missing'
    if raw.get('status') != 'completed':
        return 'not_completed'
    for key, reason in (('deleted', 'deleted'), ('discarded', 'discarded'), ('is_locked', 'locked')):
        if raw.get(key):
            return reason
    if raw.get('source') in ('desktop', 'phone', 'phone_call'):
        return 'channel_source'
    if not raw.get('private_cloud_sync_enabled'):
        return 'private_cloud_disabled'
    if raw.get('updated_at') is None:
        return 'missing_revision'
    if derived_piece_ids(raw.get('transcript_segments') or []):
        # The batch final pass split segments by its per-word voices. This repair regroups by the units' original
        # labels, which every piece still carries, and would merge the pieces back into one voice.
        return 'split_by_final_pass'
    resolution = raw.get('speaker_resolution') or {}
    membership_current = not any(
        (s.get('speaker_id_scope') or '').startswith('final:batch:') for s in raw.get('transcript_segments') or []
    ) or resolution.get('input_membership_sha256') == transcript_membership(raw.get('transcript_segments') or [])
    if (
        membership_current
        and resolution.get('status') == 'resolved'
        and any(s.get('is_user') for s in raw.get('transcript_segments') or [])
    ):
        return 'already_resolved_owner'
    return None


def completed_identity_retry_eligible(raw: Optional[Mapping[str, Any]]) -> bool:
    return completed_identity_retry_skip_reason(raw) is None


def refresh_completed_speaker_identity(uid: str, conversation_id: str, *, candidate: Optional[dict] = None) -> bool:
    """Identity-only retry: advisory 5s budget, 24 model attempts, no profile repair.

    Desktop/channel admission stays unchanged. The selected snapshot retains
    its row CAS, so a concurrent manual write or deletion vetoes publication.
    """
    if candidate is None:
        record_retry('late', 'entry', 'candidate')
    failure = 'read_error'
    terminal_observed = False

    def observe_cas(stage, reason):
        nonlocal terminal_observed
        terminal_observed = True
        record_retry('late', stage, reason)

    try:
        raw = candidate if candidate is not None else conversations_db.get_conversation(uid, conversation_id)
        failure = 'processing_error'
        skip = completed_identity_retry_skip_reason(raw)
        if skip is not None or (raw or {}).get('id') != conversation_id:
            record_retry('late', 'skipped', skip or 'id_mismatch')
            return False
        assert raw is not None
        record_retry('late', 'eligible', 'candidate')
        conversation = Conversation(**raw)
        with identity_pass('late'):
            receipt_applied = resolve_speakers_for_processing(
                uid, conversation, budget_seconds=5.0, max_embedding_attempts=24, allow_owner_audio_repair=False
            )
        if not receipt_applied:
            record_retry(
                'late',
                'skipped',
                'manual_receipt_unavailable' if conversation.transcript_segments else 'empty_transcript',
            )
            return False
        payload = conversation.model_dump()
        committed = identity_updates_db.persist_speaker_resolution_if_current(
            uid,
            payload,
            expected_updated_at=raw['updated_at'],
            on_committed_identity=record_owner_identity_repair,
            on_outcome=observe_cas,
        )
        return committed
    except Exception as error:
        if not terminal_observed:
            record_retry('late', 'skipped', failure)
        logger.warning('event=speaker_identity_refresh outcome=failed exception_type=%s', type(error).__name__)
        return False


def _resolution_reason(placement_reasons: List[str]) -> str:
    """One bounded reason for a resolved/partial outcome from the placements used."""
    sources = set(placement_reasons)
    if not sources:
        return 'none'
    if len(sources) == 1:
        return sources.pop()
    return 'mixed'


NO_EMBEDDINGS_REASONS = frozenset(
    {
        'all_short',
        'no_eligible',
        'chunk_boundary',
        'clip_too_short',
        'embed_failed',
        'budget',
        'max_embeddings',
        'invalid_vector',
        'missing_vector',
        'no_clip',
    }
)


def _no_embeddings_diagnostics(
    segments: List[TranscriptSegment],
    vectors: Mapping[str, np.ndarray],
    pending: List[TranscriptSegment],
    new_embeddings: int,
    stop: str,
    diagnostics: EmbeddingDiagnostics,
    stale: List[str],
) -> Tuple[str, Dict[str, Any]]:
    non_omi = [s for s in segments if s.speaker_id != OMI_SPEAKER_ID_SENTINEL]
    eligible = [s for s in non_omi if s.id and isinstance(s.speaker_id, (int, str)) and str(s.speaker_id).isdigit()]
    long = [s for s in eligible if _duration(s) >= MIN_EMBED_SECONDS]
    pending_ids = {s.id for s in pending}
    available = [vectors[s.id] for s in long if s.id is not None and vectors.get(s.id) is not None]
    valid = sum(unit_voice_vector(v) is not None for v in available)
    invalid = len(available) - valid
    # Population first, then invalid evidence, capacity, operational failure,
    # clip refusal, and residual key/iterator inconsistencies. Mixed counts remain in the log.
    if not eligible:
        reason = 'no_eligible'
    elif not long:
        reason = 'all_short'
    elif invalid:
        reason = 'invalid_vector'
    elif stop in ('budget', 'max_embeddings'):
        reason = stop
    elif diagnostics.embed_failures:
        reason = 'embed_failed'
    elif diagnostics.chunk_boundary:
        reason = 'chunk_boundary'
    elif diagnostics.clip_too_short:
        reason = 'clip_too_short'
    elif new_embeddings or available:
        reason = 'missing_vector'
    else:
        reason = 'no_clip'
    fields = dict(
        stop=stop,
        embeddable=sum(_duration(s) >= MIN_EMBED_SECONDS for s in non_omi),
        pending=len(pending),
        cache_hits=sum(s.id in vectors and s.id not in pending_ids for s in long),
        new_embeddings=new_embeddings,
        valid_vectors=valid,
        clip_skips=diagnostics.clip_skips,
        embed_failures=diagnostics.embed_failures,
        eligible=len(eligible),
        short=sum(_duration(s) < MIN_EMBED_SECONDS for s in non_omi),
        speech_seconds=sum(_duration(s) for s in non_omi),
        excluded_id=sum(not s.id for s in non_omi),
        excluded_speaker=sum(not str(s.speaker_id).isdigit() for s in non_omi),
        requested=diagnostics.attempted,
        successful=new_embeddings,
        invalid_vectors=invalid,
        missing_vectors=len(long) - len(available),
        stale=len(stale),
        clips=diagnostics.clips,
    )
    return reason, fields


def _inventory_refusal_reason(index, placements, segments, invalid_text=()) -> str:
    """Classify an already taken global veto; no new placement/read/proof work."""
    if index.ambiguity:
        return 'global_manifest_ambiguity'
    invalid = list(invalid_text) + [
        s for s in segments if s.id in placements and placements[s.id].reason == 'invalid_window'
    ]
    if any(s.start == s.end for s in invalid):
        return 'zero_text_window'
    if invalid:
        return 'invalid_text_window'
    # An unvalidated index cannot demonstrate an actual coverage hole.
    if any(p.reason == 'uncovered_audio' for p in placements.values()):
        return 'uncovered_window' if index.validated else 'manifest_unvalidated'
    if not index.validated:
        return 'manifest_unvalidated'
    return 'capture_coverage_hole'


def _resolve(
    uid: str,
    conversation: Conversation,
    *,
    receipt: Mapping[str, Any],
    deadline: float,
    max_embedding_attempts: Optional[int] = None,
    allow_owner_audio_repair: bool = True,
) -> None:
    began = time.monotonic()
    segments = conversation.transcript_segments
    if not conversation.private_cloud_sync_enabled and sync_off_enabled() and batch_speakers_enabled(segments):
        resolution = resolve_sync_off(
            uid, conversation, receipt, deadline, load_voiceprints_for_resolution, apply_speaker_resolution
        )
        resolver_reason('no_vectors' if resolution is None else 'resolved' if resolution.coverage >= 0.9 else 'partial')
        return
    batch_resolution = conversation.private_cloud_sync_enabled and batch_speakers_enabled(segments)
    if batch_resolution and original_evidence_enabled():
        _resolve_original_batch(
            uid,
            conversation,
            receipt=receipt,
            deadline=deadline,
            max_embedding_attempts=max_embedding_attempts,
            allow_owner_audio_repair=allow_owner_audio_repair,
        )
        return
    input_ids = len({s.speaker_id for s in segments if s.speaker_id != OMI_SPEAKER_ID_SENTINEL})
    if not conversation.private_cloud_sync_enabled or not speaker_embedding_configured():
        resolver_reason('no_audio')
        owner_diagnostics.resolver_reason(
            'private_cloud_disabled' if not conversation.private_cloud_sync_enabled else 'endpoint_unconfigured'
        )
        _without_resolution(conversation, 'no_audio')
        return

    invalid_text = [s for s in segments if text_window_refusal(s.start, s.end) is not None]
    invalid_text_ids = {s.id for s in invalid_text if s.id is not None}
    trace = resolver_trace()
    if trace is not None:
        for reason in ('zero_text_window', 'invalid_text_window'):
            count = sum(text_window_refusal(s.start, s.end) == reason for s in invalid_text)
            if count:
                record_retry(trace.pass_name, 'segment_abstained', reason, count)

    embeddable = [s for s in segments if s.speaker_id != OMI_SPEAKER_ID_SENTINEL and _duration(s) >= MIN_EMBED_SECONDS]
    placements: Dict[str, AudioPlacement] = {}
    inventory_files: List[Any] = []
    index = PreparedAudioCoverage(validated=False)
    if embeddable:
        raw_files = conversation.audio_files or []
        audio_timeline = conversation.audio_timeline
        if audio_timeline is not None:
            audio_timeline = audio_timeline.model_dump(mode='python')

        def placement_mapping(audio_files: List[Any]) -> Dict[str, Any]:
            return {
                'id': conversation.id,
                'started_at': _started_at(conversation),
                'audio_timeline': audio_timeline,
                'audio_files': audio_files,
            }

        def place_segment(segment: TranscriptSegment, mapping: Dict[str, Any], index) -> AudioPlacement:
            placement = locate(
                mapping,
                segment.start,
                segment.end,
                segments=[segment.model_dump(mode='python')],
                capture_spans=True,
                coverage=index,
            )
            OMI_AUDIO_PLACEMENT_TOTAL.labels(reason=placement.reason).inc()
            return placement

        index = PreparedAudioCoverage(validated=False)
        mapping: Dict[str, Any] = {}
        span_total = 0
        for audio_file in raw_files:
            span_total += 1 + _manifest_span_load(audio_file)
            if span_total > MAX_PLACEMENT_SPANS:
                break
        if span_total <= MAX_PLACEMENT_SPANS:
            dumped_files = [f.model_dump(mode='python') if hasattr(f, 'model_dump') else f for f in raw_files]
            inventory_files = dumped_files
            mapping = placement_mapping(dumped_files)
            index = prepare_audio_coverage(dumped_files, deadline=deadline, max_spans=MAX_PLACEMENT_SPANS)
        for segment in segments:
            if time.monotonic() >= deadline:
                resolver_reason('placement_deadline')
                _without_resolution(conversation, 'unaligned_audio', reason='unplaced', force_unavailable=True)
                return
            if segment.id is None or segment.id in invalid_text_ids:
                continue
            placements[segment.id] = place_segment(segment, mapping, index)
        if mapping.get('started_at') is not None:
            placements.update(
                single_store_placements(
                    uid,
                    conversation.id,
                    segments,
                    placements,
                    index,
                    mapping['started_at'],
                    deadline,
                    max_spans=MAX_PLACEMENT_SPANS,
                )
            )

    clip_seconds: Dict[str, float] = {}
    cache_data = download_speaker_embedding_cache(uid, conversation.id)
    cache = decode_cache(cache_data, clip_seconds)
    cache_snapshot = dict(cache)
    prior_enrollment = auto_enroll.decode_evidence(cache_data)
    keys: Dict[str, str] = {}
    for segment in segments:
        if not segment.id or segment.id in invalid_text_ids:
            continue
        placement = placements.get(segment.id)
        if placement is not None and (placement.reason == 'capture_span' or placement.store) and placement.window:
            scope = segment.speaker_id_scope or ''
            historical = scope == f'conversation:{conversation.id}' or scope.startswith(
                ('legacy-conversation:', BATCH_CONVERSATION_SCOPE)
            )
            cached = cache.get(segment.id)
            if (
                historical
                and cached is not None
                and abs(cached[0] - _duration(segment)) <= 0.25 * max(_duration(segment), 1e-3)
            ):
                keys[segment.id] = segment.id
            else:
                keys[segment.id] = (
                    f'{CAPTURE_SPAN_KEY_PREFIX}{segment.id}:{placement.window[0]!r}:{placement.window[1]!r}'
                )
        else:
            keys[segment.id] = segment.id
    selected = set(keys.values())
    stale = [sid for sid in cache if sid not in selected]
    for sid in stale:
        del cache[sid]

    def needs_embedding(segment: TranscriptSegment) -> bool:
        if text_window_refusal(segment.start, segment.end) is not None:
            return False
        if segment.speaker_id == OMI_SPEAKER_ID_SENTINEL or _duration(segment) < MIN_EMBED_SECONDS:
            return False

        def cache_hit(key: str) -> bool:
            return key in cache and abs(cache[key][0] - _duration(segment)) <= 0.25 * max(_duration(segment), 1e-3)

        sid = segment.id
        if not sid:
            return True
        placement = placements.get(sid)
        placeable = placement is not None and placement.window is not None
        if placeable:
            key = keys[sid]
            # Legacy v1 vectors remain useful for grouping, but their nominal
            # transcript duration is not measured owner evidence. Verified PCM
            # must get a bounded fresh embedding before that vector can identify.
            measured = clip_seconds.get(key, 0.0)
            return not cache_hit(key) or not math.isfinite(measured) or measured <= 0.0
        if segment.audio_capture_start is not None or segment.audio_capture_end is not None:
            return True
        scope = segment.speaker_id_scope or ''
        if (
            segment.id
            and (
                scope == f'conversation:{conversation.id}'
                or scope.startswith(('legacy-conversation:', BATCH_CONVERSATION_SCOPE))
            )
            and cache_hit(segment.id)
        ):
            return False
        return True

    pending = [s for s in segments if needs_embedding(s)]
    abstained = set(invalid_text_ids)
    provider_keys = batch_provider_keys(segments) if batch_resolution else {}
    if batch_resolution:
        abstained.update(
            s.id
            for s in segments
            if s.id
            and (
                s.id not in provider_keys
                or s.speaker_match_source == 'batch_abstention'
                or (s.speaker or '').startswith('BATCH_UNASSIGNED_')
            )
        )
    if embeddable:
        # One missing provider window does not invalidate other proven windows.
        # It must never borrow the nearest voice or a bare legacy cache entry.
        # Manifest contradictions and known coverage holes still refuse globally.
        all_usable_invalid = bool(invalid_text) and not any(s.id not in invalid_text_ids for s in embeddable)
        # Superseded by per-window abstention for the per_window_evidence cohort
        if not per_window_evidence(uid, segments) and (
            index.ambiguity
            or all_usable_invalid
            or any(p.reason in ('uncovered_audio', 'invalid_window') for p in placements.values())
            or any(
                s.audio_capture_start is not None
                and s.audio_capture_end is not None
                and not index.covers(s.audio_capture_start, s.audio_capture_end)
                for s in segments
            )
        ):
            resolver_reason(
                _inventory_refusal_reason(index, placements, segments, invalid_text if all_usable_invalid else ())
            )
            _without_resolution(conversation, 'unaligned_audio', reason='unverified_inventory', force_unavailable=True)
            return

        def historical_cache(segment):
            scope = segment.speaker_id_scope or ''
            return (
                segment.audio_capture_start is None
                and segment.audio_capture_end is None
                and (
                    scope == f'conversation:{conversation.id}'
                    or scope.startswith(('legacy-conversation:', BATCH_CONVERSATION_SCOPE))
                )
                and segment.id in cache
                and not needs_embedding(segment)
            )

        abstained |= {
            s.id
            for s in segments
            if s.id and (s.id not in placements or placements[s.id].window is None) and not historical_cache(s)
        }
        pending = [s for s in pending if s.id not in abstained and s.id is not None]
        if abstained and not pending and not any(s.id not in abstained and s.id in cache for s in segments):
            resolver_reason('manifest_unvalidated' if not index.validated else 'no_proven_window')
            _without_resolution(conversation, 'unaligned_audio', reason='unplaced', force_unavailable=True)
            return
    read_session = None
    if pending:
        read_session = _verified_read_session(uid, conversation, inventory_files, pending, placements, deadline)
        if read_session is None:
            _without_resolution(conversation, 'unaligned_audio', reason='unverified_inventory', force_unavailable=True)
            return
        verified = getattr(read_session, 'verified_segment_ids', None)
        if verified is not None:
            abstained.update(s.id for s in pending if s.id is not None and s.id not in verified)
            pending = [s for s in pending if s.id in verified]
    speaker_evidence.window_abstentions(placements, abstained)
    diagnostics = EmbeddingDiagnostics()
    measured_windows: Dict[str, Tuple[float, float]] = {}
    try:
        new_embeddings, stop = _embed_missing(
            uid,
            conversation,
            pending,
            cache,
            deadline,
            placements=placements,
            keys=keys,
            session=read_session,
            diagnostics=diagnostics,
            evidence_seconds=clip_seconds,
            measured_windows=measured_windows,
            max_attempts=max_embedding_attempts,
        )
    finally:
        if read_session is not None and getattr(read_session, 'max_pcm_bytes', None) is not None:
            read_session.release_pcm()
    owner_diagnostics.resolver_counts(
        attempted=diagnostics.attempted,
        successful=new_embeddings,
        failed=diagnostics.embed_failures,
        embeddable=len(embeddable),
        pending=len(pending),
        stop=stop,
    )
    if new_embeddings or stale:
        bindings = auto_enroll.evidence_bindings(segments, keys, placements, measured_windows, prior_enrollment)
        bindings = auto_enroll.accepted_bindings(bindings, cache, cache_snapshot, prior_enrollment)
        upload_speaker_embedding_cache(
            uid,
            conversation.id,
            encode_cache(cache, clip_seconds, bindings),
        )

    vectors = {
        segment.id: cache[keys[segment.id]][1]
        for segment in segments
        if segment.id in keys and keys[segment.id] in cache and segment.id not in abstained
    }
    # Evidence duration is identity policy, independent of score instrumentation.
    # Older v1 entries remain useful for grouping; without clip metadata they
    # contribute no claimed owner evidence until new verified audio is embedded.
    score_durations = measured_embedding_seconds(segments, vectors, keys, clip_seconds, placements, MAX_CLIP_SECONDS)
    owner_diagnostics.resolver_counts(
        attempted=diagnostics.attempted,
        successful=new_embeddings,
        failed=diagnostics.embed_failures,
        embeddable=len(embeddable),
        pending=len(pending),
        cache_hits=sum(s.id in keys and keys[s.id] in cache_snapshot for s in embeddable),
        valid_vectors=len(vectors),
        stop=stop,
        stop_reason=stop,
    )
    voiceprints = load_voiceprints_for_resolution(uid, allow_audio_repair=allow_owner_audio_repair)
    owner_diagnostics.resolver_counts(owner_profile_available=int(OWNER_IDENTITY in voiceprints))
    manual_speakers = _manual_speakers(receipt)
    resolution = resolve_conversation_speakers(
        segments,
        vectors,
        manual_speakers=manual_speakers,
        voiceprints=voiceprints,
        embedding_seconds=score_durations,
        abstained_segment_ids=abstained,
        grouping='batch_authoritative' if batch_resolution else 'incumbent',
        provider_keys=provider_keys if batch_resolution else None,
        grouping_deadline=min(deadline, time.monotonic() + 2.0) if batch_resolution else float('inf'),
    )
    if resolution is None:
        reason, fields = _no_embeddings_diagnostics(
            segments, vectors, pending, new_embeddings, stop, diagnostics, stale
        )
        resolver_reason(
            reason
            if reason in ('all_short', 'no_eligible')
            else (
                'embedding_budget'
                if reason in ('budget', 'max_embeddings')
                else 'embedding_failed' if reason == 'embed_failed' else 'no_vectors'
            )
        )
        _without_resolution(conversation, 'no_embeddings', reason=reason, diagnostics=fields)
        return

    resolution = (
        resolution
        if batch_resolution
        else compare_and_select(
            uid,
            conversation,
            resolution,
            vectors,
            manual_speakers=manual_speakers,
            voiceprints=voiceprints,
            embedding_seconds=score_durations,
            abstained_segment_ids=abstained,
            receipt=receipt,
        )
    )

    try:
        retained = [r for r in (conversation.speaker_match_scores or []) if r['stage'] != 'resolution']
        conversation.speaker_match_scores = match_scores.merge(retained, resolution.match_scores)
    except Exception:
        match_scores.record_failure(logger, reason='malformed_doc')
    speaker_evidence.capture_resolution(resolution)
    apply_speaker_resolution(
        conversation,
        resolution.speaker_ids,
        resolution.voice_identities,
        resolution.voice_identity_statuses,
        owner_voiceprint_available=resolution.owner_voiceprint_available,
        contradicted_segment_ids=resolution.contradicted_segment_ids,
        scope=f'{BATCH_CONVERSATION_SCOPE}{conversation.id}' if batch_resolution else None,
    )
    owner_diagnostics.owner_matches(resolution)
    if resolution.coverage >= MIN_RESOLVED_COVERAGE:
        conversation.speaker_resolution = ConversationSpeakers(
            status='resolved',
            version=RESOLUTION_VERSION,
            participant_speaker_ids=resolution.significant_speaker_ids,
            owner_profile_compared=owner_comparison_receipt(
                segments,
                resolution.speaker_ids,
                resolution.voice_identity_statuses,
                owner_voiceprint_available=resolution.owner_voiceprint_available,
                complete=resolution.coverage == 1.0 and getattr(voiceprints, 'complete', True),
                voice_distances=resolution.voice_distances,
            ),
        )
    else:
        # Voices found so far are applied, but the rest of the conversation is
        # still capture's numbering; the next processing run resumes from the cache.
        conversation.speaker_resolution = ConversationSpeakers(status='unavailable', version=RESOLUTION_VERSION)
    resolver_reason('resolved' if resolution.coverage >= MIN_RESOLVED_COVERAGE else 'partial')
    outcome = 'resolved' if resolution.coverage >= MIN_RESOLVED_COVERAGE else f'partial_{stop}'
    if not pending and embeddable:
        outcome_reason = 'cached'
    else:
        outcome_reason = _resolution_reason([placements[s.id].reason for s in pending if s.id in placements])
    OMI_CONVERSATION_SPEAKER_RESOLUTION_TOTAL.labels(outcome=outcome).inc()
    OMI_CONVERSATION_SPEAKER_RESOLUTION_REASONS_TOTAL.labels(outcome=outcome, reason=outcome_reason).inc()
    OMI_CONVERSATION_SPEAKER_RESOLUTION_VOICES.labels(stage='input').observe(input_ids)
    OMI_CONVERSATION_SPEAKER_RESOLUTION_VOICES.labels(stage='resolved').observe(resolution.stats['voices'])
    logger.info(
        'event=conversation_speaker_resolution outcome=%s segments=%d input_ids=%d '
        'voices=%d participants=%d embedded=%d new_embeddings=%d voice_identities=%d owner_contended=%d '
        'coverage=%.2f stop=%s seconds=%.1f reason=%s embeddable=%d pending=%d cache_hits=%d '
        'valid_vectors=%d clip_skips=%d embed_failures=%d',
        outcome,
        len(segments),
        input_ids,
        resolution.stats['voices'],
        len(resolution.significant_speaker_ids),
        resolution.embedded_segments,
        new_embeddings,
        len(resolution.voice_identities),
        resolution.stats['owner_contended'],
        resolution.coverage,
        stop,
        time.monotonic() - began,
        outcome_reason,
        len(embeddable),
        len(pending),
        len(embeddable) - len(pending),
        resolution.embedded_segments,
        diagnostics.clip_skips,
        diagnostics.embed_failures,
    )


def _resolve_original_batch(uid, conversation, *, receipt, deadline, max_embedding_attempts, allow_owner_audio_repair):
    from utils.conversations import batch_identity_evidence

    if not speaker_embedding_configured():
        resolver_reason('endpoint_unconfigured')
        conversation.speaker_resolution = ConversationSpeakers(status='unavailable', version=RESOLUTION_VERSION)
        return
    seconds = {}
    cache = decode_cache(download_speaker_embedding_cache(uid, conversation.id), seconds)
    # This path never consumes playback/sentence vectors or promotes them to
    # original-unit evidence. Keep only current bounded original-unit entries.
    cache = {key: value for key, value in cache.items() if key.startswith('batch-unit:')}
    try:
        evidence = batch_identity_evidence.load(
            uid,
            conversation,
            deadline,
            cache=cache,
            clip_seconds=seconds,
            extract=extract_embedding_from_bytes,
            max_attempts=(
                min(_max_new_embeddings(), max_embedding_attempts)
                if max_embedding_attempts is not None
                else _max_new_embeddings()
            ),
            reason=resolver_reason,
        )
        if evidence is None:
            conversation.speaker_resolution = ConversationSpeakers(status='unavailable', version=RESOLUTION_VERSION)
            return
        keys = batch_provider_keys(conversation.transcript_segments)
        abstained = {
            s.id
            for s in conversation.transcript_segments
            if s.id not in evidence.vectors or s.id not in keys or text_window_refusal(s.start, s.end) is not None
        }
        voiceprints = load_voiceprints_for_resolution(uid, allow_audio_repair=allow_owner_audio_repair)
        result = resolve_conversation_speakers(
            conversation.transcript_segments,
            evidence.vectors,
            manual_speakers=_manual_speakers(receipt),
            voiceprints=voiceprints,
            embedding_seconds=evidence.seconds,
            abstained_segment_ids=abstained,
            grouping='batch_authoritative',
            provider_keys=keys,
            grouping_deadline=min(deadline, time.monotonic() + 2),
        )
        evidence.validate()
        owner_diagnostics.resolver_counts(
            owner_profile_available=OWNER_IDENTITY in voiceprints,
            attempted=evidence.attempted,
            successful=evidence.successful,
            cache_hits=evidence.cache_hits,
            valid_vectors=len(evidence.vectors),
        )
        owner_diagnostics.owner_matches(result)
        if evidence.successful and evidence.upload_fits():
            # Bounded per-conversation encrypted cache, with existing erasure.
            # Never publish original-unit centroids as enrollment candidates.
            upload_speaker_embedding_cache(uid, conversation.id, encode_cache(cache, seconds))
            evidence.validate()  # Without an upload, the check above already precedes publication.
        for segment in conversation.transcript_segments:
            segment.speaker_word_seconds = (evidence.word_seconds or {}).get(segment.id)
        if result is None:
            resolver_reason('no_vectors')
            conversation.speaker_resolution = ConversationSpeakers(status='unavailable', version=RESOLUTION_VERSION)
            return
        speaker_evidence.capture_resolution(result)
        apply_speaker_resolution(
            conversation,
            result.speaker_ids,
            result.voice_identities,
            result.voice_identity_statuses,
            owner_voiceprint_available=result.owner_voiceprint_available,
            contradicted_segment_ids=result.contradicted_segment_ids,
            scope=f'{BATCH_CONVERSATION_SCOPE}{conversation.id}',
        )
        conversation.speaker_resolution = ConversationSpeakers(
            status='resolved' if result.coverage >= MIN_RESOLVED_COVERAGE else 'unavailable',
            version=RESOLUTION_VERSION,
            participant_speaker_ids=result.significant_speaker_ids,
            input_membership_sha256=transcript_membership(conversation.transcript_segments),
            owner_profile_compared=owner_comparison_receipt(
                conversation.transcript_segments,
                result.speaker_ids,
                result.voice_identity_statuses,
                owner_voiceprint_available=result.owner_voiceprint_available,
                complete=result.coverage == 1.0 and getattr(voiceprints, 'complete', True),
                voice_distances=result.voice_distances,
            ),
        )
        retained = [r for r in (conversation.speaker_match_scores or []) if r['stage'] != 'resolution']
        conversation.speaker_match_scores = match_scores.merge(retained, result.match_scores)
        resolver_reason('resolved' if result.coverage >= MIN_RESOLVED_COVERAGE else 'partial')
    except Exception as error:
        from utils.conversations.final_pass_errors import error_details

        resolver_reason(error_details(error.__cause__ or error)['reason'])
        conversation.speaker_resolution = ConversationSpeakers(status='unavailable', version=RESOLUTION_VERSION)
        record_fallback(
            component='other',
            from_mode='conversation_speaker_resolution',
            to_mode='capture_speaker_ids',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        logger.warning('event=batch_identity_evidence outcome=unavailable exception_type=%s', type(error).__name__)
