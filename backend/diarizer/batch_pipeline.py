"""Conversation-sized, synchronous GPU chain. Invoke only on the GPU worker lane.

Storage, lineage and model adapters are injected; importing this module does no
IO and loads no models. One instance owns one GPU, with a lock across the entire
chain. Missing results denote retryable failures per the scheduler contract.
"""

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait as wait_futures
from dataclasses import dataclass
import math
import logging
import threading
import time
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from config.batch_pipeline_gpu_skip import diarize_speech_only_enabled
from config.prerecorded_language import language_class
from config.stt_cap_dispatch import offline_admission_enabled as cap_dispatch_enabled
from utils.batch_pipeline.worker_silence import inspect_worker_silence, inspect_worker_vad
from utils.batch_pipeline.recovery_disposition import silence_payload
from diarizer.batch_pipeline_context import (
    LeftContextIndex,
    capture_stream,
    custody_identity,
    empty_retry_audio,
    starts_in_speech,
)
from config.batch_pipeline_empty_asr import safety_net_enabled
from config.batch_pipeline import (
    LONG_SPEECH_HANDOFF_SECONDS,
    dispatch_overlap_enabled,
    long_speech_handoff_enabled,
    empty_asr_recovery_enabled,
    empty_asr_disposition_enabled,
    strict_vad_shadow_sampled,
    worker_io_concurrency,
    worker_silence_disposition_enabled,
    worker_validation_disposition_enabled,
)
from utils.observability.stt_cap_dispatch import record_audio
from config.batch_pipeline_providers import ProviderConfig
from config.stt_provider_policy import PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL
from config.sync_live_dedupe import sync_live_dedupe_active_for
from utils.batch_pipeline.correctness_metrics import record as record_correctness
from utils.batch_pipeline import leaf_timings
from diarizer.batch_dispatch_vad import MAX_LOOKAHEAD_AUDIO_SECONDS, DispatchVad
from diarizer import asr_spend
from utils.batch_pipeline.capacity import within_unit_ceiling
from utils.batch_pipeline.contracts import (
    WorkItem,
    WorkResult,
    HeldWork,
    FailedWork,
    RecoveryWork,
    ValidationFailureWork,
    vad_receipt,
)
from utils.batch_pipeline.diarization_gate import (
    compact as compact_speech,
    map_back,
    plan_compaction,
    speech_regions,
    unassigned_word_count,
)
from utils.batch_pipeline.gpu_skip_metrics import record_compacted_unassigned, record_decision, record_unit_diarization
from utils.batch_pipeline.errors import FatalGpuError
from utils.batch_pipeline.dispatch_receipts import (
    LEASES_PER_CALL as RECEIPT_LEASES_PER_CALL,
    ReceiptRefused,
)
from utils.batch_pipeline.source_audio import fetch_decode_failure_reason
from utils.batch_pipeline.word_validation import BatchValidationError, ValidationReason, validate_words
from utils.batch_pipeline.language_metrics import record_route
from utils.batch_pipeline.stage_timings import StageTimings
from utils.batch_pipeline.worker_io import DecodeBudget, FirstDecode, PendingResults, PreparedFlight
from utils.batch_pipeline import worker_metrics
from utils.observability.fallback import record_fallback
from utils.observability.reasons import FetchDecodeFailureReason, WorkerValidationStage

SAMPLE_RATE = 16000
_GPU_CHAIN_LOCK = threading.Lock()
# Audio admitted to fetch/decode ahead of the item currently on the GPU. The
# next item is always admitted; further items only while their summed duration
# stays within this budget (~58 MB PCM16 + ~115 MB float32 in transit).
PREFETCH_AHEAD_SECONDS = 1800
logger = logging.getLogger(__name__)


def is_fatal_cuda_error(exc):
    # Same fatal states as parakeet.gpu_worker.classify_fatal_cuda_error; keep
    # the model-free chain independent of that service's torch/NeMo imports.
    markers = (
        'worker cuda graph policy violated',
        'cuda out of memory',
        'cuda error: out of memory',
        'cudaerrormemoryallocation',
        'cublas_status_alloc_failed',
        'cublas alloc failed',
        'device-side assert',
        'cudaerrorassert',
        'illegal memory access',
        'cudaerrorillegaladdress',
        'unspecified launch failure',
        'cudaerrorlaunchfailure',
        'capture must end on the same stream it began on',
        'operation not permitted when stream is capturing',
        'cudaerrorstreamcaptureunsupported',
    )
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if (
            any(marker in str(exc).lower() for marker in markers)
            or type(exc).__name__ in {'AcceleratorError', 'OutOfMemoryError'}
            or isinstance(exc, FatalGpuError)
        ):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


@dataclass(frozen=True)
class Window:
    segment_id: str
    samples: Any
    start: float
    core_start: float
    core_end: float
    # SCA-5987 PR B: custody identity of a left-context prefix's predecessor; None without one.
    context_identity: Any = None
    has_context: bool = False

    @property
    def duration(self):
        return len(self.samples) / SAMPLE_RATE


@dataclass(frozen=True)
class LiveWords:
    """Resolver attestation, bound to this immutable audio reference and full span.

    Source overlap alone is insufficient. The resolver must independently verify
    lineage coverage and record quality; current lexical post-STT dedupe cannot
    produce this receipt. No resolver means no pre-STT reuse.
    """

    audio_uri: str
    duration_seconds: float
    words: Sequence[dict]
    full_source_coverage: bool
    record_quality: bool


def bounded_window_words(words, duration):
    """Own words by midpoint and intersect edge-straddling clocks with capture.

    Model frames may extend past either edge. Invalid or wholly outside clocks
    still fail; clamping must never turn them into plausible captured speech.
    """
    result = []
    previous = -math.inf
    for word in words:
        try:
            start, end = map(float, word['timestamp'])
        except ValueError:
            raise BatchValidationError(ValidationReason.WORD_SHAPE) from None
        if (
            not all(math.isfinite(v) for v in (start, end))
            or start > end
            or end < 0
            or (end == 0 and start < 0)
            or start >= duration
        ):
            raise BatchValidationError(ValidationReason.WORD_CLOCK)
        if start < previous or not isinstance(word['word'], str) or not word['word'].strip():
            raise BatchValidationError(ValidationReason.WORD_SEQUENCE)
        previous = start
        if 0 <= (start + end) / 2 < duration:
            result.append({**word, 'timestamp': [max(0, start), min(duration, end)]})
    return validate_words(result, duration)


def padded_retry_seconds(samples) -> float:
    left = 2 * SAMPLE_RATE
    right = max(2 * SAMPLE_RATE, 8 * SAMPLE_RATE - len(samples) - left)
    return (len(samples) + left + right) / SAMPLE_RATE


def near_empty_words(words: Sequence[dict[str, Any]], speech_seconds: float) -> bool:
    return speech_seconds >= 1 and sum(char.isalnum() for word in words for char in word['word']) < 2


def padded_retry_fits(samples, max_padded_seconds: float) -> bool:
    return padded_retry_seconds(samples) <= min(120, max_padded_seconds)


def crop_model_vad_spans(spans, duration):
    """Intersect frame-centered model intervals with the real captured buffer.

    Pyannote's loose frame crop may leave the final frame center past EOF.
    Only the end is cropped; malformed or wholly out-of-buffer spans still fail.
    """
    result = []
    for start, end in spans:
        if not all(math.isfinite(v) for v in (start, end)):
            raise BatchValidationError(ValidationReason.VAD_NONFINITE)
        if not 0 <= start < end:
            raise BatchValidationError(ValidationReason.VAD_ORDER)
        if start >= duration:
            raise BatchValidationError(ValidationReason.VAD_BOUNDS)
        result.append((start, min(end, duration)))
    return result


def vad_speech_spans(spans, total_samples):
    """Original capture-relative, sample-rounded VAD union without ASR padding."""
    merged = []
    for start, end in sorted(spans):
        left = max(0, min(total_samples, round(start * SAMPLE_RATE)))
        right = max(left, min(total_samples, round(end * SAMPLE_RATE)))
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
        elif right > left:
            merged.append((left, right))
    return [{'start': left / SAMPLE_RATE, 'end': right / SAMPLE_RATE} for left, right in merged]


def speech_windows(item, samples, spans, config):
    """Pad VAD edges and keep context across forced cuts; emit each midpoint once."""
    duration = len(samples) / SAMPLE_RATE
    merged = []
    for start, end in sorted(spans):
        if not all(math.isfinite(v) for v in (start, end)):
            raise BatchValidationError(ValidationReason.VAD_NONFINITE)
        if not 0 <= start < end:
            raise BatchValidationError(ValidationReason.VAD_ORDER)
        if end > duration + 0.01:
            raise BatchValidationError(ValidationReason.VAD_BOUNDS)
        start, end = max(0, start - config.context_seconds), min(duration, end + config.context_seconds)
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    for start, end in merged:
        core = start
        while core < end:
            stop = min(end, core + config.window_seconds)
            left = max(0, core - config.context_seconds)
            right = min(duration, stop + config.context_seconds)
            left_sample, right_sample = int(left * SAMPLE_RATE), int(right * SAMPLE_RATE)
            yield Window(
                item.segment_id,
                samples[left_sample:right_sample],
                left_sample / SAMPLE_RATE,
                core,
                stop,
            )
            core = stop


class _DecodePrefetch:
    """Fetch/decode admitted items ahead of the GPU, preserving order within each owner.

    At most ``limit`` items are submitted but not yet consumed, and beyond the
    first such item their summed audio stays within ``ahead_seconds``. Callers
    process one bounded group at a time, so prefetch never crosses into the
    next decoded group. The caller resolves each future against its own item.
    """

    def __init__(self, executor, decode, items, limit, ahead_seconds, prepared=None):
        self._executor, self._decode, self._items = executor, decode, list(items)
        self._limit, self._ahead_seconds = limit, ahead_seconds
        self._futures: dict[int, Future] = {}
        self._submitted = 0
        if prepared is not None:
            # Leading decodes prepared outside the GPU section, matched by
            # position and object identity only.
            for index, (item, future) in enumerate(prepared.decodes()):
                if index >= len(self._items) or self._items[index] is not item:
                    break
                self._futures[index] = future
                self._submitted = index + 1

    def _fill(self):
        while self._submitted < len(self._items):
            if len(self._futures) >= self._limit:
                return
            ahead = sum(self._items[i].duration_seconds for i in self._futures)
            if self._futures and ahead + self._items[self._submitted].duration_seconds > self._ahead_seconds:
                return
            self._futures[self._submitted] = self._executor.submit(self._decode, self._items[self._submitted])
            self._submitted += 1

    def _next_index(self):
        # Only the first outstanding decode per owner can advance. Dict
        # insertion order breaks ties in favor of the original flight order.
        heads = {}
        for index in self._futures:
            heads.setdefault(self._items[index].owner_id, index)
        if len(heads) == 1:
            return next(iter(heads.values()))
        ready, _ = wait_futures([self._futures[i] for i in heads.values()], return_when=FIRST_COMPLETED)
        return next(i for i in heads.values() if self._futures[i] in ready)

    def take(self, *, ordered):
        self._fill()
        index = next(iter(self._futures)) if ordered else self._next_index()
        future = self._futures.pop(index)
        self._fill()  # Overlap the next fetch with this item's VAD.
        return self._items[index], future

    def close(self):
        """Never leave fetches running after the flight; discard their outcomes."""
        pending = list(self._futures.values())
        self._futures.clear()
        wait_futures([future for future in pending if not future.cancel()])


def pack_windows(windows, config):
    """Length buckets across owners, bounded by padded (not summed) audio cost."""
    batch = []
    longest = 0
    for window in sorted(windows, key=lambda w: (w.duration, w.segment_id, w.start)):
        if window.duration > config.max_padded_seconds:
            raise ValueError('window exceeds padded budget')
        if batch and (
            len(batch) >= config.batch_size
            or max(longest, window.duration) * (len(batch) + 1) > config.max_padded_seconds
        ):
            yield batch
            batch, longest = [], 0
        batch.append(window)
        longest = max(longest, window.duration)
    if batch:
        yield batch


PARAKEET_LANGUAGES = PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL['nvidia/parakeet-tdt-0.6b-v3'] - {'multi'}


def long_speech_handoff(state: dict, reason: str) -> bool:
    """Skip the padded Parakeet retry: it cannot recover speech in a language Parakeet lacks.

    Only a zero-word first pass whose intake recorded an STT language that is
    unknown (''), ``multi`` or outside Parakeet's set, with at least
    LONG_SPEECH_HANDOFF_SECONDS of worker VAD speech, and only while the
    quarantine-recovery handoff exists. Units without a recorded intake language
    (older staged audio, record lane) keep the retry.
    """
    language = state.get('stt_language')
    return (
        reason == 'empty_asr'
        and isinstance(language, str)
        and language not in PARAKEET_LANGUAGES
        and state.get('speech_seconds', 0.0) >= LONG_SPEECH_HANDOFF_SECONDS
        and (empty_asr_recovery_enabled() or empty_asr_disposition_enabled())
        and long_speech_handoff_enabled()
    )


class _DownstreamHeld(Exception):
    """A carried grant's downstream model call was refused by its fence (SCA-5987 PR C)."""


class PipelineWorker:
    def __init__(
        self,
        *,
        decode: Callable,
        vad: Callable,
        words_providers: Mapping[str, Any],
        diarizers: Mapping[str, Callable],
        persist: Callable,
        config: ProviderConfig | None = None,
        live_words: Callable | None = None,
        single_speaker: Callable | None = None,
        on_failure: Callable | None = None,
        recover_words: Callable | None = None,
        gpu_lock=None,
        io_concurrency: int | None = None,
        flight_models=None,
        stream_of: Callable | None = None,
        language_of: Callable | None = None,
        timings: StageTimings | None = None,
    ):
        self.worker_image_digest: str | None = None
        self.config = config or ProviderConfig()
        # Reject unavailable candidates, never silently select another provider.
        self.words = words_providers[self.config.words]
        self.diarize = diarizers[self.config.diarizer]
        self.decode, self.vad, self.persist = decode, vad, persist
        self.live_words, self.single_speaker = live_words, single_speaker
        self.on_failure = on_failure
        self.recover_words = recover_words
        # Optional packed pyannote stages (diarizer.batch_pipeline_flight).
        # Absent or failed, every item takes the serial vad/diarize calls.
        self.flight: Any = flight_models if self.config.diarizer == 'pyannote' else None
        self._lock = gpu_lock if gpu_lock is not None else _GPU_CHAIN_LOCK
        self._unavailable = False
        self.timings = timings or StageTimings()
        self.counts = {'items': 0, 'reused_live': 0, 'silence': 0, 'failed': 0, 'left_context': 0}
        # Same-owner predecessor tails for units whose speech starts at sample 0.
        # Capture stream of a decoded unit (see batch_pipeline_context.capture_stream).
        # Without it only conversation units have a stream.
        self.stream_of = stream_of or capture_stream
        # Intake's resolved STT language of a decoded unit; None when unrecorded.
        self.language_of = language_of or (lambda item: None)
        self.left_context = LeftContextIndex(
            max_seconds=max(self.config.asr_left_context_seconds, 8 if safety_net_enabled() else 0),
            max_units=self.config.asr_left_context_units,
        )
        # Artifact IO only (fetch/decrypt/decode, encrypt/upload). Model calls,
        # CUDA work and the chain lock stay on the calling thread.
        self.io_concurrency = io_concurrency if io_concurrency is not None else worker_io_concurrency()
        if not 1 <= self.io_concurrency <= 32:
            raise ValueError('worker IO concurrency must be in [1, 32]')
        self._io = (
            ThreadPoolExecutor(max_workers=self.io_concurrency, thread_name_prefix='batch-worker-io')
            if self.io_concurrency > 1
            else None
        )
        self._decode_budget = DecodeBudget(PREFETCH_AHEAD_SECONDS)
        # A packed segmentation must retain its original model batching.
        self._lookahead = DispatchVad() if dispatch_overlap_enabled() and self.flight is None else None

    def _decode_context(self, item):
        try:
            samples = self.timings.call('fetch_decode', self.decode, item)
        except BaseException:
            # Even a failed decode may have extracted authenticated context.
            self._discard_context(item)
            raise
        try:
            language = self.language_of(item)
        except Exception:
            language = None
        try:
            stream = self.stream_of(item)
        except Exception:
            stream = None
        strict_silent = None
        if not item.shadow and strict_vad_shadow_sampled(item.segment_id):
            try:
                started = time.thread_time()
            except Exception:
                started = None
            try:
                # Existing strict inspector is local ONNX CPU only; this
                # evidence is never used to change the worker's outcome.
                with self.timings.measure('strict_vad_shadow'):
                    _, spans = inspect_worker_vad(item, samples)
                strict_silent = not spans
            except Exception:
                pass
            finally:
                try:
                    if started is not None:
                        worker_metrics.STRICT_CPU.observe(max(0, time.thread_time() - started))
                except Exception:
                    pass
        return samples, language, stream, strict_silent

    def _discard_context(self, item):
        for read in (self.language_of, self.stream_of):
            try:
                read(item)
            except Exception:
                pass

    def prepare_first(self, items):
        # IO=1 is the existing serial rollback. No models or privacy shortcuts.
        # Prepares the longest admitted prefix that fits the shared decode
        # budget, so the GPU section does not wait on artifact fetches; the
        # kill switch restores first-item-only preparation.
        if self._io is None or not items:
            return None
        handles = []
        try:
            for item in items if self.config.prepare_flight else items[:1]:
                future = self._decode_budget.submit(self._io, self._decode_context, item)
                if future is None:
                    break
                handles.append(FirstDecode(self._decode_budget, item, future))
        except BaseException:
            for handle in handles:
                handle.cancel()
                handle.close()
            raise
        return PreparedFlight(handles) if handles else None

    def offer_vad(self, prepared, valid):
        if self._lookahead:
            self._lookahead.offer(prepared, valid)

    def dispatch_vad_candidate(self):
        return self._lookahead.candidate() if self._lookahead else None

    def run_prepared_vad(self, candidate, pending, synchronize):
        """Advance one queued lane at the existing exclusive GPU owner."""
        lookahead = self._lookahead
        if lookahead is None:
            return None
        handle = candidate.handles[0]
        with handle.pin_ready() as decoded:
            if decoded is None or pending.done() or lookahead.candidate() is not candidate:
                return None
            samples = decoded[0]
            actual = len(samples) / SAMPLE_RATE
            if not 0 < actual <= min(self.config.max_unit_seconds, MAX_LOOKAHEAD_AUDIO_SECONDS):
                return None
            if abs(actual - handle.item.duration_seconds) > 0.1:
                return None
            spans = None
            try:
                spans = list(self.timings.call('dispatch_vad', self.vad, samples))
            except Exception as exc:
                if is_fatal_cuda_error(exc):
                    self._fatal(exc)
                # The owning flight classifies an ordinary VAD failure on its
                # normal attempt. No synthetic silence or failure is cached.
            finally:
                try:
                    synchronize()
                except Exception as exc:
                    self._fatal(exc)
            ready_at = time.monotonic()
            if spans is not None:
                lookahead.save(candidate, spans)
            return ready_at

    def _fatal(self, exc):
        self._unavailable = True
        raise FatalGpuError('fatal CUDA error; restart GPU chain') from exc

    def _flight_segment(self, decoded):
        if self.flight is None or not decoded:
            return [None] * len(decoded)
        try:
            features = list(
                self.timings.call('flight_segment', self.flight.segment, [samples for _, samples in decoded])
            )
            if len(features) != len(decoded):
                raise ValueError('flight segmentation cardinality mismatch')
            return features
        except Exception as exc:
            if is_fatal_cuda_error(exc):
                self._fatal(exc)
            logger.warning('event=batch_flight_fallback stage=segmentation exception_type=%s', type(exc).__name__)
            return [None] * len(decoded)

    def _flight_diarize(self, pending):
        # Packed embeddings describe the full unit; speech-only diarization
        # clusters a compacted waveform, so it keeps its own serial call.
        if self.flight is None or not pending or diarize_speech_only_enabled():
            return {}
        try:
            outcomes = list(
                self.timings.call(
                    'flight_diarize',
                    self.flight.diarize_many,
                    [(s['samples'], s.get('flight_features')) for s in pending],
                )
            )
            if len(outcomes) != len(pending):
                raise ValueError('flight diarization cardinality mismatch')
            return {s['item'].segment_id: outcome for s, outcome in zip(pending, outcomes)}
        except Exception as exc:
            if is_fatal_cuda_error(exc):
                self._fatal(exc)
            logger.warning('event=batch_flight_fallback stage=diarization exception_type=%s', type(exc).__name__)
            return {}

    def _diarize_unit(self, samples, evidence, words, diarize=None):
        """Diarize retained speech only; any doubt diarizes the full unit.

        ``evidence`` is unpadded VAD speech plus every word clock, so no audio
        VAD or ASR marked as speech is ever withheld from the diarizer.
        """
        diarize = diarize or self.diarize  # SCA-5987 PR C: the worker may fence each model call
        seconds = len(samples) / SAMPLE_RATE
        if not diarize_speech_only_enabled():
            record_decision('full_flag_off', unit_seconds=seconds, diarized_seconds=seconds)
            return diarize(samples)
        if not evidence:
            record_decision('full_no_evidence', unit_seconds=seconds, diarized_seconds=seconds)
            return diarize(samples)
        compacted = None
        try:
            plan = plan_compaction(evidence, len(samples))
            compacted = (
                compact_speech(
                    samples, plan, concatenate=np.concatenate, zeros=lambda n: np.zeros(n, dtype=samples.dtype)
                )
                if plan is not None
                else None
            )
        except Exception:
            return self._diarize_full(samples, 'full_compaction_error', diarize)
        if plan is None or compacted is None:
            # Dense unit: compaction would remove too little audio to matter.
            return self._diarize_full(samples, 'full_kept_over_80pct', diarize)
        output = diarize(compacted)
        try:
            turns = map_back(output['turns'], plan)
            mapped = {**output, 'turns': turns}
            if 'overlaps' in output:
                mapped['overlaps'] = map_back(output['overlaps'], plan)
        except (KeyError, TypeError, ValueError):
            return self._diarize_full(samples, 'full_compaction_error', diarize)
        if words and not turns:
            # Never let compaction alone remove all speaker evidence for words.
            return self._diarize_full(samples, 'full_compacted_empty', diarize)
        diarized = plan.compact_samples / SAMPLE_RATE
        record_decision('compacted', unit_seconds=seconds, diarized_seconds=diarized)
        try:
            record_compacted_unassigned(unassigned_word_count(words, turns))
        except Exception:
            pass  # Observability cannot change the diarization result.
        mapped['speech_compaction'] = {'diarized_seconds': diarized, 'audio_seconds': seconds}
        return mapped

    def _diarize_full(self, samples, decision, diarize=None):
        seconds = len(samples) / SAMPLE_RATE
        record_decision(decision, unit_seconds=seconds, diarized_seconds=seconds)
        try:
            dense = decision == 'full_kept_over_80pct'
            record_fallback(
                component='vad',
                from_mode='batch_speech_only_diarization',
                to_mode='full_unit_diarization',
                reason='kept_over_80pct' if dense else 'other',
                outcome='recovered' if dense else 'degraded',
            )
        except Exception:
            pass  # Observability cannot change the diarization result.
        return (diarize or self.diarize)(samples)

    def _with_left_context(self, state, clips):
        """Prefix the first window with the predecessor's speech-run audio.

        Only a unit whose VAD speech starts at sample 0 qualifies. Window core
        ownership still starts at 0, so prefix words are never emitted.
        """
        item, samples = state['item'], state['samples']
        first = clips[0]
        if (
            self.config.asr_left_context_seconds <= 0
            or first.start != 0
            or not isinstance(samples, np.ndarray)
            or not starts_in_speech(state.get('vad_raw') or [])
        ):
            return clips
        context, identity = self.left_context.lookup_with_identity(
            item, len(samples) / SAMPLE_RATE, state.get('stream')
        )
        if context is None:
            return clips
        room = int((self.config.max_padded_seconds - first.duration) * SAMPLE_RATE)
        if room <= 0:
            return clips
        context = context[-room:]
        self.counts['left_context'] += 1
        prefixed = Window(
            first.segment_id,
            np.concatenate([context.astype(samples.dtype, copy=False), first.samples]),
            -len(context) / SAMPLE_RATE,
            first.core_start,
            first.core_end,
            identity,
            True,
        )
        return [prefixed, *clips[1:]]

    def process_batch(
        self, items: Sequence[WorkItem], *, authorize_dispatch=None, dispatch_receipts=None
    ) -> Sequence[WorkResult | HeldWork | FailedWork | RecoveryWork | ValidationFailureWork]:
        return self.process_batch_deferred(
            items, authorize_dispatch=authorize_dispatch, dispatch_receipts=dispatch_receipts
        ).settle()

    def process_batch_deferred(
        self, items, *, authorize_dispatch=None, prepared=None, dispatch_receipts=None
    ) -> PendingResults:
        if len(items) > 32 or len({i.segment_id for i in items}) != len(items):
            raise ValueError('pull must contain at most 32 distinct conversations')
        if not all(within_unit_ceiling(item.duration_seconds, self.config.max_unit_seconds) for item in items):
            raise ValueError('conversation requires a dedicated batch GPU or a smaller admitted unit')
        with self._lock, leaf_timings.active(self.timings):
            prepared_vad = self._lookahead.consume(prepared) if self._lookahead else None
            if self._unavailable:
                raise FatalGpuError('GPU chain unavailable; restart required')
            pending, group, seconds = [], [], 0
            handle = prepared
            # Bound decoded host memory to two audio-hours (~460 MB float32).
            try:
                for item in items:
                    if group and seconds + item.duration_seconds > 7200:
                        pending.append(
                            self._process(
                                group,
                                authorize_dispatch=authorize_dispatch,
                                prepared=prepared,
                                prepared_vad=prepared_vad,
                                dispatch_receipts=dispatch_receipts,
                            )
                        )
                        prepared = prepared_vad = None
                        group, seconds = [], 0
                    group.append(item)
                    seconds += item.duration_seconds
                pending.append(
                    self._process(
                        group,
                        authorize_dispatch=authorize_dispatch,
                        prepared=prepared,
                        prepared_vad=prepared_vad,
                        dispatch_receipts=dispatch_receipts,
                    )
                )
            except BaseException:
                # A later group's fatal failure must drain earlier writes too.
                for receipt in pending:
                    receipt.close()
                raise
            release = getattr(handle, 'release_settled', None)
            if release is not None:
                # Every group has dropped its waveforms: return the prepared
                # reservations now so the waiting lane can prepare its whole
                # flight. The owner's final close still drains the rest.
                release()
            return PendingResults(
                lambda: [result for receipt in pending for result in receipt.settle()],
                [future for receipt in pending for future in receipt.futures],
            )

    def _process(
        self, items, *, authorize_dispatch=None, prepared=None, prepared_vad=None, dispatch_receipts=None
    ) -> PendingResults:
        states: dict[str, dict[str, Any]] = {}
        windows, failed, results = [], set(), []
        failure_records = []
        held = set()
        held_reasons = {}
        recovery_records = []
        silence_records = []
        strict_measurements = {}
        primary_spend: dict[str, list[tuple[list[str], int]]] = {}
        shapes = {item.segment_id: {'samples': -1, 'vad_spans': -1, 'windows': -1, 'asr_words': 0} for item in items}

        def spend_cohort(segment_id):
            state = states[segment_id]
            return asr_spend.audio_cohort(state.get('speech_seconds'), shadow=state['item'].shadow)

        def inspect_silence(item, samples):
            if not safety_net_enabled():
                return inspect_worker_silence(item, samples)
            duration, spans = inspect_worker_vad(item, samples)
            strict_measurements[item.segment_id] = sum(span['end'] - span['start'] for span in spans)
            return None if spans else silence_payload(duration)

        def admission(required):
            # Bounded hold reason per requested segment: None is an allow, ''
            # is an unevaluated hold. Missing policy authority is a hold,
            # never provider permission.
            if authorize_dispatch is None:
                return {segment_id: '' for segment_id in required}
            try:
                decisions = authorize_dispatch(required) or {}
                return {segment_id: decisions.get(segment_id, '') for segment_id in required}
            except FatalGpuError:
                raise
            except Exception:
                return {segment_id: '' for segment_id in required}

        receipts = dispatch_receipts
        receipt_prefetch: list[str] = []

        def receipt_rows(batch, required):
            """SCA-5987 PR B: split required segments into receipt-backed rows and synchronous ones.

            Each segment-check counts once. After a refusal or an unacknowledged route the
            flight is synchronous: an unused receipt or a missing one counts as ``fallback``.
            """
            if receipts is None:
                return set(required), {}
            if receipts.enabled:
                receipts.wait(required, receipts.use_age)
            sync, backed = set(), {}
            for segment_id in sorted(required):
                outcome, sent_at = receipts.answer(segment_id)
                if not receipts.enabled and outcome in {'allowed', 'missing'}:
                    outcome = 'fallback'
                elif outcome == 'allowed':
                    identity = custody_identity(states[segment_id]['item'])
                    age = None if sent_at is None else receipts.age(sent_at)
                    if any(
                        w.segment_id == segment_id and w.has_context and w.context_identity != identity for w in batch
                    ):
                        # A prefix whose provenance differs or is unknown is never receipt-covered.
                        outcome = 'left_context_sync'
                    elif age is not None and 0 <= age <= receipts.use_age:
                        backed[segment_id] = sent_at
                        receipts.assembly('used', age)
                        continue
                    elif age is None or not 0 <= age <= receipts.max_age:
                        outcome = 'expired'  # already past the hard bound when assembled
                    else:
                        outcome = 'stale'  # within the bound, but too old to offer the gate
                    if age is not None:
                        receipts.assembly(outcome, age)
                receipts.count(outcome)
                sync.add(segment_id)
            return sync, backed

        def hold(decisions):
            for segment_id, reason in decisions.items():
                if reason is None:
                    continue
                held.add(segment_id)
                held_reasons[segment_id] = reason

        def accepted(segment_id, seconds):
            record_audio('sync', 'accepted', self.config.words, seconds)
            state = states[segment_id]
            state['cap_provider_audio_seconds'] = state.get('cap_provider_audio_seconds', 0) + seconds

        def fail(item, exc, stage):
            # Quarantine poisoned CUDA state without importing a second GPU owner.
            if is_fatal_cuda_error(exc):
                self._unavailable = True
                raise FatalGpuError('fatal CUDA error; restart GPU chain') from exc
            if item.segment_id not in failed:
                failed.add(item.segment_id)
                self.counts['failed'] += 1
                if isinstance(exc, BatchValidationError):
                    reason = exc.reason
                    staged_audio_invalid = False
                elif stage == WorkerValidationStage.FETCH_DECODE.value:
                    reason = fetch_decode_failure_reason(exc)
                    staged_audio_invalid = reason == FetchDecodeFailureReason.STAGED_AUDIO_INVALID.value
                else:
                    reason = 'unclassified'
                    staged_audio_invalid = False
                state = states.get(item.segment_id, {})
                measured_vad = state.get('speech_seconds', strict_measurements.get(item.segment_id))
                receipt = (
                    vad_receipt(item.audio_uri, shapes[item.segment_id]['samples'], measured_vad)
                    if measured_vad is not None
                    else None
                )
                if reason == 'empty_asr' and not item.shadow:
                    record_correctness('empty_asr_attempt', source='gpu_worker', seconds=item.duration_seconds)
                if (
                    (
                        reason == 'empty_asr'
                        and (empty_asr_recovery_enabled() or safety_net_enabled())
                        or reason in {'empty_asr', 'no_owned_words'}
                        and (empty_asr_disposition_enabled() or safety_net_enabled())
                    )
                    and stage == 'assemble_words'
                    and self.recover_words is not None
                ):
                    state = states.get(item.segment_id, {})
                    results.append(
                        RecoveryWork(
                            item.segment_id,
                            padded_retry_empty=bool(state.get('padded_retry_empty')),
                            padded_retry=state.get('padded_retry'),
                            reason=reason,
                            measured_held_vad_speech_seconds=measured_vad,
                            worker_vad_receipt=receipt,
                        )
                    )
                elif staged_audio_invalid or (
                    isinstance(exc, BatchValidationError)
                    and (reason == 'unsupported_language' or worker_validation_disposition_enabled())
                ):
                    # Repeating terminal validation cannot repair staged bytes
                    # or establish silence. End this chain now and retain
                    # custody for the independent privacy-fenced recovery path.
                    results.append(ValidationFailureWork(item.segment_id, stage, reason, measured_vad, receipt))
                elif safety_net_enabled():
                    results.append(FailedWork(item.segment_id, measured_vad, receipt))
                owned = len(states.get(item.segment_id, {}).get('words', []))
                shape = shapes[item.segment_id]
                failure_records.append(
                    (
                        type(exc).__name__,
                        stage,
                        item.segment_id,
                        reason,
                        shape['samples'],
                        shape['vad_spans'],
                        shape['windows'],
                        shape['asr_words'],
                        owned,
                    )
                )
                if self.on_failure:
                    try:
                        self.on_failure(item, type(exc).__name__)
                    except Exception as callback_error:
                        logger.warning('batch_failure_callback_failed exception_type=%s', type(callback_error).__name__)

        prefetch = (
            _DecodePrefetch(
                self._io,
                self._decode_context,
                items,
                self.io_concurrency,
                PREFETCH_AHEAD_SECONDS,
                prepared=prepared,
            )
            if self._io is not None
            else None
        )
        pending_persist = []
        handed_off = False

        def settle_persist(entry):
            slot, item, future, silent, has_silence, language_receipt = entry
            try:
                uri = future.result()
            except Exception as exc:
                fail(item, exc, 'persist')
                return
            results[slot] = WorkResult(
                item.segment_id,
                uri,
                'silence' if silent else 'success',
                language_receipt=language_receipt,
                worker_image_digest=self.worker_image_digest,
            )
            if has_silence:
                silence_records.append(item.segment_id)

        phase = self.timings.phases()
        try:

            frozen_languages = {}
            frozen_streams = {}
            strict_shadow = {}

            def decoded_units():
                for item in items:
                    self.counts['items'] += 1
                    try:
                        if prefetch is not None:
                            with self.timings.measure('prefetch_wait'):
                                # Packed segmentation retains the original batch order.
                                item, future = prefetch.take(ordered=self.flight is not None)
                                samples = future.result()
                        else:
                            samples = self._decode_context(item)
                        samples, frozen_language, frozen_stream, shadow_silent = samples
                        shapes[item.segment_id]['samples'] = len(samples)
                        duration = len(samples) / SAMPLE_RATE
                        if (
                            not 0 < duration <= self.config.max_unit_seconds
                            or abs(duration - item.duration_seconds) > 0.1
                        ):
                            raise ValueError('decoded duration differs from admitted capture')
                    except Exception as exc:
                        fail(item, exc, 'fetch_decode')
                        continue
                    frozen_languages[item.segment_id] = frozen_language
                    frozen_streams[item.segment_id] = frozen_stream
                    strict_shadow[item.segment_id] = shadow_silent
                    if self.config.words == 'parakeet' and not item.shadow:
                        # Record the frozen route decision before either packed
                        # or serial VAD can fail. This is not an ASR-call receipt.
                        record_route(
                            'worker',
                            frozen_language,
                            'blocked' if language_class(frozen_language) != 'supported' else 'parakeet',
                            segment_id=item.segment_id,
                        )
                    yield item, samples

            flight_excluded = set()
            if self.flight is None:
                # Serial: VAD each unit as soon as it is decoded (prefetch overlap).
                units = ((unit, None) for unit in decoded_units())
            else:
                # One packed segmentation pass shared by VAD and diarization; a
                # None feature selects the unchanged serial VAD call for that unit.
                decoded = list(decoded_units())

                def language_blocked(unit):
                    if self.config.words != 'parakeet':
                        return False
                    return language_class(frozen_languages.get(unit[0].segment_id)) != 'supported'

                eligible = [unit for unit in decoded if not language_blocked(unit)]
                eligible_ids = {item.segment_id for item, _ in eligible}
                # A frozen language the word provider cannot serve can only end
                # at the language barrier; such units never join the packed
                # segmentation pass. The per-unit loop resolves them with the
                # independent strict VAD instead of a serial pyannote forward.
                flight_excluded = {item.segment_id for item, _ in decoded} - eligible_ids
                flight_features = iter(self._flight_segment(eligible))
                units = (
                    (unit, None if unit[0].segment_id not in eligible_ids else next(flight_features))
                    for unit in decoded
                )
            for (item, samples), features in units:
                stage = 'vad_windows'
                try:
                    duration = len(samples) / SAMPLE_RATE
                    silence = None
                    spans = prepared_vad if prepared is not None and prepared.item is item else None
                    pyannote_observed = spans is not None
                    if item.segment_id in flight_excluded and worker_validation_disposition_enabled():
                        # Excluded from the packed pass by the frozen language:
                        # the independent strict VAD decides speech vs silence
                        # with no pyannote forward at all. Speech raises at the
                        # language barrier; strict silence is the disposition;
                        # unavailable evidence falls back to the serial VAD call.
                        strict_failed = False
                        try:
                            silence = inspect_silence(item, samples)
                        except Exception:
                            silence = None
                            strict_failed = True
                        if not strict_failed and silence is None:
                            raise BatchValidationError(ValidationReason.UNSUPPORTED_LANGUAGE)
                        if not strict_failed:
                            spans = []
                    if spans is None:
                        try:
                            spans = list(
                                self.timings.call('vad', self.vad, samples)
                                if features is None
                                else self.timings.call('vad', self.flight.vad_spans, samples, features)
                            )
                            pyannote_observed = True
                        except BatchValidationError as error:
                            if error.reason != 'vad_bounds' or not worker_validation_disposition_enabled():
                                raise
                            # A frame may start beyond a very short real buffer (20 ms
                            # in production). Only independent strict VAD can establish
                            # silence; malformed/unavailable evidence stays held.
                            try:
                                silence = inspect_silence(item, samples)
                            except Exception:
                                pass
                            if silence is None:
                                raise
                            spans = []
                    shapes[item.segment_id]['vad_spans'] = len(spans)
                    # The sampling predicate is deterministic by segment hash, so
                    # this re-evaluation agrees with the decode-time decision;
                    # unsampled units emit no shadow counters at all.
                    if not item.shadow and strict_vad_shadow_sampled(item.segment_id):
                        try:
                            worker_metrics.strict_vad(
                                strict_shadow.get(item.segment_id) if pyannote_observed else None, bool(spans)
                            )
                        except Exception:
                            pass  # Shadow observation never changes the verdict.
                    clips = self.timings.call(
                        'windows', lambda: list(speech_windows(item, samples, spans, self.config))
                    )
                    shapes[item.segment_id]['windows'] = len(clips)
                    speech_spans = vad_speech_spans(spans, len(samples))
                    state: dict[str, Any] = {
                        'item': item,
                        'samples': samples,
                        'words': [],
                        'silence': not clips,
                        'silence_payload': silence,
                        'reused': False,
                        'speech_spans': speech_spans,
                        'speech_seconds': sum(span['end'] - span['start'] for span in speech_spans),
                        'window_min_samples': min((len(w.samples) for w in clips), default=0),
                        'window_max_samples': max((len(w.samples) for w in clips), default=0),
                        'flight_features': features,
                    }
                    states[item.segment_id] = state
                    state['stream'] = frozen_streams.get(item.segment_id)
                    # Resolved once at decode; a second language_of() pop reads None.
                    state['stt_language'] = frozen_languages.get(item.segment_id)
                    if self.config.words == 'parakeet':
                        # A new-admission rollback cannot revoke the quality
                        # boundary for audio already in this worker's custody.
                        blocked = language_class(state['stt_language']) != 'supported'
                        if blocked and clips:
                            # Never ask a fixed-language recognizer to guess an
                            # unknown language, even if it would return words.
                            # Keep encrypted audio for independent recovery; this
                            # is not evidence of an empty recognizer response.
                            raise BatchValidationError(ValidationReason.UNSUPPORTED_LANGUAGE)
                    if not clips:
                        self.counts['silence'] += 1
                        continue
                    # Every non-silent unit can be a later unit's predecessor.
                    state['vad_raw'] = spans
                    receipt = None
                    if not item.shadow and self.config.reuse_live and self.live_words:
                        if sync_live_dedupe_active_for(item.owner_id):
                            receipt = self.live_words(item)
                    if (
                        receipt is not None
                        and receipt.audio_uri == item.audio_uri
                        and abs(receipt.duration_seconds - duration) <= 0.01
                        and receipt.full_source_coverage
                        and receipt.record_quality
                        and receipt.words
                    ):
                        state['words'] = validate_words(receipt.words, duration)
                        state['reused'] = True
                        self.counts['reused_live'] += 1
                    else:
                        state['asr_clips'] = clips
                        # After VAD found speech, language validation passed and live-word
                        # reuse did not apply: only units that will reach ASR are prefetched.
                        if receipts is not None and not item.shadow and cap_dispatch_enabled(item.owner_id, 'batch'):
                            receipt_prefetch.append(item.segment_id)
                            if len(receipt_prefetch) >= RECEIPT_LEASES_PER_CALL:
                                receipts.request(receipt_prefetch)
                                receipt_prefetch.clear()
                except Exception as exc:
                    fail(item, exc, stage)
            if receipts is not None and receipt_prefetch:
                receipts.request(receipt_prefetch)
                receipt_prefetch.clear()

            phase.mark('chain_vad_phase')
            # Only serial VAD may run ahead. Restore admission order before
            # populating the bounded context index, ASR, and publication.
            states = {item.segment_id: states[item.segment_id] for item in items if item.segment_id in states}
            # Predecessors in this flight become visible before any lookup;
            # earlier flights' tails persist in the bounded index.
            for state in states.values():
                if state['item'].segment_id not in failed:
                    self.left_context.remember(
                        state['item'], state['samples'], state.get('vad_raw') or [], state.get('stream')
                    )
            attached = self.counts['left_context']
            for state in states.values():
                clips = state.pop('asr_clips', None)
                if not clips or state['item'].segment_id in failed:
                    continue
                windows.extend(self._with_left_context(state, clips))
            if self.counts['left_context'] > attached:
                logger.info(
                    'event=batch_asr_left_context units=%d attached=%d',
                    len(items),
                    self.counts['left_context'] - attached,
                )

            batches = list(pack_windows(windows, self.config))

            def required_of(batch):
                return {
                    w.segment_id
                    for w in batch
                    if not states[w.segment_id]['item'].shadow
                    and cap_dispatch_enabled(states[w.segment_id]['item'].owner_id, 'batch')
                }

            for index, batch in enumerate(batches):
                batch = [w for w in batch if w.segment_id not in failed and w.segment_id not in held]
                required = required_of(batch)
                backed: dict[str, float] = {}
                if required:
                    # Authorization belongs immediately before ASR, after potentially
                    # slow decode/VAD and between successive microbatches. Missing
                    # policy authority is a hold, never provider permission. A row may
                    # instead launch on a fresh speculative receipt (SCA-5987 PR B).
                    sync, backed = receipt_rows(batch, required)
                    if sync:
                        hold(admission(sync))
                    batch = [w for w in batch if w.segment_id not in held]
                    backed = {segment_id: at for segment_id, at in backed.items() if segment_id not in held}
                if receipts is not None and receipts.enabled and index + 1 < len(batches):
                    # Microbatch k+1's receipts are requested as microbatch k is handed off.
                    receipts.request(
                        sorted(
                            required_of(
                                [
                                    w
                                    for w in batches[index + 1]
                                    if w.segment_id not in failed and w.segment_id not in held
                                ]
                            )
                        )
                    )
                if not batch:
                    continue

                handed: dict[str, float] = {}

                def gate(backed=backed, handed=handed):
                    # The worker's handoff to the model, read from one monotonic sample: every
                    # receipt-backed row still leased and at most receipts.max_age old, inclusive
                    # (PR B's receipt bound, or PR C's grant window).
                    # Nothing else runs between this sample and the model call: telemetry waits.
                    assert receipts is not None
                    now = receipts.clock()
                    lost = [segment_id for segment_id in backed if receipts.is_lost(segment_id)]
                    late = [segment_id for segment_id, at in backed.items() if not 0 <= now - at <= receipts.max_age]
                    if lost or late:
                        raise ReceiptRefused(late, lost=lost)
                    handed.update({segment_id: now - at for segment_id, at in backed.items()})

                def account_handoff(handed=handed):
                    # After the attempt, pass or raise: the accepted sample, never a later reading.
                    assert receipts is not None
                    for segment_id, age in handed.items():
                        receipts.used.add(segment_id)
                        receipts.count('used')
                        receipts.handoff(age)
                    handed.clear()

                try:
                    hypotheses = None
                    dispatch_outcomes: list[str] = []
                    while batch:
                        launch = {'before_launch': gate} if backed else {}
                        try:
                            try:
                                with asr_spend.windows(
                                    'primary', (spend_cohort(w.segment_id) for w in batch)
                                ) as dispatch_outcomes:
                                    hypotheses = self.timings.call(
                                        'asr', self.words.transcribe_batch, [w.samples for w in batch], **launch
                                    )
                            finally:
                                if handed:
                                    account_handoff()
                            break
                        except ReceiptRefused as refused:
                            # First refusal: no launch happened. Every receipt-backed row
                            # takes one synchronous recheck, and the rest of the flight is
                            # synchronous, so the retry cannot be refused again.
                            assert receipts is not None
                            receipts.disable()
                            lost = set(refused.lost)
                            expired = (set(refused.segments) & backed.keys()) - lost
                            receipts.count('lost_at_launch', len(lost))
                            receipts.count('expired', len(expired))
                            receipts.count('converted', len(backed.keys() - expired - lost))

                            # A lost lease never retries, receipt-backed or not: before the
                            # conversion call and again after it, since loss can land during it.
                            def drop_lost():
                                assert receipts is not None
                                for window in batch:
                                    if window.segment_id in lost or receipts.is_lost(window.segment_id):
                                        held.add(window.segment_id)
                                        held_reasons.setdefault(window.segment_id, '')

                            drop_lost()
                            batch = [w for w in batch if w.segment_id not in held]
                            # Every row about to retry is rechecked, the synchronously
                            # admitted ones too: the conversion call aged their admission.
                            if batch:
                                hold(admission(required_of(batch)))
                                drop_lost()
                            batch = [w for w in batch if w.segment_id not in held]
                            backed = {}
                    if hypotheses is None:
                        continue
                    for window in batch:
                        if not states[window.segment_id]['item'].shadow and cap_dispatch_enabled(
                            states[window.segment_id]['item'].owner_id, 'batch'
                        ):
                            accepted(window.segment_id, window.duration)
                    if len(hypotheses) != len(batch):
                        raise ValueError('provider result cardinality mismatch')
                except Exception as exc:
                    for window in batch:
                        fail(states[window.segment_id]['item'], exc, 'asr')
                    continue
                for position, (window, hypothesis) in enumerate(zip(batch, hypotheses)):
                    if len(dispatch_outcomes) == len(batch) and dispatch_outcomes[position] == 'words':
                        primary_spend.setdefault(window.segment_id, []).append((dispatch_outcomes, position))
                    try:
                        checked_words = bounded_window_words(hypothesis, window.duration)
                        for word in checked_words:
                            start, end = [t + window.start for t in word['timestamp']]
                            midpoint = (start + end) / 2
                            if midpoint < 0:
                                # Left-context words are the predecessor's; they never
                                # count as this unit's ASR output (empty_asr stays empty_asr).
                                continue
                            shapes[window.segment_id]['asr_words'] += 1
                            if window.core_start <= midpoint < window.core_end:
                                # A left-context window may own a word straddling the seam.
                                states[window.segment_id]['words'].append({**word, 'timestamp': [max(0.0, start), end]})
                    except Exception as exc:
                        fail(states[window.segment_id]['item'], exc, 'word_clocks')

            # SCA-5987 PR C: units whose downstream GPU work still rides a lease-time grant.
            carried: set[str] = set()

            def fence(segments):
                """Before a downstream GPU launch: a carried grant past its window, unknown or lost
                takes one synchronous check; a lost lease is held without one. A checked unit is synchronously admitted and leaves ``carried``. A blocking
                check ages the others, so the remaining carried rows are resampled until none is late."""
                assert receipts is not None
                segments = set(segments)
                while True:
                    late = receipts.downstream(segments)
                    carried.difference_update(late)
                    segments -= late
                    late -= failed | held
                    if not late:
                        return
                    gone = {segment_id for segment_id in late if receipts.is_lost(segment_id)}
                    hold({segment_id: '' for segment_id in gone})
                    if late - gone:
                        hold(admission(late - gone))

            def carried_fence(segments):
                if receipts is not None and (segments := set(segments) & carried):
                    fence(segments)

            if receipts is not None:
                # Every unit whose ASR launched on a receipt takes one synchronous check after
                # ASR and before any downstream GPU work (single_speaker, packed or serial
                # diarization and its retries), even when a later refusal disabled receipts.
                # A grant still inside its window is carried instead and fenced again before
                # each downstream launch (SCA-5987 PR C).
                post = {segment_id for segment_id in receipts.used if segment_id in states}
                receipts.used.difference_update(post)
                post -= failed | held
                if post:
                    carried.update(post)
                    fence(post)
            phase.mark('chain_asr_phase')
            prepared = []
            for state in states.values():
                item = state['item']
                if item.segment_id in held:
                    results.append(HeldWork(item.segment_id, reason=held_reasons.get(item.segment_id, '')))
                    continue
                if item.segment_id in failed:
                    continue
                stage = 'assemble_words'
                try:
                    duration = len(state['samples']) / SAMPLE_RATE
                    words = validate_words(sorted(state['words'], key=lambda w: w['timestamp'][0]), duration)
                    safety = self.config.words == 'parakeet' and safety_net_enabled()
                    if safety and words and near_empty_words(words, state['speech_seconds']):
                        # Punctuation/single-character debris is not sufficient
                        # recognition of a speech-bearing unit. Replace the whole
                        # hypothesis; never combine it with the retry.
                        for outcomes, index in primary_spend.get(item.segment_id, ()):
                            outcomes[index] = 'near_empty'
                        words = []
                    if not state['silence'] and not words and self.recover_words is not None:
                        # Retry this unit once, independently of the length-bucketed
                        # batch and VAD/core selection. Never combine partial text
                        # with a second hypothesis or publish a fabricated silence.
                        reason = 'no_owned_words' if shapes[item.segment_id]['asr_words'] else 'empty_asr'
                        stage = 'asr_recovery'
                        retry_samples, retry_offset = (
                            empty_retry_audio(state, self.left_context, self.config.max_padded_seconds)
                            if safety and state['speech_seconds'] >= 1
                            else (state['samples'], 0.0)
                        )
                        fits_retry = padded_retry_fits(retry_samples, self.config.max_padded_seconds)
                        if long_speech_handoff(state, reason):
                            # Repadding cannot make Parakeet transcribe a language it
                            # does not have. Hand off to recovery without a retry.
                            words = []
                            state['padded_retry'] = 'skipped_long_speech'
                            state['padded_retry_empty'] = False
                            recovery_records.append(
                                (
                                    item.segment_id,
                                    reason,
                                    len(state['samples']),
                                    0,
                                    shapes[item.segment_id]['asr_words'],
                                    shapes[item.segment_id]['windows'],
                                    state['window_min_samples'],
                                    state['window_max_samples'],
                                    round(state['speech_seconds'] * SAMPLE_RATE),
                                    'skipped_long_speech',
                                )
                            )
                        else:
                            if not item.shadow and cap_dispatch_enabled(item.owner_id, 'batch'):
                                dispatch_hold = []

                                def recheck():
                                    reason = admission({item.segment_id}).get(item.segment_id)
                                    dispatch_hold.clear()
                                    dispatch_hold.append(reason)
                                    if reason is None:
                                        carried.discard(item.segment_id)  # synchronously admitted now
                                    return reason is None

                                with asr_spend.windows('recovery', (spend_cohort(item.segment_id),)) as retry_outcomes:
                                    recovered = self.timings.call(
                                        'asr_recovery',
                                        self.recover_words,
                                        retry_samples,
                                        self.config.max_padded_seconds,
                                        before_dispatch=recheck,
                                        after_dispatch=lambda seconds: accepted(item.segment_id, seconds),
                                    )
                                if recovered is None and (
                                    fits_retry
                                    or not (
                                        reason == 'empty_asr'
                                        and (empty_asr_recovery_enabled() or safety)
                                        or reason in {'empty_asr', 'no_owned_words'}
                                        and (empty_asr_disposition_enabled() or safety)
                                    )
                                ):
                                    held.add(item.segment_id)
                                    hold_reason = dispatch_hold[0] if dispatch_hold and dispatch_hold[0] else ''
                                    held_reasons[item.segment_id] = hold_reason
                                    results.append(HeldWork(item.segment_id, reason=hold_reason))
                                    continue
                            else:
                                with asr_spend.windows('recovery', (spend_cohort(item.segment_id),)) as retry_outcomes:
                                    recovered = self.timings.call(
                                        'asr_recovery',
                                        self.recover_words,
                                        retry_samples,
                                        self.config.max_padded_seconds,
                                    )
                            if recovered is None or not fits_retry:
                                words = []
                                state['padded_retry'] = 'skipped_oversize'
                                state['padded_retry_empty'] = False
                                recovery_outcome = 'skipped_oversize'
                            else:
                                retry_words = validate_words(recovered, len(retry_samples) / SAMPLE_RATE)
                                words = []
                                for word in retry_words:
                                    start, end = [t + retry_offset for t in word['timestamp']]
                                    if 0 <= (start + end) / 2 < duration:
                                        words.append({**word, 'timestamp': [max(0.0, start), min(duration, end)]})
                                words = validate_words(words, duration)
                                if safety and words and near_empty_words(words, state['speech_seconds']):
                                    if retry_outcomes == ['words']:
                                        retry_outcomes[0] = 'near_empty'
                                    words = []
                                state['padded_retry'] = 'recovered' if words else 'empty'
                                state['padded_retry_empty'] = not words
                                recovery_outcome = 'recovered' if words else 'empty'
                            recovery_records.append(
                                (
                                    item.segment_id,
                                    reason,
                                    len(state['samples']),
                                    len(words),
                                    shapes[item.segment_id]['asr_words'],
                                    shapes[item.segment_id]['windows'],
                                    state['window_min_samples'],
                                    state['window_max_samples'],
                                    round(state['speech_seconds'] * SAMPLE_RATE),
                                    recovery_outcome,
                                )
                            )
                        stage = 'assemble_words'
                    silence = state['silence_payload']
                    if not state['silence'] and not words and not shapes[item.segment_id]['asr_words']:
                        if worker_silence_disposition_enabled():
                            try:
                                silence = inspect_silence(item, state['samples'])
                            except Exception:
                                # Unavailable/invalid strict VAD is never silence. Keep
                                # the original empty-ASR quarantine and recovery route.
                                silence = None
                            if silence is not None:
                                state['silence'] = True
                                state['speech_spans'], state['speech_seconds'] = [], 0.0
                                self.counts['silence'] += 1
                        elif not item.shadow and strict_vad_shadow_sampled(item.segment_id):
                            try:
                                # Rollback qualification only: do not alter state or
                                # suppress EMPTY_ASR when disposition is disabled.
                                observed = inspect_silence(item, state['samples'])
                                worker_metrics.strict_vad(observed is not None, True, asr_empty=True)
                            except Exception:
                                pass
                    if not state['silence'] and not words:
                        raise BatchValidationError(
                            ValidationReason.NO_OWNED_WORDS
                            if shapes[item.segment_id]['asr_words']
                            else ValidationReason.EMPTY_ASR
                        )
                    if self.single_speaker and words:
                        carried_fence({item.segment_id})
                        if item.segment_id in held:
                            results.append(HeldWork(item.segment_id, reason=held_reasons.get(item.segment_id, '')))
                            continue
                    # The triage adapter must return existing calibrated resolution.
                    resolution = (
                        self.single_speaker(item, state['samples'], words) if self.single_speaker and words else None
                    )
                    single = (
                        resolution is not None
                        and resolution.coverage >= 0.9
                        and len(set(resolution.speaker_ids.values())) == 1
                    )
                    evidence = speech_regions(state['speech_spans'], words, duration) if words else []
                    prepared.append((item, state, words, silence, duration, single, evidence))
                except Exception as exc:
                    fail(item, exc, stage)

            phase.mark('chain_assemble_phase')
            carried_fence(
                state['item'].segment_id
                for _, state, _, _, _, single, _ in prepared
                if not state['silence'] and not single
            )
            if held:
                kept = []
                for entry in prepared:
                    if entry[0].segment_id in held:
                        results.append(HeldWork(entry[0].segment_id, reason=held_reasons.get(entry[0].segment_id, '')))
                    else:
                        kept.append(entry)
                prepared = kept
            # Speaker labels never pool across units: packing shares only model
            # forwards. Missing outcomes take the serial diarize call below.
            flight_diarized = self._flight_diarize(
                [state for _, state, _, _, _, single, _ in prepared if not state['silence'] and not single]
            )
            for item, state, words, silence, duration, single, evidence in prepared:
                # The admitted pull bounds pending payloads/receipts to 32;
                # executor size bounds simultaneous uploads. Never wait for an
                # upload here: both GPU locks remain held until this returns.
                # Settlement after CUDA quiescence retains publication custody.
                stage = 'assemble_words'
                try:
                    if state['silence']:
                        diarization = {'turns': [], 'outcome': 'silence'}
                    elif single:
                        diarization = {
                            'turns': [{'start': 0, 'end': duration, 'speaker': 'SPEAKER_00'}],
                            'outcome': 'skipped_single',
                        }
                    else:
                        stage = 'diarize'
                        diarization = flight_diarized.get(item.segment_id)
                        if isinstance(diarization, BaseException):
                            raise diarization
                        if diarization is None:
                            # Serial diarization can call the model twice (compacted, then full
                            # audio): a carried unit is fenced before each actual call.
                            def fenced(audio, segment_id=item.segment_id):
                                carried_fence({segment_id})
                                if segment_id in held:
                                    raise _DownstreamHeld()
                                return self.diarize(audio)

                            try:
                                diarization = self.timings.call(
                                    'diarize',
                                    self._diarize_unit,
                                    state['samples'],
                                    evidence,
                                    words,
                                    **({'diarize': fenced} if item.segment_id in carried else {}),
                                )
                            except _DownstreamHeld:
                                results.append(HeldWork(item.segment_id, reason=held_reasons.get(item.segment_id, '')))
                                continue
                    payload = {
                        'words': words,
                        'diarization': diarization,
                        'words_provider': 'live_record' if state['reused'] else self.config.words,
                        'diarizer': self.config.diarizer,
                        'audio_seconds': duration,
                        'speech_seconds': state['speech_seconds'],
                        'speech_spans': state['speech_spans'],
                    }
                    if silence is not None:
                        payload.update(silence)
                    # Shadow units are synthetic idle-time traffic; they must not
                    # skew the production parity distributions.
                    if not item.shadow:
                        record_unit_diarization(
                            'silence' if state['silence'] else 'skipped_single' if (single) else 'diarized',
                            diarization.get('turns') if isinstance(diarization, dict) else None,
                            flight_batching=self.config.flight_batching,
                        )
                    if not item.shadow and cap_dispatch_enabled(item.owner_id, 'batch'):
                        payload['cap_dispatch'] = {
                            'omi_funded_accepted_provider_audio_seconds': state.get('cap_provider_audio_seconds', 0),
                            'admission': 'authorized_compute',
                        }
                    stage = 'persist'
                    from utils.batch_pipeline.language_receipt import observation

                    language_receipt = None
                    if item.language_receipt_enabled:
                        language_receipt = observation(
                            state.get('stt_language'),
                            'none' if state['silence'] else 'live_record' if state['reused'] else self.config.words,
                            words,
                        )
                    if self._io is not None:
                        # Encrypt/upload while the GPU diarizes the next item. The
                        # result keeps its admitted position; failures settle below.
                        results.append(None)
                        pending_persist.append(
                            (
                                len(results) - 1,
                                item,
                                self._io.submit(self.timings.call, 'persist', self.persist, item, payload),
                                state['silence'],
                                silence is not None,
                                language_receipt,
                            )
                        )
                        continue
                    uri = self.timings.call('persist', self.persist, item, payload)
                    results.append(
                        WorkResult(
                            item.segment_id,
                            uri,
                            'silence' if state['silence'] else 'success',
                            language_receipt=language_receipt,
                            worker_image_digest=self.worker_image_digest,
                        )
                    )
                    if silence is not None:
                        silence_records.append(item.segment_id)
                except Exception as exc:
                    fail(item, exc, stage)
            phase.mark('chain_diarize_phase')
            handed_off = True
        finally:
            if prefetch is not None:
                prefetch.close()
            # A fatal error abandons the flight; never leave writes running past it.
            if not handed_off:
                wait_futures([entry[2] for entry in pending_persist])

        # Deferred receipts retain failure evidence, never decoded waveforms.
        # Otherwise earlier groups would defeat the two-hour host-memory bound.
        for state in states.values():
            for field in ('samples', 'asr_clips', 'flight_features'):
                state.pop(field, None)

        def finish():
            while pending_persist:
                settle_persist(pending_persist.pop(0))
            results[:] = [result for result in results if result is not None]
            shadow_ids = {item.segment_id for item in items if item.shadow}
            # Emit only strings/integers after every item exception handler has exited.
            # Handler error printers must not inherit the private worker exception.
            for (
                segment_id,
                reason,
                samples,
                owned,
                asr_words,
                clips,
                shortest,
                longest,
                speech,
                recovery_outcome,
            ) in recovery_records:
                if segment_id in shadow_ids:
                    continue
                try:
                    record_fallback(
                        component='stt_selection',
                        from_mode='batch',
                        to_mode='batch',
                        reason='other',
                        outcome=(
                            'recovered'
                            if owned
                            else (
                                'degraded'
                                if recovery_outcome in {'skipped_oversize', 'skipped_long_speech'}
                                else 'exhausted'
                            )
                        ),
                    )
                    logger.info(
                        'event=batch_asr_recovery segment_id=%s reason=%s samples=%d owned_words=%d outcome=%s '
                        'asr_words=%d windows=%d window_min_samples=%d window_max_samples=%d speech_samples=%d',
                        segment_id,
                        reason,
                        samples,
                        owned,
                        recovery_outcome,
                        asr_words,
                        clips,
                        shortest,
                        longest,
                        speech,
                    )
                except Exception:
                    pass  # Metrics/logging cannot invalidate a completed inference.
            for segment_id in silence_records:
                if segment_id in shadow_ids:
                    continue
                try:
                    record_fallback(
                        component='stt_selection',
                        from_mode='batch',
                        to_mode='none',
                        reason='other',
                        outcome='recovered',
                    )
                    logger.info('event=batch_worker_silence_disposition segment_id=%s outcome=silence', segment_id)
                except Exception:
                    pass  # Observability cannot invalidate a persisted result.
            for (
                error_class,
                failure_stage,
                segment_id,
                reason,
                samples,
                spans,
                clips,
                asr_words,
                owned,
            ) in failure_records:
                try:
                    if segment_id in shadow_ids:
                        logger.info('event=batch_shadow_worker_failure stage=%s reason=%s', failure_stage, reason)
                        continue
                    logger.error(
                        'event=batch_worker_failed error_class=%s stage=%s segment_id=%s reason=%s '
                        'samples=%d vad_spans=%d windows=%d asr_words=%d owned_words=%d',
                        error_class,
                        failure_stage,
                        segment_id,
                        reason,
                        samples,
                        spans,
                        clips,
                        asr_words,
                        owned,
                    )
                except Exception:
                    pass  # Observability failure must never discard healthy results.
            return results

        return PendingResults(finish, [entry[2] for entry in pending_persist])
