"""Original staged-unit evidence with the per-unit network waits side by side.

Reliability experiment ``parallel_speaker_evidence`` (config/reliability_experiments.py), per account.
``batch_identity_evidence.load`` handles one staged unit at a time: reference read, result and audio reads,
a fence check, one voice-vector request per label, and at the end one more fence check per unit. Almost all of
that time is waiting on Firestore, storage and the voice-vector service, so it grows with the number of units.

``load`` here returns the same ``BatchEvidence`` for the same inputs. Only the waits leave the caller's
thread, a bounded number at a time (``units_at_once``): the reference reads, the result and audio reads, each
unit's fence check and voice-vector requests, and the closing fence checks. Everything whose outcome depends
on unit order stays on the caller's thread and runs in unit order, as the serial code does:

- decoding (``final_pass_batch.decode_unit_evidence`` is called once, unchanged, and is handed reads that
  were started ahead of it);
- the shared read allowance: each concurrent read spends a private allowance and its spend is charged to the
  shared one when the decoder asks for that read, so a ceiling refuses the same read it would serially;
- the attempt allowance: a unit's requests start ahead only while earlier units cannot use up the
  allowance; otherwise the earlier units are settled first and the allowance is cut exactly as serially;
- cache hits and writes, counters, fresh-seconds accounting, reasons, and which error ends the pass (the
  first failing unit in unit order; nothing of a later unit is kept).

The one thing that can differ is time: within the same deadline more units finish. Work started for units
after a failing one is discarded, which costs requests only on a pass that fails anyway.
"""

import contextvars
import hashlib
import os
import threading
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, wait
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from config.batch_conversation_speakers import batch_unit_scope, vendor_evidence_refused
from utils.batch_pipeline import voice_centroids
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.conversations import final_pass_batch as batch
from utils.conversations.batch_identity_evidence import BatchEvidence
from utils.conversations.speaker_resolution_inputs import batch_provider_keys
from utils.executors import storage_executor
from utils.observability.owner_recognition_diagnostics import batch_embedding
from utils.speaker_tag_prompts.clips import pcm_to_wav

UNITS_AT_ONCE_ENV = 'CONVERSATION_SPEAKER_EVIDENCE_UNITS_AT_ONCE'
DEFAULT_UNITS_AT_ONCE = 4
MAX_UNITS_AT_ONCE = 8
# A started request is bounded by its own timeout (10 s for a voice vector). Past the deadline plus this,
# work that has not come back is still queued behind other storage work and is treated as out of time.
STRAGGLER_SECONDS = 15.0


def units_at_once() -> int:
    """How many units' waits run side by side; also the most voice-vector requests in flight for one pass."""
    try:
        wanted = int(os.getenv(UNITS_AT_ONCE_ENV, str(DEFAULT_UNITS_AT_ONCE)))
    except ValueError:
        wanted = DEFAULT_UNITS_AT_ONCE
    return max(1, min(wanted, MAX_UNITS_AT_ONCE))


def _on_child_pool() -> bool:
    # A coordinator must not wait on the pool that runs its children (backend/AGENTS.md, executors).
    return threading.current_thread().name.startswith('storage')


def _outcome(call: Callable[[], Any]) -> tuple[Any, Exception | None]:
    try:
        return call(), None
    except Exception as error:
        return None, error


def _start(call: Callable[[], Any]) -> Future:
    """Run ``call`` on the storage pool with the caller's context; its future never holds an exception."""
    return storage_executor.submit(contextvars.copy_context().run, _outcome, call)


def _take(future: Future, deadline: float, late: Exception) -> tuple[Any, Exception | None]:
    """A started call's outcome; ``late`` when it has not come back by the deadline plus the straggler wait."""
    try:
        return future.result(timeout=max(0.0, deadline - time.monotonic()) + STRAGGLER_SECONDS)
    except TimeoutError:
        future.cancel()
        return None, late


def _in_order(calls, limit: int, deadline: float) -> list[tuple[Any, Exception | None]]:
    """Outcomes of ``calls`` in their own order, at most ``limit`` running at a time."""
    outcomes: list[tuple[Any, Exception | None]] = [(None, None)] * len(calls)
    running: dict[Future, int] = {}
    started = 0
    try:
        while started < len(calls) or running:
            while started < len(calls) and len(running) < limit:
                running[_start(calls[started])] = started
                started += 1
            done, _ = wait(
                running,
                timeout=max(0.0, deadline - time.monotonic()) + STRAGGLER_SECONDS,
                return_when=FIRST_COMPLETED,
            )
            if not done:
                raise ArtifactReadLimit('artifact read deadline')
            for future in done:
                outcomes[running.pop(future)] = future.result()
    finally:
        for future in running:
            future.cancel()
    return outcomes


@dataclass
class _OwnAllowance(ArtifactReadBudget):
    """One concurrent read's private allowance, never larger than what the shared one had left.

    It keeps the level each object and byte claim reached, so ``_charge`` can refuse on the shared
    allowance exactly where a serial read would have been refused.
    """

    claims: list = field(default_factory=list)

    def begin(self):
        self.claims.append(('objects', self.objects))
        super().begin()

    def reserve(self, size):
        self.claims.append(('bytes', self.downloaded_bytes + size))
        super().reserve(size)


def _own(shared: ArtifactReadBudget) -> _OwnAllowance:
    return _OwnAllowance(
        shared.deadline,
        max(0, shared.max_bytes - shared.downloaded_bytes),
        max(0, shared.max_objects - shared.objects),
    )


def _charge(shared: ArtifactReadBudget, own: _OwnAllowance) -> None:
    """Charge one read's spend to the shared allowance, on the caller's thread and in the serial order."""
    for kind, level in own.claims:
        if kind == 'objects' and shared.objects + level >= shared.max_objects:
            raise ArtifactReadLimit('artifact object limit')
        if kind == 'bytes' and shared.downloaded_bytes + level > shared.max_bytes:
            raise ArtifactReadLimit('artifact byte limit')
    shared.objects += own.objects
    shared.downloaded_bytes += own.downloaded_bytes
    shared.received_bytes += own.received_bytes


def _settled(shared: ArtifactReadBudget, own: _OwnAllowance, value, error):
    _charge(shared, own)
    if error is not None:
        raise error
    return value


def _references_at_once(store, uid, conversation, units, shared, limit, deadline):
    """``load_reference`` for ``read_unit_references``: every unit's read started ahead, answered in its order."""
    sources = batch.receipt_sources(conversation)
    allowances = [_own(shared) for _ in units]

    def read(unit, own):
        return lambda: batch.load_reference(store, uid, unit, conversation.id, read_budget=own, source_ids=sources)

    outcomes = dict(zip(units, zip(allowances, _in_order(list(map(read, units, allowances)), limit, deadline))))

    def load(_store, _uid, unit, _conversation_id, *, read_budget, source_ids=()):
        own, (value, error) = outcomes[unit]
        return _settled(read_budget, own, value, error)

    return load


class _ReadsAhead:
    """``artifacts`` for the decoder: a unit's result and audio are read up to ``ahead`` units before it asks."""

    def __init__(self, artifacts, references, shared, ahead, deadline):
        self.artifacts, self.references, self.shared, self.ahead, self.deadline = (
            artifacts,
            references,
            shared,
            ahead,
            deadline,
        )
        self.order = list(references)
        self.position = {unit: index for index, unit in enumerate(self.order)}
        self.started = 0
        self.reads: dict[str, Future] = {}
        self.taken: dict[str, dict] = {}

    def _read(self, unit, result_allowance):
        item, uri = self.references[unit][0], self.references[unit][1]

        def read():
            payload, failed = _outcome(lambda: self.artifacts.load_result(item, uri, read_budget=result_allowance))
            unit_reads: dict[str, Any] = {'result': (result_allowance, payload, failed)}
            if failed is None:
                # The decoder asks for the audio only after the result: a refused result reads no audio.
                audio_allowance = _own(result_allowance)
                unit_reads['audio'] = (
                    audio_allowance,
                    *_outcome(lambda: self.artifacts.fetch_audio(item, read_budget=audio_allowance)),
                )
            return unit_reads

        return read

    def _unit(self, unit):
        if unit not in self.taken:
            while self.started < min(len(self.order), self.position[unit] + self.ahead):
                ahead = self.order[self.started]
                self.reads[ahead] = _start(self._read(ahead, _own(self.shared)))
                self.started += 1
            reads, error = _take(self.reads.pop(unit), self.deadline, ArtifactReadLimit('artifact read deadline'))
            if error is not None:
                raise error
            self.taken[unit] = reads
        return self.taken[unit]

    def load_result(self, item, uri, *, read_budget):
        return _settled(read_budget, *self._unit(item.segment_id)['result'])

    def fetch_audio(self, item, *, read_budget):
        # The last read of a unit: its prefetched bytes are released here.
        return _settled(read_budget, *self.taken.pop(item.segment_id)['audio'])

    def close(self):
        for future in self.reads.values():
            future.cancel()


@dataclass
class _Voices:
    """What one unit's worker brings back: the first fence check, then the label vectors."""

    fence: Exception | None = None
    payload: dict | None = None
    error: Exception | None = None
    windows: dict = field(default_factory=dict)
    attempted: int = 0
    successful: int = 0


def _voices(validate, pcm, turns, capture_at, excluded, wanted, extract, deadline) -> _Voices:
    """One unit's waits, off the caller's thread: its fence check, then one clip and one request per label.

    It touches nothing shared: counts and windows travel back and are applied by the caller in unit order.
    """
    voices = _Voices()
    try:
        if not validate():
            raise PermissionError('batch evidence changed')
    except Exception as error:
        voices.fence = error
        return voices
    if not wanted:
        return voices

    def embed(clip):
        if time.monotonic() >= deadline:
            raise TimeoutError('batch identity embedding budget')
        voices.attempted += 1
        vector = extract(clip, 'batch_voice.wav', timeout=min(10, deadline - time.monotonic()), use_cache=False)
        voices.successful += 1
        return vector

    try:
        voices.payload = voice_centroids.extract(
            pcm_to_wav(pcm),
            turns,
            capture_at,
            embed,
            execution_deadline=deadline,
            exclude_labels=excluded,
            measured_windows=voices.windows,
        )
    except Exception as error:
        voices.error = error
    return voices


@dataclass
class _Unit:
    validate: Callable[[], bool]
    by_label: dict
    hits: dict
    cached: int
    asked: int
    refusals: list
    voices: Future


def load(uid, conversation, deadline, *, cache, clip_seconds, extract, max_attempts, reason):
    """``batch_identity_evidence.load`` with the waits side by side, or None (before any read) when this
    pass must stay serial: one unit at a time is configured, or the caller already runs on the child pool."""
    at_once = units_at_once()
    if at_once < 2 or _on_child_pool():
        return None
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
    budget = ArtifactReadBudget(deadline, 128 * 1024 * 1024, batch.MAX_UNITS * 2)
    store = batch.FirestoreStore(f'batch_pipeline_{batch.current_stage()}')
    artifacts = batch.artifacts_for(store)
    diagnostics = {}
    failure = batch.UnitFailureContext()
    references = batch.read_unit_references(
        store,
        uid,
        conversation,
        units,
        budget,
        diagnostics,
        failure,
        load=_references_at_once(store, uid, conversation, units, budget, at_once, deadline),
    )
    if any(not reference[2].private_cloud_sync_enabled for reference in references.values()):
        reason('private_cloud_disabled')
        raise PermissionError('source privacy forbids durable identity evidence')
    checks = []
    result = BatchEvidence({}, {}, lambda: None)
    active_cache_keys = set()
    original_turns = {}
    used_windows = []
    segments = {s.id: s for s in conversation.transcript_segments}
    reads = _ReadsAhead(artifacts, references, budget, at_once, deadline)
    waiting: deque[_Unit] = deque()

    def settle(unit: _Unit):
        """Everything the serial loop does for one unit after its waits, in unit order."""
        voices, lost = _take(unit.voices, deadline, TimeoutError('batch identity embedding budget'))
        if lost is not None:
            raise lost
        if voices.fence is not None:
            raise voices.fence
        checks.append(unit.validate)
        by_label, hits = unit.by_label, dict(unit.hits)
        for _ in range(unit.cached):
            result.cache_hits += 1
            batch_embedding('cached')
        active_cache_keys.update(key for _, key in by_label.values())
        for _ in range(voices.attempted):
            result.attempted += 1
            batch_embedding('attempted')
        for _ in range(voices.successful):
            result.successful += 1
            batch_embedding('successful')
        if voices.error is not None:
            raise voices.error
        for row in (voices.payload or {}).get('labels', ()):
            label = row['label']
            vector = np.asarray(row['vector'], dtype=np.float32)
            seconds = row['seconds']
            hits[label] = (vector, seconds)
            key = by_label[label][1]
            cache[key] = (seconds, vector)
            clip_seconds[key] = seconds
        for label, (vector, seconds) in hits.items():
            # Capture-clock union prevents live/WAL duplicates or
            # overlapping original units from multiplying the 5s floor.
            fresh_seconds = 0.0
            for low, high in voices.windows.get(label, []):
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
        for refusal in unit.refusals:
            reason(refusal)

    def prepare(item, pcm, words, validate) -> _Unit:
        """The serial loop's choices for one unit that need no wait, then its waits started ahead."""
        unit = item.segment_id
        reference = references[unit]
        # Includes pinned audio/result URIs, privacy generation, projection
        # binding and policy. A replaced result can never reuse an old vector.
        binding_key = hashlib.sha256(repr(reference).encode()).hexdigest()
        by_label = {}
        for word in words:
            sid = word['segment_id']
            segment = segments.get(sid)
            if (
                segment is None
                or sid not in keys
                or segment.speaker_match_source == 'batch_abstention'
                or vendor_evidence_refused(segment)
                or segment.end <= segment.start
            ):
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
            # A cache key names one unit's reference, label and words: no other unit of this pass writes it,
            # so reading it before earlier units settle sees what the serial loop would.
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
            by_label[label] = (local, key)
        all_turns, excluded, asked = [], set(), 0
        if by_label:
            # Include all labels when subtracting overlap, even cached labels.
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
            missing = [label for label in by_label if label not in hits]
            # Serially the allowance left for this unit is max_attempts minus the requests earlier units
            # made. Units still waiting can make at most ``asked`` each: while even that leaves room for
            # every missing label, the serial cut is "all of them". Otherwise settle the earlier units
            # first and cut on the exact count, as the serial loop does.
            if max_attempts - result.attempted - sum(earlier.asked for earlier in waiting) < len(missing):
                while waiting:
                    settle(waiting.popleft())
            allowed = set(missing[: max(0, max_attempts - result.attempted)])
            asked = len(allowed)
            excluded = {turn['speaker'] for turn in all_turns} - allowed
        refusals = list(set(diagnostics.values()))
        capture_at, wanted = item.capture_at, bool(by_label)
        voices = _start(lambda: _voices(validate, pcm, all_turns, capture_at, excluded, wanted, extract, deadline))
        return _Unit(validate, by_label, hits, len(hits), asked, refusals, voices)

    stream = batch.decode_unit_evidence(
        uid,
        conversation,
        references,
        store,
        reads,
        budget,
        deadline,
        diagnostics,
        failure,
        identity_turns=original_turns,
    )
    try:
        try:
            ended = None
            while ended is None:
                try:
                    item, pcm, words, validate = next(stream)
                except StopIteration:
                    break
                except Exception as error:
                    # The decoder failed on a later unit than the ones still waiting: they settle first,
                    # and an error of theirs is the one the serial loop would have met.
                    ended = error
                    break
                waiting.append(prepare(item, pcm, words, validate))
                del pcm, words
                while len(waiting) >= at_once:
                    settle(waiting.popleft())
            while waiting:
                settle(waiting.popleft())
            if ended is not None:
                raise ended
        except (ArtifactReadLimit, TimeoutError):
            # A bounded partial result can still qualify earlier proven units.
            # No retry or playback extraction is added within this invocation.
            reason('read_budget')
    finally:
        stream.close()
        reads.close()
        for unit in waiting:
            unit.voices.cancel()

    def revalidate():
        outcomes = _in_order(checks, at_once, deadline)
        for unchanged, error in outcomes:
            if error is not None:
                raise error
            if not unchanged:
                raise PermissionError('batch evidence changed')

    revalidate()
    for key in list(cache):
        if key not in active_cache_keys:
            cache.pop(key)
    result.validate = revalidate
    return result
