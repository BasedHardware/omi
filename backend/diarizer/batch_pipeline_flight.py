"""Flight-level pyannote batching for the dedicated batch GPU chain.

The serial chain runs the community-1 segmentation model twice per item (once
inside VAD, once inside diarization) and the WeSpeaker ResNet trunk once per
(chunk, local speaker) pair, although the waveform is identical for the three
local speakers of a chunk. This adapter removes that duplicated model work and
packs the remaining forwards across the items of one locked flight:

* one raw segmentation pass per item, packed across items, shared by VAD
  (CPU aggregation/binarization) and diarization (``get_segmentations``);
* one ResNet trunk forward per chunk, pooled per local speaker with the same
  masks and statistics pooling, packed across items.

Each forward keeps the deployment's pinned model batch size, so a forward is
bounded by that batch; the embedding trunk now sees up to that many chunk
waveforms per forward where stock pyannote embedded one chunk per pair.
``budget_seconds`` bounds the audio packed into one group (host-side features
held between stages). A unit longer than the budget, an unsupported model
layout, any non-fatal failure, or a CUDA out-of-memory error inside the packed
path falls back to the unchanged serial pyannote calls. Other fatal CUDA
errors propagate to the chain's quarantine.

Clustering, reconstruction and labelling remain pyannote's own ``apply``; only
its two model-feature hooks read the precomputed values.

With packing off, ``install_shared_trunk`` gives the serial chain the same
per-chunk trunk forward, one unit at a time, and ``VadSegmentationReuse``
hands a full-unit diarization the raw segmentation scores its own VAD computed.
Its kernel fast path (SCA-5987) also runs that trunk in TF32 and settles a
one-speaker unit from two anchor chunks without embedding every chunk or
running VBx.
"""

from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import metadata
import logging
import math
import threading
import warnings
import weakref
from typing import Any, Callable, Sequence

import numpy as np
from prometheus_client import Counter

try:
    import torch as _torch  # type: ignore[reportMissingImports]  # GPU runtime dependency
    import torch.nn.functional as _functional  # type: ignore[reportMissingImports]
    import pyannote.core as _core  # type: ignore[reportMissingImports]
    from pyannote.audio.core import task as _task  # type: ignore[reportMissingImports]
    from pyannote.audio.utils import reproducibility as _reproducibility  # type: ignore[reportMissingImports]
except ImportError:
    _torch = _functional = _core = _task = _reproducibility = None

# Optional GPU-image modules; the model-free backend venv imports this file too.
torch: Any = _torch
functional: Any = _functional
Segment: Any = getattr(_core, 'Segment', None)
SlidingWindow: Any = getattr(_core, 'SlidingWindow', None)
SlidingWindowFeature: Any = getattr(_core, 'SlidingWindowFeature', None)
Resolution: Any = getattr(_task, 'Resolution', None)
fix_reproducibility: Any = getattr(_reproducibility, 'fix_reproducibility', None)

from diarizer.batch_pipeline import SAMPLE_RATE, crop_model_vad_spans, is_fatal_cuda_error
from utils.stt.diarization_turns import exclusive_from_activity, overlap_regions
from utils.batch_pipeline import leaf_timings

logger = logging.getLogger(__name__)

SEGMENTATION_KEY = 'omi_flight_segmentation'
EMBEDDINGS_KEY = 'omi_flight_embeddings'
# trunk_embedding_rows mirrors SpeakerDiarization.get_embeddings of these
# releases; any other pyannote.audio keeps its stock per-pair forward.
SHARED_TRUNK_PYANNOTE_VERSIONS = ('4.0.',)
VAD_SEGMENTATION_KEY = 'omi_vad_segmentation'
# Two-anchor single-speaker bypass (dev-L4 Bench A, 2026-12-17): units with more
# than two active chunks and at most one active local speaker per chunk whose
# first and last active chunks embed at or above this cosine get one cluster.
SINGLE_SPEAKER_ANCHOR_COSINE = 0.85

SINGLE_SPEAKER_ANCHORS = Counter(
    'omi_batch_diarize_single_speaker_anchor_total',
    'Serial-chain units checked by the two-anchor single-speaker bypass: bypassed skips the other chunk '
    'embeddings and VBx, rejected embeds every chunk and clusters as stock',
    ['outcome'],
    registry=None,
)
COLLECTORS = (SINGLE_SPEAKER_ANCHORS,)


def is_out_of_memory(exc) -> bool:
    """Allocator exhaustion only; never device asserts or illegal accesses."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if type(exc).__name__ == 'OutOfMemoryError' or isinstance(exc, MemoryError):
            return True
        if 'out of memory' in str(exc).lower():
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def flight_groups(seconds: Sequence[float], budget_seconds: float) -> tuple[list[list[int]], list[int]]:
    """Pack indices in order into groups of at most ``budget_seconds`` audio.

    Units longer than the budget are returned separately for the serial path.
    """
    groups, current, total, serial = [], [], 0.0, []
    for index, value in enumerate(seconds):
        if value > budget_seconds:
            serial.append(index)
            continue
        if current and total + value > budget_seconds:
            groups.append(current)
            current, total = [], 0.0
        current.append(index)
        total += value
    if current:
        groups.append(current)
    return groups, serial


def packed_batches(counts: Sequence[int], batch_size: int):
    """Yield [(owner, local_index), ...] batches over concatenated per-owner rows."""
    batch = []
    for owner, count in enumerate(counts):
        for local in range(count):
            batch.append((owner, local))
            if len(batch) == batch_size:
                yield batch
                batch = []
    if batch:
        yield batch


@dataclass
class FlightFeatures:
    """Raw (non-aggregated, multilabel) segmentation of one decoded unit."""

    segmentation: Any
    num_samples: int
    has_last_chunk: bool


def diarization_payload(output) -> dict:
    activity = [
        {'start': float(t.start), 'end': float(t.end), 'speaker': str(s)} for t, s in output.speaker_diarization
    ]
    exclusive = getattr(output, 'exclusive_speaker_diarization', None)
    turns = (
        [{'start': float(t.start), 'end': float(t.end), 'speaker': str(s)} for t, s in exclusive]
        if exclusive is not None
        else exclusive_from_activity(activity)
    )
    return {'turns': turns, 'overlaps': overlap_regions(activity), 'backend': 'pyannote'}


def unsupported_reason(diarizer, vad) -> str | None:
    """Return why the packed path cannot reproduce the serial calls, if it cannot."""
    if torch is None or SlidingWindowFeature is None or fix_reproducibility is None:
        return 'runtime_unavailable'
    try:
        seg, vseg = diarizer._segmentation, vad._segmentation
        spec = seg.model.specifications
        checks = {
            'shared_model': seg.model is vseg.model,
            'same_chunking': seg.duration == vseg.duration and seg.step == vseg.step,
            'same_forward_batch': seg.batch_size == vseg.batch_size,
            'raw_diarization_segmentation': seg.skip_aggregation is True,
            'aggregated_vad': vseg.skip_aggregation is False and vseg.pre_aggregation_hook is not None,
            'multilabel_conversion': seg.skip_conversion is False and vseg.skip_conversion is False,
            'single_frame_task': not isinstance(spec, tuple) and spec.resolution == Resolution.FRAME,
            'powerset': bool(getattr(spec, 'powerset', False)),
            'not_training': not diarizer.training and not vad.training,
            'vad_binarize': callable(getattr(vad, '_binarize', None)),
            'pipeline_hooks': all(
                callable(getattr(diarizer, name, None)) for name in ('get_segmentations', 'get_embeddings')
            ),
        }
    except Exception:
        return 'model_layout'
    failed = sorted(name for name, ok in checks.items() if not ok)
    return failed[0] if failed else None


def _pyannote_version() -> str | None:
    try:
        return metadata.version('pyannote-audio')
    except Exception:
        return None


def _shared_trunk_supported(diarizer) -> bool:
    version = _pyannote_version()
    if version is None or not version.startswith(SHARED_TRUNK_PYANNOTE_VERSIONS):
        return False
    try:
        embedding = diarizer._embedding
        model = embedding.model_
        return (
            type(embedding).__name__ == 'PyannoteAudioPretrainedSpeakerEmbedding'
            and callable(getattr(model, 'forward_frames', None))
            and callable(getattr(model, 'forward_embedding', None))
            and not getattr(model, 'fbank_only', False)
            and int(diarizer.embedding_batch_size) >= 1
        )
    except Exception:
        return False


def trunk_embedding_rows(diarizer, file, binarized, exclude_overlap, *, only=None):
    """SpeakerDiarization.get_embeddings' crops and masks, one row per chunk.

    Lazy like the serial generator: only one model batch of 10s crops is
    materialized at a time, never the whole group. ``only`` keeps just those
    chunk indices, in order, without cropping the others.
    """
    embedding = diarizer._embedding
    duration = binarized.sliding_window.duration
    _, num_frames, _ = binarized.data.shape
    if exclude_overlap:
        min_num_samples = embedding.min_num_samples
        num_samples = duration * embedding.sample_rate
        min_num_frames = math.ceil(num_frames * min_num_samples / num_samples)
        clean_frames = 1.0 * (np.sum(binarized.data, axis=2, keepdims=True) < 2)
        clean = SlidingWindowFeature(binarized.data * clean_frames, binarized.sliding_window)
    else:
        min_num_frames = -1
        clean = SlidingWindowFeature(binarized.data, binarized.sliding_window)
    for index, ((chunk, masks), (_, clean_masks)) in enumerate(zip(binarized, clean)):
        if only is not None and index not in only:
            continue
        waveform, _ = diarizer._audio.crop(file, chunk, mode='pad')
        masks = np.nan_to_num(masks, nan=0.0).astype(np.float32)
        clean_masks = np.nan_to_num(clean_masks, nan=0.0).astype(np.float32)
        used = [
            clean_mask if np.sum(clean_mask) > min_num_frames else mask
            for mask, clean_mask in zip(masks.T, clean_masks.T)
        ]
        yield waveform, np.stack(used)


@contextmanager
def wespeaker_tf32(enabled: bool):
    """TF32 matmul and cuDNN convolutions for the WeSpeaker trunk only; restored after.

    Never pyannote-wide or global: TF32 segmentation changed pooling masks
    (minimum cosine 0.8977) and global TF32 changed 33/244 transcripts on the
    dev-L4 replay. WeSpeaker alone kept minimum cosine 0.99998 over 12,246 rows.
    The chain's single model-owning thread makes the process-wide flags scoped.
    """
    if not enabled:
        yield
        return
    matmul, cudnn = torch.backends.cuda.matmul, torch.backends.cudnn
    previous = (matmul.allow_tf32, cudnn.allow_tf32)
    matmul.allow_tf32 = cudnn.allow_tf32 = True
    try:
        yield
    finally:
        matmul.allow_tf32, cudnn.allow_tf32 = previous


def _trunk_forward(embedding, pulled, *, tf32: bool):
    """(rows, speakers, dimension) pooled embeddings of (waveform, masks) rows."""
    model = embedding.model_
    waveforms = torch.vstack([waveform[None] for waveform, _ in pulled])
    masks = torch.from_numpy(np.stack([mask for _, mask in pulled]))
    with torch.inference_mode(), warnings.catch_warnings(), wespeaker_tf32(tf32):
        warnings.simplefilter('ignore')
        # The trunk depends only on the waveform; pool it once per
        # local speaker exactly as the per-pair forward does.
        frames = model.forward_frames(waveforms.to(embedding.device))
        pooled = model.forward_embedding(frames, weights=masks.to(embedding.device))
    return pooled.cpu().numpy()


def shared_trunk_embeddings(diarizer, files, binarized_list, *, exclude_overlap=None, tf32=False):
    """(chunks, speakers, dimension) embeddings per file, one trunk forward per chunk."""
    embedding = diarizer._embedding
    if exclude_overlap is None:
        exclude_overlap = diarizer.embedding_exclude_overlap
    rows = [trunk_embedding_rows(diarizer, f, b, exclude_overlap) for f, b in zip(files, binarized_list)]
    counts = [b.data.shape[0] for b in binarized_list]
    outputs = [[] for _ in rows]
    for batch in packed_batches(counts, int(diarizer.embedding_batch_size)):
        # packed_batches visits owners and their rows strictly in order.
        pulled = [next(rows[owner]) for owner, _ in batch]
        pooled = _trunk_forward(embedding, pulled, tf32=tf32)
        for row, (owner, _) in enumerate(batch):
            outputs[owner].append(pooled[row])
    return [np.stack(rows_out) for rows_out in outputs]


class SingleSpeakerEmbeddings(np.ndarray):
    """Marker from the two-anchor bypass: every row is the anchors' mean, not a per-chunk embedding.

    Only ``SingleSpeakerClustering`` may consume it; it assigns one cluster and
    never hands these placeholder rows to VBx (that prototype failed 13 units).
    """


def single_speaker_anchors(binarized) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """(chunk, local speaker) of the first and last active chunk, if the unit qualifies.

    Qualifies with more than two active chunks and at most one active local
    speaker in every chunk; a chunk is active when any frame of any speaker is.
    """
    active = np.nan_to_num(np.asarray(binarized.data, dtype=np.float64)).sum(axis=1) > 0
    chunks = np.flatnonzero(active.any(axis=1))
    if len(chunks) <= 2 or int(active.sum(axis=1).max()) != 1:
        return None
    first, last = int(chunks[0]), int(chunks[-1])
    return (first, int(np.flatnonzero(active[first])[0])), (last, int(np.flatnonzero(active[last])[0]))


def anchor_bypass_embeddings(diarizer, file, binarized, exclude_overlap, *, tf32: bool):
    """Marker embeddings when the unit's two anchors agree on one speaker, else None."""
    anchors = single_speaker_anchors(binarized)
    if anchors is None:
        return None
    (first, first_speaker), (last, last_speaker) = anchors
    rows = list(trunk_embedding_rows(diarizer, file, binarized, exclude_overlap, only=(first, last)))
    pooled = _trunk_forward(diarizer._embedding, rows, tf32=tf32)
    a, b = pooled[0, first_speaker].astype(np.float64), pooled[1, last_speaker].astype(np.float64)
    norms = float(np.linalg.norm(a) * np.linalg.norm(b))
    cosine = float(np.dot(a, b) / norms) if norms > 0 else float('nan')
    if not (math.isfinite(cosine) and cosine >= SINGLE_SPEAKER_ANCHOR_COSINE):
        SINGLE_SPEAKER_ANCHORS.labels(outcome='rejected').inc()
        return None
    SINGLE_SPEAKER_ANCHORS.labels(outcome='bypassed').inc()
    chunks, _, speakers = binarized.data.shape
    centroid = ((a + b) / 2).astype(pooled.dtype)
    return np.broadcast_to(centroid, (chunks, speakers, centroid.shape[0])).view(SingleSpeakerEmbeddings)


class SingleSpeakerClustering:
    """pyannote's clustering, except a ``SingleSpeakerEmbeddings`` unit gets one cluster.

    Same return contract as VBxClustering's own fewer-than-two-embeddings case:
    hard clusters all zero (apply then marks inactive speakers -2, keeping the
    segmented activity), unit soft scores, and one centroid.
    """

    def __init__(self, clustering):
        self.__dict__['clustering'] = clustering

    def __call__(self, *args, embeddings, **kwargs):
        if isinstance(embeddings, SingleSpeakerEmbeddings):
            chunks, speakers, _ = embeddings.shape
            centroid = np.asarray(embeddings[0, 0])[None]
            return np.zeros((chunks, speakers), dtype=np.int8), np.ones((chunks, speakers, 1)), centroid
        return self.__dict__['clustering'](*args, embeddings=embeddings, **kwargs)

    def __getattr__(self, name):
        return getattr(self.__dict__['clustering'], name)


def install_shared_trunk(diarizer, *, fastpath: bool = False) -> bool:
    """Serial chain: one trunk forward per chunk of one unit, pooled per local speaker.

    Rows never pack across units, so a unit's embeddings do not depend on the
    flight it shares. An unsupported layout or pyannote release keeps the stock
    per-(chunk, speaker) forward; a CUDA out-of-memory error or any non-fatal
    failure recomputes that call with it. Other fatal CUDA errors propagate to
    the chain's quarantine.

    ``fastpath`` (BATCH_PIPELINE_KERNEL_FASTPATH_ENABLED) runs the trunk in
    TF32 and installs the two-anchor single-speaker bypass. The per-pair
    fallback stays FP32 and stock.
    """
    if not _shared_trunk_supported(diarizer):
        logger.warning('event=batch_shared_trunk outcome=disabled reason=unsupported')
        return False
    original = diarizer.get_embeddings
    if fastpath:
        # Same bookkeeping bypass as get_embeddings: pyannote keeps the real
        # clustering registered; only apply's attribute read sees the wrapper.
        object.__setattr__(diarizer, 'clustering', SingleSpeakerClustering(diarizer.clustering))

    def get_embeddings(file, binary_segmentations, exclude_overlap=False, hook=None):
        # The chain passes pyannote's no-op progress hook; the shared trunk does not call it per pair.
        if isinstance(file, Mapping):
            try:
                if fastpath:
                    single = anchor_bypass_embeddings(diarizer, file, binary_segmentations, exclude_overlap, tf32=True)
                    if single is not None:
                        return single
                embeddings = shared_trunk_embeddings(
                    diarizer, [file], [binary_segmentations], exclude_overlap=exclude_overlap, tf32=fastpath
                )
                return embeddings[0]
            except Exception as exc:
                out_of_memory = is_out_of_memory(exc)
                if not out_of_memory and is_fatal_cuda_error(exc):
                    raise
                if out_of_memory and torch.cuda.is_available():
                    torch.cuda.empty_cache()
                logger.warning(
                    'event=batch_shared_trunk_fallback reason=%s exception_type=%s',
                    'out_of_memory' if out_of_memory else 'error',
                    type(exc).__name__,
                )
        return original(file, binary_segmentations, exclude_overlap=exclude_overlap, hook=hook)

    # Same bookkeeping bypass as FlightPyannote's feature hooks.
    object.__setattr__(diarizer, 'get_embeddings', get_embeddings)
    logger.info('event=batch_shared_trunk outcome=enabled kernel_fastpath=%s', fastpath)
    return True


class VadSegmentationReuse:
    """Serial chain: diarize a full unit on the raw scores its own VAD pass computed.

    The serial chain runs the shared community-1 segmentation model twice on a
    full-unit diarization: once inside VAD, once inside ``get_segmentations``.
    Both Inference objects slide the same model over the same waveform with the
    same chunking and forward batch (``unsupported_reason`` proves it), and the
    VAD keeps the raw multilabel scores until its ``pre_aggregation_hook``. So
    those scores are exactly what the diarizer's skip-aggregation inference
    returns; this hands them over instead of running the forwards again.

    Scores are keyed by the identity of the live waveform array the VAD saw
    (held weakly, dropped when the array is freed), so a speech-only compacted
    waveform, a different unit or another flight never matches and runs
    pyannote's own segmentation. Nothing is shared across units.
    ``BATCH_PIPELINE_VAD_SEGMENTATION_REUSE_ENABLED=false`` restores the second
    forward.
    """

    def __init__(self, diarizer, vad):
        self.inference = diarizer._segmentation
        self.counts = {'reused': 0, 'shape_mismatch': 0}
        self._local = threading.local()
        # Reentrant: a weakref callback may run on this thread under the lock.
        self._lock = threading.RLock()
        self._scores: dict[int, tuple[Any, Any]] = {}
        vad_inference = vad._segmentation
        aggregate_hook = vad_inference.pre_aggregation_hook
        original = diarizer.get_segmentations

        def pre_aggregation_hook(scores):
            self._capture(scores)
            return aggregate_hook(scores)

        def get_segmentations(file, hook=None):
            cached = file.get(VAD_SEGMENTATION_KEY) if isinstance(file, Mapping) else None
            return cached if cached is not None else original(file, hook=hook)

        vad_inference.pre_aggregation_hook = pre_aggregation_hook
        # Same bypass as the shared-trunk hooks; pyannote's own call otherwise.
        object.__setattr__(diarizer, 'get_segmentations', get_segmentations)

    @classmethod
    def install(cls, diarizer, vad):
        reason = 'runtime_unavailable' if SlidingWindowFeature is None else unsupported_reason(diarizer, vad)
        if reason is not None:
            logger.warning('event=batch_vad_segmentation_reuse outcome=disabled reason=%s', reason)
            return None
        logger.info('event=batch_vad_segmentation_reuse outcome=enabled')
        return cls(diarizer, vad)

    @contextmanager
    def capturing(self, samples):
        """Record the raw scores of the VAD call made on ``samples``."""
        self._local.samples = samples
        try:
            yield
        finally:
            self._local.samples = None

    def _capture(self, scores):
        samples = getattr(self._local, 'samples', None)
        if samples is None:
            return
        key = id(samples)

        def dropped(ref):
            with self._lock:
                if self._scores.get(key, (None,))[0] is ref:
                    del self._scores[key]

        try:
            ref = weakref.ref(samples, dropped)
        except TypeError:
            return  # Not weakly referenceable: diarization segments it itself.
        with self._lock:
            self._scores[key] = (ref, scores)

    def forget(self, samples):
        """Drop the scores of a unit that will not be diarized (VAD silence)."""
        with self._lock:
            self._scores.pop(id(samples), None)

    def _expected_chunks(self, num_samples):
        """Inference.slide's chunk count: complete chunks plus a padded last one."""
        window_size = self.inference.model.audio.get_num_samples(self.inference.duration)
        step_size = round(self.inference.step * SAMPLE_RATE)
        complete = (num_samples - window_size) // step_size + 1 if num_samples >= window_size else 0
        has_last_chunk = (num_samples < window_size) or (num_samples - window_size) % step_size > 0
        return complete + int(has_last_chunk)

    def take(self, samples):
        """The unit's VAD scores as get_segmentations returns them, or None."""
        with self._lock:
            entry = self._scores.pop(id(samples), None)
        if entry is None or entry[0]() is not samples:
            return None
        scores = entry[1]
        if scores.ndim != 3 or scores.shape[0] != self._expected_chunks(len(samples)):
            self.counts['shape_mismatch'] += 1
            logger.warning('event=batch_vad_segmentation_reuse outcome=fallback reason=shape_mismatch')
            return None
        self.counts['reused'] += 1
        frames = SlidingWindow(start=0.0, duration=self.inference.duration, step=self.inference.step)
        return SlidingWindowFeature(scores, frames)


class FlightPyannote:
    """Packed VAD/diarization features for one process-owned pyannote pair."""

    def __init__(self, diarizer, vad, *, budget_seconds: float, convert: Callable = diarization_payload):
        self.diarizer, self.vad = diarizer, vad
        self.segmentation, self.vad_segmentation = diarizer._segmentation, vad._segmentation
        self.budget_seconds = float(budget_seconds)
        self.convert = convert
        self.shared_trunk = _shared_trunk_supported(diarizer)
        self.counts = {'packed_items': 0, 'serial_items': 0, 'oom_fallbacks': 0, 'error_fallbacks': 0}
        self._install_feature_hooks()

    @classmethod
    def create(cls, diarizer, vad, *, budget_seconds: float):
        reason = unsupported_reason(diarizer, vad)
        if reason is not None:
            logger.warning('event=batch_flight_models outcome=disabled reason=%s', reason)
            return None
        flight = cls(diarizer, vad, budget_seconds=budget_seconds)
        logger.info(
            'event=batch_flight_models outcome=enabled budget_seconds=%.0f shared_trunk=%s',
            flight.budget_seconds,
            flight.shared_trunk,
        )
        return flight

    def _install_feature_hooks(self):
        original_segmentations = self.diarizer.get_segmentations
        original_embeddings = self.diarizer.get_embeddings

        def get_segmentations(file, hook=None):
            cached = file.get(SEGMENTATION_KEY) if isinstance(file, Mapping) else None
            return cached if cached is not None else original_segmentations(file, hook=hook)

        def get_embeddings(file, binary_segmentations, exclude_overlap=False, hook=None):
            cached = file.get(EMBEDDINGS_KEY) if isinstance(file, Mapping) else None
            if cached is None:
                # Uncached calls (e.g. speech-only compacted waveforms) still
                # get the shared trunk for this one file.
                return self._shared_or_serial(
                    original_embeddings, file, binary_segmentations, exclude_overlap=exclude_overlap, hook=hook
                )
            chunks, _, speakers = binary_segmentations.data.shape
            if cached.shape[:2] != (chunks, speakers):
                # Never cluster mismatched rows: recompute serially instead.
                logger.warning('event=batch_flight_fallback stage=embedding reason=shape_mismatch')
                return original_embeddings(file, binary_segmentations, exclude_overlap=exclude_overlap, hook=hook)
            return cached

        # Bypass pyannote's attribute bookkeeping: these are plain callables
        # that preserve the original behavior whenever no feature is supplied.
        object.__setattr__(self.diarizer, 'get_segmentations', get_segmentations)
        object.__setattr__(self.diarizer, 'get_embeddings', get_embeddings)

    def _shared_or_serial(self, original, file, binarized, *, exclude_overlap, hook):
        if self.shared_trunk and isinstance(file, Mapping):
            try:
                return self.embed_group([file], [binarized], exclude_overlap=exclude_overlap)[0]
            except Exception as exc:
                if not self._recoverable(exc, 'embedding'):
                    raise
        return original(file, binarized, exclude_overlap=exclude_overlap, hook=hook)

    # ---- segmentation -------------------------------------------------

    def _waveform(self, samples):
        file = {'waveform': torch.from_numpy(np.asarray(samples, dtype=np.float32)).unsqueeze(0)}
        file['sample_rate'] = SAMPLE_RATE
        return self.segmentation.model.audio(file)

    def _chunks(self, samples):
        """Exactly Inference.slide's complete chunks plus zero-padded last chunk."""
        inference = self.segmentation
        waveform, sample_rate = self._waveform(samples)
        if sample_rate != SAMPLE_RATE:
            raise ValueError('segmentation resampled the canonical waveform')
        window_size = inference.model.audio.get_num_samples(inference.duration)
        step_size = round(inference.step * sample_rate)
        _, num_samples = waveform.shape
        chunks = []
        if num_samples >= window_size:
            unfolded = waveform.unfold(1, window_size, step_size).permute(1, 0, 2)
            chunks = list(unfolded)
        has_last_chunk = (num_samples < window_size) or (num_samples - window_size) % step_size > 0
        if has_last_chunk:
            last = waveform[:, len(chunks) * step_size :]
            chunks.append(functional.pad(last, (0, window_size - last.shape[1])))
        return chunks, num_samples, has_last_chunk

    def _segment_group(self, samples_list):
        inference = self.segmentation
        fix_reproducibility(inference.device)
        prepared = [self._chunks(samples) for samples in samples_list]
        outputs = [[] for _ in prepared]
        for batch in packed_batches([len(chunks) for chunks, _, _ in prepared], inference.batch_size):
            stacked = torch.stack([prepared[owner][0][local] for owner, local in batch])
            scores = inference.infer(stacked)
            for row, (owner, _) in enumerate(batch):
                outputs[owner].append(scores[row])
        frames = SlidingWindow(start=0.0, duration=inference.duration, step=inference.step)
        return [
            FlightFeatures(SlidingWindowFeature(np.stack(rows), frames), num_samples, has_last_chunk)
            for rows, (_, num_samples, has_last_chunk) in zip(outputs, prepared)
        ]

    def segment(self, samples_list: Sequence) -> list:
        """Raw segmentation per unit, or None where the serial VAD must run."""
        result: list = [None] * len(samples_list)
        groups, serial = flight_groups([len(s) / SAMPLE_RATE for s in samples_list], self.budget_seconds)
        self.counts['serial_items'] += len(serial)
        for group in groups:
            try:
                features = self._segment_group([samples_list[i] for i in group])
            except Exception as exc:
                if not self._recoverable(exc, 'segmentation'):
                    raise
                continue
            for index, feature in zip(group, features):
                result[index] = feature
            self.counts['packed_items'] += len(group)
        return result

    def vad_spans(self, samples, features: FlightFeatures):
        """VoiceActivityDetection.apply's aggregation/binarization on shared scores."""
        inference = self.vad_segmentation
        scores = inference.pre_aggregation_hook(features.segmentation.data)
        aggregated = inference.aggregate(
            SlidingWindowFeature(scores, SlidingWindow(start=0.0, duration=inference.duration, step=inference.step)),
            inference.model.receptive_field,
            warm_up=inference.warm_up,
            hamming=True,
            missing=0.0,
        )
        if features.has_last_chunk:
            aggregated.data = aggregated.crop(Segment(0.0, features.num_samples / SAMPLE_RATE), mode='loose')
        speech = self.vad._binarize(aggregated)
        return crop_model_vad_spans(
            [(float(t.start), float(t.end)) for t in speech.get_timeline().support()], len(samples) / SAMPLE_RATE
        )

    # ---- embeddings ---------------------------------------------------

    def embed_group(self, files, binarized_list, *, exclude_overlap=None):
        return leaf_timings.call(
            'flight_embedding', self._embed_group, files, binarized_list, exclude_overlap=exclude_overlap
        )

    def _embed_group(self, files, binarized_list, *, exclude_overlap=None):
        return shared_trunk_embeddings(self.diarizer, files, binarized_list, exclude_overlap=exclude_overlap)

    def speaking(self, segmentation) -> bool:
        count = self.diarizer.speaker_count(segmentation, self.segmentation.model.receptive_field, warm_up=(0.0, 0.0))
        return bool(np.nanmax(count.data) > 0)

    def diarize_many(self, entries: Sequence[tuple[Any, FlightFeatures | None]]) -> list:
        """Per-unit diarization dict or exception, never pooling speakers across units."""
        files, segmentations = [], []
        for samples, features in entries:
            file = {'waveform': torch.from_numpy(np.asarray(samples, dtype=np.float32)).unsqueeze(0)}
            file['sample_rate'] = SAMPLE_RATE
            segmentation = features.segmentation if features is not None else None
            if segmentation is not None:
                file[SEGMENTATION_KEY] = segmentation
            files.append(file)
            segmentations.append(segmentation)
        if self.shared_trunk:
            seconds = [len(samples) / SAMPLE_RATE for samples, _ in entries]
            groups, _ = flight_groups(seconds, self.budget_seconds)
            for group in groups:
                eligible = [i for i in group if segmentations[i] is not None and self.speaking(segmentations[i])]
                if not eligible:
                    continue
                try:
                    embeddings = self.embed_group([files[i] for i in eligible], [segmentations[i] for i in eligible])
                except Exception as exc:
                    if not self._recoverable(exc, 'embedding'):
                        raise
                    for i in group:
                        # Fully serial pyannote for the affected units.
                        files[i].pop(SEGMENTATION_KEY, None)
                    continue
                for i, value in zip(eligible, embeddings):
                    files[i][EMBEDDINGS_KEY] = value
        results = []
        for file in files:
            try:
                with torch.inference_mode():
                    results.append(self.convert(self.diarizer(file)))
            except Exception as exc:
                if is_fatal_cuda_error(exc):
                    raise  # The serial pyannote call: unchanged quarantine.
                results.append(exc)
        return results

    def _recoverable(self, exc, stage) -> bool:
        if is_out_of_memory(exc):
            self.counts['oom_fallbacks'] += 1
            if torch is not None and torch.cuda.is_available():
                torch.cuda.empty_cache()
            logger.warning('event=batch_flight_fallback stage=%s reason=out_of_memory', stage)
            return True
        if is_fatal_cuda_error(exc):
            return False
        self.counts['error_fallbacks'] += 1
        logger.warning('event=batch_flight_fallback stage=%s reason=error exception_type=%s', stage, type(exc).__name__)
        return True
