"""Original staged-unit evidence for the existing sync-on batch linker.

Reconstruct projection membership on the pinned result clock, never on rebased
playback offsets. Per-label extraction replaces the sentence extraction path.
Only the existing encrypted conversation cache is written; no enrollment,
retention extension, whole-pass diarization or transcription is performed.
"""

import hashlib
import math
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from google.api_core.exceptions import DeadlineExceeded

from config.batch_conversation_speakers import batch_unit_scope, vendor_evidence_refused
from config.refactor_modes import default_on
from utils.batch_pipeline import go_unit_slots, go_units, voice_centroids
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.conversations.speaker_embed_order import longest_first
from utils.conversations.speaker_resolution_inputs import batch_provider_keys
from utils.conversations.final_pass_dependencies import transient_cause
from utils.conversations.unit_fanout import fan_out
from utils.speaker_tag_prompts.clips import pcm_to_wav
from utils.observability.owner_recognition_diagnostics import batch_embedding, read_stop, resolver_counts
from utils.executors import BATCH_IDENTITY_REVALIDATION_WORKERS, batch_identity_revalidation_executor

LONGEST_UNIT_FIRST_ENV = 'SPEAKER_RESOLUTION_LONGEST_UNIT_FIRST'
# Every decoded unit is revalidated (one reference transaction plus source
# fences) before anything leaves this invocation: before the cache upload and
# again before publication (``speaker_resolution._resolve_original_batch``).
# Decoding stops early enough to leave room for those passes, and they run
# concurrently. A unit is also checked inline just before its audio is sent for
# a new embedding; units served from the cache or without eligible labels send
# nothing, so they skip that serial check (ro-prod 2026-12-13: the serial checks
# plus a third, back-to-back pass spent revalidation p50 13.8 s of the 45 s
# budget on the 208 exits that then failed in ``revalidation_s``; SCA-8833).
REVALIDATION_WORKERS = BATCH_IDENTITY_REVALIDATION_WORKERS
REVALIDATION_PASSES = 2
# Voiceprint load, grouping (bounded at 2 s) and cache upload: p95 2.6 s, p99 5.7 s (ro-prod 2026-12-13).
POST_DECODE_SECONDS = 4.0
# A pass shares its pool with other conversations, so it can run this much longer than measured.
PASS_MARGIN = 1.5
UPLOAD_SECONDS = 1.0
# Never let the reserve take more than this share of the whole budget.
MAX_RESERVE_SHARE = 0.4
DEFAULT_CHECK_SECONDS = 0.5


def waves(checks):
    """Rounds of parallel checks in one pass; the calling thread's own reads are left out as slack."""
    return math.ceil(checks / REVALIDATION_WORKERS)


def revalidation_reserve(checks, check_seconds, budget_seconds):
    """Seconds to keep free after decoding ``checks + 1`` units.

    ``check_seconds`` starts with the reference lookups' time per wave: the same reads on as many threads, so it
    already carries this process's load. Inline checks, made later and one at a time, can only raise it.
    """
    per_wave = (
        max(check_seconds[0], sum(check_seconds) / len(check_seconds)) if check_seconds else DEFAULT_CHECK_SECONDS
    )
    wanted = REVALIDATION_PASSES * waves(checks + 1) * per_wave * PASS_MARGIN + POST_DECODE_SECONDS
    return min(wanted, MAX_RESERVE_SHARE * max(0.0, budget_seconds))


def check_all(checks, waited=None):
    """True when every check ran and passed; the first raised error propagates.

    ``waited`` receives how long the last check of this pass waited to start, so
    a slow pass can be told apart from a saturated shared executor.
    """
    checks = go_units.joined(checks)
    if len(checks) <= 1:
        return all(check() for check in checks)
    submitted = time.monotonic()
    started = []

    def run(check):
        started.append(time.monotonic())
        return check()

    results = fan_out(
        batch_identity_revalidation_executor,
        run,
        checks,
        stop=lambda result: result.exception() is not None or not result.result(),
    )
    if waited is not None and started:
        waited(max(started) - submitted)
    return all(result.result() for result in results)


@dataclass
class BatchEvidence:
    vectors: dict
    seconds: dict
    validate: Callable[[], None]
    attempted: int = 0
    successful: int = 0
    cache_hits: int = 0
    word_seconds: dict = field(default_factory=dict)
    # Whether the cache upload and the second pass it requires still fit. If not, skip both: the pass that
    # just succeeded is then the last step before publication, as when nothing was embedded.
    upload_fits: Callable[[], bool] = lambda: True


def can_hold_voice(segment, keys):
    """Whether a stored segment may take an original-unit voice vector at all."""
    return (
        segment.id in keys
        and segment.speaker_match_source != 'batch_abstention'
        and not vendor_evidence_refused(segment)
        and segment.end > segment.start
    )


def decode_order(references, segments, keys):
    """``references`` with the units holding the most speech still to be voiced first; ties keep the given order.

    Units arrive in id (hash) order. A run stopped by its time limit then kept whichever units sorted first, and the
    one holding most of a long conversation could be the one never opened. Only segments of a second or more count,
    because shorter ones never receive a vector.
    """
    if not default_on(LONGEST_UNIT_FIRST_ENV):
        return references
    speech = dict.fromkeys(references, 0.0)
    for segment in segments:
        unit = (batch_unit_scope(segment) or '').removeprefix('final:batch:')
        if unit in speech and can_hold_voice(segment, keys) and segment.end - segment.start >= 1:
            speech[unit] += segment.end - segment.start
    return {unit: references[unit] for unit in longest_first(list(references), speech.__getitem__)}


def load(uid, conversation, deadline, *, cache, clip_seconds, extract, max_attempts, reason):
    # Import only on this admitted path; reconstruction is shared with the
    # final pass, but its GPU runner, budget reservation and admission are not.
    from utils.conversations import final_pass_batch as batch
    from utils.batch_pipeline.artifact_policy import StagingBucketUnconfigured

    keys = batch_provider_keys(conversation.transcript_segments)
    units = sorted(
        {
            scope.removeprefix('final:batch:')
            for s in conversation.transcript_segments
            if (scope := batch_unit_scope(s)) and not vendor_evidence_refused(s)
        }
    )
    if len(units) > batch.MAX_UNITS:
        raise OverflowError('unit limit')
    budget_seconds = deadline - time.monotonic()
    budget = ArtifactReadBudget(deadline, 128 * 1024 * 1024, batch.MAX_UNITS * 2)
    store = batch.FirestoreStore(f'batch_pipeline_{batch.current_stage()}')
    try:
        artifacts = batch.artifacts_for(store)
    except StagingBucketUnconfigured:
        # Pusher runs this resolver but cannot read the staging bucket. It
        # raised RuntimeError here on every batch conversation (ro-prod
        # 2026-12-10, about 140 an hour); refuse typed, before any read.
        reason('endpoint_unconfigured')
        resolver_counts(stop_stage='reference_read_s', stop_reason='endpoint_unconfigured')
        return None
    diagnostics = {}
    failure = batch.UnitFailureContext()
    timings = dict.fromkeys(
        ('reference_read_s', 'artifact_decode_s', 'embedding_s', 'revalidation_s', 'revalidation_wait_s'), 0.0
    )

    @contextmanager
    def measured(stage):
        began = time.monotonic()
        try:
            yield
        except Exception:
            resolver_counts(stop_stage=stage, stop_reason='failed')
            raise
        finally:
            timings[stage] += time.monotonic() - began
            resolver_counts(**timings)

    resolver_counts(effective_attempt_cap=max_attempts, stop_reason='complete')
    with measured('reference_read_s'):
        try:
            references = batch.read_unit_references(store, uid, conversation, units, budget, diagnostics, failure)
        except (ArtifactReadLimit, TimeoutError, DeadlineExceeded):
            reason('read_budget')
            resolver_counts(stop_stage='reference_read_s', stop_reason='read_budget')
            read_stop(budget.deadline, time.monotonic())
            return None  # No references passed the complete privacy and ownership check.
    if any(not reference[2].private_cloud_sync_enabled for reference in references.values()):
        reason('private_cloud_disabled')
        resolver_counts(stop_stage='reference_read_s', stop_reason='private_cloud_disabled')
        raise PermissionError('source privacy forbids durable identity evidence')
    references = decode_order(references, conversation.transcript_segments, keys)
    # Whole-unit sharing, erasure, expiry and receipt ownership refusals are
    # intentionally identical to the established reconstruction contract.
    checks = []
    check_seconds = [timings['reference_read_s'] / waves(len(units))] if references else []
    result = BatchEvidence({}, {}, lambda: None)
    active_cache_keys = set()
    original_turns = {}
    used_windows = []
    segments = {s.id: s for s in conversation.transcript_segments}
    work_deadline = deadline
    try:
        decoded = iter(
            batch.decode_unit_evidence(
                uid,
                conversation,
                references,
                store,
                artifacts,
                budget,
                deadline,
                diagnostics,
                failure,
                identity_turns=original_turns,
            )
        )
        while True:
            # Reads, embedding and the next decode all stop at the work
            # deadline; the remainder belongs to revalidation.
            work_deadline = deadline - revalidation_reserve(len(go_units.joined(checks)), check_seconds, budget_seconds)
            budget.deadline = work_deadline
            if time.monotonic() >= work_deadline:
                raise ArtifactReadLimit('artifact read deadline')
            with measured('artifact_decode_s'):
                entry = next(decoded, None)
            if entry is None:
                break
            item, pcm, words, validate = entry
            del entry
            checks.append(validate)
            unit = item.segment_id
            reference = references[unit]
            # Includes pinned audio/result URIs, privacy generation, projection
            # binding and policy. A replaced result can never reuse an old vector.
            binding_key = hashlib.sha256(repr(reference).encode()).hexdigest()
            by_label = {}
            for word in words:
                sid = word['segment_id']
                segment = segments.get(sid)
                if segment is None or not can_hold_voice(segment, keys):
                    continue
                label = word['projection_speaker'][1]
                by_label.setdefault(label, []).append(word)
            by_label = {
                label: local
                for label, local in by_label.items()
                if any(segments[w['segment_id']].end - segments[w['segment_id']].start >= 1 for w in local)
            }
            hits = {}
            for label, local in by_label.items():
                # Membership/text qualification occurred in the shared decoder.
                # Limit the clip to current, proven words, excluding donor text.
                geometry = sorted((w['segment_id'], tuple(w['timestamp'])) for w in local)
                key = 'batch-unit:' + hashlib.sha256(repr((binding_key, label, geometry)).encode()).hexdigest()
                cached = cache.get(key)
                seconds = clip_seconds.get(key, 0)
                if (
                    cached is not None
                    and np.asarray(cached[1]).size == voice_centroids.DIMENSION
                    and np.isfinite(cached[1]).all()
                    and 0 < seconds <= voice_centroids.MAX_CLIP_SECONDS
                ):
                    hits[label] = (cached[1], seconds)
                    result.cache_hits += 1
                    batch_embedding('cached')
                by_label[label] = (local, key)
                active_cache_keys.add(key)
            measured_windows = {}
            if by_label:
                # Include all labels when subtracting overlap, even cached labels.
                all_turns = []
                for turn in original_turns[unit]:
                    label = turn['speaker']
                    # Every other original label remains an overlap veto,
                    # including a label without eligible current words.
                    if label not in by_label:
                        all_turns.append(turn)
                        continue
                    for word in by_label[label][0]:
                        low = max(turn['start'], word['timestamp'][0])
                        high = min(turn['end'], word['timestamp'][1])
                        if high > low:
                            all_turns.append(dict(speaker=label, start=low, end=high))

                def embed(clip):
                    if result.attempted >= max_attempts or time.monotonic() >= work_deadline:
                        raise TimeoutError('batch identity embedding budget')
                    result.attempted += 1
                    batch_embedding('attempted')
                    go_slot = isinstance(item, go_units.GoUnit)
                    with go_unit_slots.slot(uid, work_deadline) if go_slot else nullcontext():
                        # The wait may outlast the check made before this piece.
                        if go_slot and not validate():
                            raise PermissionError('batch evidence changed')
                        vector = extract(
                            clip, 'batch_voice.wav', timeout=min(10, work_deadline - time.monotonic()), use_cache=False
                        )
                    result.successful += 1
                    batch_embedding('successful')
                    return vector

                # The extractor must skip cached labels, while retaining their
                # intervals as overlap exclusions. No extra model pass for a hit.
                missing = [label for label in by_label if label not in hits]

                # Under the attempt cap, embed the labels holding the most proven word speech.
                def speech(label):
                    return sum(w['timestamp'][1] - w['timestamp'][0] for w in by_label[label][0])

                allowed = set(longest_first(missing, speech)[: max(0, max_attempts - result.attempted)])
                if len(allowed) < len(missing):
                    resolver_counts(stop_reason='max_embeddings')
                if allowed:
                    # This unit's audio is about to leave for a new embedding.
                    with measured('revalidation_s'):
                        began = time.monotonic()
                        if not validate():
                            raise PermissionError('batch evidence changed')
                        check_seconds.append(time.monotonic() - began)
                with measured('embedding_s'):
                    payload = voice_centroids.extract(
                        pcm_to_wav(pcm),
                        all_turns,
                        item.capture_at,
                        embed,
                        execution_deadline=work_deadline,
                        exclude_labels={turn['speaker'] for turn in all_turns} - allowed,
                        measured_windows=measured_windows,
                    )
                for row in payload['labels']:
                    label = row['label']
                    vector = np.asarray(row['vector'], dtype=np.float32)
                    seconds = row['seconds']
                    hits[label] = (vector, seconds)
                    key = by_label[label][1]
                    cache[key] = (seconds, vector)
                    clip_seconds[key] = seconds
            del pcm
            for label, (vector, seconds) in hits.items():
                # Capture-clock union prevents live/WAL duplicates or
                # overlapping original units from multiplying the 5s floor.
                fresh_seconds = 0.0
                for low, high in measured_windows.get(label, []):
                    fresh = [(low, high)]
                    for used_low, used_high in used_windows:
                        fresh = [
                            part
                            for a, b in fresh
                            for part in ((a, min(b, used_low)), (max(a, used_high), b))
                            if part[1] > part[0]
                        ]
                    fresh_seconds += sum(b - a for a, b in fresh)
                    used_windows.append((low, high))
                seconds = min(seconds, fresh_seconds)
                local = by_label[label][0]
                for sid in dict.fromkeys(w['segment_id'] for w in local):
                    spans = sorted(tuple(w['timestamp']) for w in local if w['segment_id'] == sid)
                    union = []
                    for low, high in spans:
                        if union and low <= union[-1][1]:
                            union[-1] = (union[-1][0], max(high, union[-1][1]))
                        else:
                            union.append((low, high))
                    result.word_seconds[sid] = sum(high - low for low, high in union)
                # Each unique clip contributes measured evidence once per unit
                # label, even when the label supplies many sentence vectors.
                for sid in dict.fromkeys(w['segment_id'] for w in local):
                    segment = segments[sid]
                    if segment.end - segment.start < 1:
                        continue
                    result.vectors[sid] = vector
                    assigned = min(seconds, segment.end - segment.start)
                    result.seconds[sid] = assigned
                    seconds -= assigned
            for refusal in set(diagnostics.values()):
                reason(refusal)
    except Exception as error:
        # A request cut off by the work deadline raises its own client's timeout type. A refusal still discards
        # everything, and whatever is kept here must pass both ``revalidate`` calls below.
        cut_off = time.monotonic() >= work_deadline and transient_cause(error) is not None
        if not cut_off and not isinstance(error, (ArtifactReadLimit, TimeoutError, DeadlineExceeded)):
            raise
        # A bounded partial result can still qualify earlier proven units.
        # No retry or playback extraction is added within this invocation.
        reason('read_budget')
        resolver_counts(stop_reason='read_budget')
        read_stop(budget.deadline, time.monotonic())  # the work deadline once set; object/byte/attempt caps: 'cap'

    def waited(seconds):
        timings['revalidation_wait_s'] += seconds

    pass_seconds = [0.0]

    def revalidate():
        with measured('revalidation_s'):
            began = time.monotonic()
            if not check_all(checks, waited):
                raise PermissionError('batch evidence changed')
            pass_seconds.append(time.monotonic() - began)

    # The caller revalidates before the cache upload and before publication;
    # until then the evidence only feeds in-process grouping.
    for key in list(cache):
        if key not in active_cache_keys:
            cache.pop(key)
    result.validate = revalidate
    result.upload_fits = lambda: deadline - time.monotonic() >= UPLOAD_SECONDS + PASS_MARGIN * pass_seconds[-1]
    return result
