"""Local model adapters. Models are explicitly constructed once at worker startup.

Do not import the existing Parakeet GPUWorker here: it owns a second GPU thread
and loads unrelated embedding models. This chain is the sole model owner.
"""

from collections import OrderedDict
import io
from copy import deepcopy
from contextlib import nullcontext
from typing import TypeGuard
import math
import wave
from typing import Any, Callable
from collections.abc import Sequence
import logging
import numpy as np
from prometheus_client import Counter

try:
    import torch  # type: ignore[reportMissingImports]  # Optional GPU runtime dependency, absent in backend venv
except ImportError:
    torch = None

try:
    from omegaconf import OmegaConf, open_dict  # type: ignore[reportMissingImports]  # Optional GPU runtime dependency
except ImportError:
    OmegaConf = None
    open_dict = None

from config.batch_pipeline_providers import phrase_canary_expired, provider_config
from config.batch_pipeline_empty_asr import safety_net_enabled
from utils.batch_pipeline.word_validation import validate_words
from diarizer import asr_spend
from diarizer import batch_pipeline_phrase_boost as phrase_boost
from diarizer.batch_pipeline import (
    PipelineWorker,
    SAMPLE_RATE,
    bounded_window_words,
    crop_model_vad_spans,
    is_fatal_cuda_error,
    padded_retry_fits,
    padded_retry_seconds,
)
from diarizer.batch_pipeline_context import capture_stream
from diarizer.batch_pipeline_flight import (
    VAD_SEGMENTATION_KEY,
    VadSegmentationReuse,
    diarization_payload,
    install_shared_trunk,
)
from utils.batch_pipeline.audio import INTAKE_CONTEXT_VERSION, mask_pcm, read_context
from utils.batch_pipeline import leaf_timings
from utils.batch_pipeline.compute_client import set_vocabulary_sink
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# NeMo label-looping CUDA graph modes; both replay the eager algorithm exactly.
# "no_graphs" is NeMo's stateful test path and never a production mode.
_GRAPH_MODES = frozenset({'full_graph', 'no_while_loops'})

# Kernel fast path (SCA-5987): size the TDT label-looping graph state once for
# the largest primary ASR call. 900 projected steps (80 ms each, 72 s) cover a
# 30 s window with 2 s context on each side and short padded retries; a longer
# call still grows the graph exactly as stock NeMo does. Dev-L4 replay: 19
# post-warmup recaptures became 0, same words on 244/244 units.
TDT_RESERVED_STEPS = 900

TDT_GRAPH_CAPTURES = Counter(
    'omi_batch_asr_tdt_graph_captures_total',
    'TDT CUDA graph captures under the kernel fast path: reserved is the one startup-shaped capture per '
    'process (again after a phrase-boost reallocation), grown is a call larger than the reservation',
    ['shape'],
    registry=None,
)
COLLECTORS = (TDT_GRAPH_CAPTURES,)


def pin_parakeet_decoding(model, *, cuda_graphs, phrase_boosting=False):
    """Persist the chosen decoding mode across NeMo's first timestamp initialization.

    A one-shot toggle is insufficient: transcribe(timestamps=True) rebuilds
    decoding from cfg. Set every option before that reconstruction. Both modes
    run batched label-looping greedy TDT (arXiv 2406.06220); graphs only remove
    per-step kernel launches. NeMo recaptures only when a call exceeds the
    captured batch or frame count, so varying window counts replay one graph.

    phrase_boosting builds this one decoder with per-stream biasing. It replaces
    the plain decoder, never sits beside it: two graph computers on one model
    fail replay with an illegal memory access (NeMo 2.7.1).
    """
    config = deepcopy(model.cfg.decoding)
    # Some checkpoints use a structured DictConfig with initially absent fields.
    # Unlock only the copied decoding config; leave the live model config alone
    # until NeMo installs the complete strategy in one operation.
    editing = (
        open_dict(config)
        if OmegaConf is not None and open_dict is not None and OmegaConf.is_config(config)
        else nullcontext()
    )
    with editing:
        config.strategy = 'greedy_batch'
        config.compute_timestamps = True
        config.greedy.use_cuda_graph_decoder = cuda_graphs
        # NeMo 2.7.1's greedy config defaults this to False. Always set it: a
        # plain re-pin copies the live config, which may hold a boosted pin.
        config.greedy.enable_per_stream_biasing = phrase_boosting
    model.change_decoding_strategy(config, verbose=False)
    if not cuda_graphs:
        model.decoding.decoding.disable_cuda_graphs()
    assert_decoding_mode(model, cuda_graphs)


def assert_decoding_mode(model, cuda_graphs):
    # Only GreedyBatchedTDTInfer owns a label-looping computer.
    computer = getattr(model.decoding.decoding, 'decoding_computer', None)
    if computer is None:
        raise RuntimeError('worker CUDA graph policy violated; restart required')
    mode = getattr(computer.cuda_graphs_mode, 'value', computer.cuda_graphs_mode)
    if cuda_graphs:
        actual = computer.allow_cuda_graphs is True and mode in _GRAPH_MODES
    else:
        actual = computer.allow_cuda_graphs is False and mode is None and computer.full_graph is None
    if not actual:
        raise RuntimeError('worker CUDA graph policy violated; restart required')


def reserve_tdt_graph(model, *, rows: int, steps: int = TDT_RESERVED_STEPS) -> bool:
    """Capture the TDT graph state at least ``rows`` x ``steps`` instead of each call's own shape.

    NeMo 2.7.1 re-captures whenever a call has more rows or projected time steps
    than the captured state, so a fresh worker recaptured 19 times as window
    counts and lengths grew. This keeps real lengths (rows past the batch get
    length 0) and dynamic encoder shapes; only the persistent decoder buffers
    are sized up, which the dev-L4 replay measured at no peak-memory increase.
    Install after pinning (and after phrase boosting reserves its multi-model),
    before the first transcription. An unknown decoder layout keeps stock capture.
    """
    try:
        computer = model.decoding.decoding.decoding_computer
        original = computer._graph_reinitialize
    except AttributeError:
        logger.warning('event=batch_asr_tdt_reserve outcome=disabled reason=unsupported')
        return False
    if not callable(original):
        logger.warning('event=batch_asr_tdt_reserve outcome=disabled reason=unsupported')
        return False

    def reserved(encoder_output_projected, *args, **kwargs):
        batch, time, dim = encoder_output_projected.shape
        grown = batch > rows or time > steps
        TDT_GRAPH_CAPTURES.labels(shape='grown' if grown else 'reserved').inc()
        if batch < rows or time < steps:
            # Contents are never read: NeMo copies each call's encoder output in.
            encoder_output_projected = encoder_output_projected.new_zeros(max(batch, rows), max(time, steps), dim)
        return original(encoder_output_projected, *args, **kwargs)

    # Through the phrase-boost proxy this lands on the real computer, whose own
    # cuda_graphs_impl calls it.
    computer._graph_reinitialize = reserved
    logger.info('event=batch_asr_tdt_reserve outcome=enabled rows=%d steps=%d', rows, steps)
    return True


class ParakeetWords:
    def __init__(self, model, *, cuda_graphs=None, boost=None, ids_tensor=None):
        self.model = model
        # None skips the assertion (unpinned fakes); a bool is the pinned mode.
        self.cuda_graphs = cuda_graphs
        # (PhraseBoost, BiasingIdsProxy) from phrase_boost.install, or None: plain decoding.
        self.boost = boost
        self._ids_tensor = ids_tensor or self._device_ids
        # Fed by the compute client's authorize responses; None without phrase boosting.
        self.vocabularies = phrase_boost.OwnerVocabularies(self.prepare_vocabulary) if boost is not None else None

    def vocabulary_of(self, owner_id: str) -> phrase_boost.Vocabulary | None:
        """The owner's latest vocabulary from /authorize-compute; None without phrase boosting."""
        return self.vocabularies.of(owner_id) if self.vocabularies is not None else None

    def prepare_vocabulary(self, vocabulary: phrase_boost.Vocabulary | None) -> bool:
        """Build one owner's boosting tree off the GPU thread; a no-op without phrase boosting."""
        return self.boost is not None and self.boost[0].prepare(vocabulary)

    def transcribe_batch(
        self, samples, biasing: Sequence[phrase_boost.Vocabulary | None] | None = None, *, before_launch=None
    ):
        """biasing: one vocabulary (or None) per sample. Ignored without phrase boosting.

        before_launch (SCA-5987 PR B) runs after spend setup and boost binding, as the last
        statement before the model call; it raises to refuse the launch with no spend record.
        """
        if self.cuda_graphs is not None:
            assert_decoding_mode(self.model, self.cuda_graphs)
        ids = self._biasing_ids(samples, biasing)
        bound = self.boost[1].bound(ids) if self.boost is not None else nullcontext()
        # NeMo accepts float32 16kHz arrays: no file write, read or second decode.
        audio_seconds = sum(len(row) for row in samples) / SAMPLE_RATE
        with asr_spend.measure(torch, self.model, len(samples), audio_seconds=audio_seconds) as outcomes, bound:
            if before_launch is not None:
                before_launch()
            hypotheses = self.model.transcribe(
                samples,
                batch_size=len(samples),
                timestamps=True,
                return_hypotheses=True,
                num_workers=0,
                verbose=False,
            )
        if self.cuda_graphs is not None:
            assert_decoding_mode(self.model, self.cuda_graphs)
        result = []
        for hypothesis in hypotheses:
            entries = hypothesis.timestamp.get('word', [])
            words = [{'word': w['word'], 'timestamp': [float(w['start']), float(w['end'])]} for w in entries]
            if hypothesis.text.strip() and not words and not safety_net_enabled():
                raise ValueError('Parakeet returned text without word clocks')
            result.append(words)
        if outcomes is not None:
            outcomes.extend('words' if words else 'empty' for words in result)
        return result

    def _device_ids(self, ids):
        if torch is None:
            raise RuntimeError('phrase boosting requires the torch runtime')
        return torch.tensor(ids, dtype=torch.long, device=self.model.device)

    def _biasing_ids(self, samples, biasing):
        """With phrase boosting, a fresh row-aligned id vector on every call (-1 rows unboosted)."""
        if self.boost is None:
            return None
        boost, proxy = self.boost
        if self.model.decoding.decoding.decoding_computer is not proxy:
            # A decoding rebuild dropped the proxy and the reserved multi-model.
            raise RuntimeError(phrase_boost.POLICY_VIOLATED)
        if phrase_canary_expired():
            biasing = None  # The cache can still hold entries after admission shuts.
        if biasing is not None and len(biasing) != len(samples):
            logger.warning('event=batch_asr_phrase_boost_cardinality samples=%d biasing=%d', len(samples), len(biasing))
            biasing = None
        return self._ids_tensor(boost.ids(biasing if biasing is not None else [None] * len(samples)))

    def recover_empty(self, samples, max_padded_seconds, *, before_dispatch=None, after_dispatch=None):
        """One full-capture, single-item retry with synthetic silence at both edges.

        TDT can emit all blanks for a fragment starting mid-utterance. Retain
        all real samples, remove VAD cuts/core ownership, and change decoder
        context without changing model policy. Bound the extra GPU quantum to
        120s and the existing padded budget. Larger units remain held for the
        fenced legacy recovery path; never truncate them to fit the retry.
        """
        duration = len(samples) / SAMPLE_RATE
        left = 2 * SAMPLE_RATE
        right = max(2 * SAMPLE_RATE, 8 * SAMPLE_RATE - len(samples) - left)
        padded_seconds = padded_retry_seconds(samples)
        if not padded_retry_fits(samples, max_padded_seconds):
            # Never return an empty hypothesis for audio that exceeded the
            # padded recovery bound and was never submitted to the model.
            return None
        padded = np.pad(samples, (left, right))
        if before_dispatch is not None and not before_dispatch():
            return None  # Retain raw work without spending a provider-failure attempt.
        hypotheses = self.transcribe_batch([padded])
        if after_dispatch is not None:
            after_dispatch(padded_seconds)
        if len(hypotheses) != 1:
            raise ValueError('provider recovery result cardinality mismatch')
        words = validate_words(hypotheses[0], padded_seconds)
        result = []
        for word in words:
            start, end = [t - 2 for t in word['timestamp']]
            # Only the real capture owns words. Synthetic padding can never
            # establish speech; intersect edge-straddling clocks with capture.
            if 0 <= (start + end) / 2 < duration:
                result.append({**word, 'timestamp': [start, end]})
        return bounded_window_words(result, duration)


class PyannoteDiarizer:
    def __init__(self, model, *, timings_of: Callable[[], Any] | None = None, segmentation_reuse=None):
        self.model = model
        self.timings_of = timings_of or (lambda: None)
        self.segmentation_reuse = segmentation_reuse

    def __call__(self, samples):
        if torch is None:
            raise RuntimeError('pyannote adapter requires the GPU runtime with torch')
        file = {'waveform': torch.from_numpy(samples).unsqueeze(0), 'sample_rate': 16000}
        if self.segmentation_reuse is not None:
            # Full-unit diarization of the waveform VAD just scored: same forwards.
            scores = self.segmentation_reuse.take(samples)
            if scores is not None:
                file[VAD_SEGMENTATION_KEY] = scores
        with leaf_timings.active(self.timings_of()), leaf_timings.embedding_hook(self.model), torch.inference_mode():
            output = self.model(file)
        return diarization_payload(output)


class PyannoteVAD:
    def __init__(self, model, *, segmentation_reuse=None):
        self.model = model
        self.segmentation_reuse = segmentation_reuse

    def __call__(self, samples):
        if torch is None:
            raise RuntimeError('pyannote adapter requires the GPU runtime with torch')
        reuse = self.segmentation_reuse
        with reuse.capturing(samples) if reuse is not None else nullcontext(), torch.inference_mode():
            output = self.model({'waveform': torch.from_numpy(samples).unsqueeze(0), 'sample_rate': 16000})
        spans = crop_model_vad_spans(
            [(float(t.start), float(t.end)) for t in output.get_timeline().support()], len(samples) / 16000
        )
        if reuse is not None and not spans:
            reuse.forget(samples)  # Silence is never diarized.
        return spans


class StagedAudio:
    """Fetch+decode staged audio once, keeping each unit's capture-stream identity.

    The authenticated intake context frozen in the staged WAV names the source,
    device and lock the per-unit chunk identity was built from. Record-lane
    audio carries no intake context; its conversation is its stream.
    """

    MAX_PENDING = 256

    def __init__(self, fetch_audio, *, timings_of: Callable[[], Any] | None = None):
        self.fetch_audio = fetch_audio
        self.timings_of = timings_of or (lambda: None)
        # Keep the actual item alive with its context: object ids cannot be
        # reused, and a re-leased attempt cannot overwrite a draining attempt.
        self._streams: OrderedDict[int, tuple[Any, str | None]] = OrderedDict()
        self._languages: OrderedDict[int, tuple[Any, str | None]] = OrderedDict()

    def decode(self, item):
        with leaf_timings.active(self.timings_of()):
            body = self.fetch_audio(item)
            return self._decode(item, body)

    def _decode(self, item, body):
        try:
            context = read_context(body)
        except Exception:
            context = None
        self._streams[id(item)] = (item, capture_stream(item, context))
        self._languages[id(item)] = (
            item,
            getattr(item, 'session_language', None)
            or stt_language(
                context,
                duration_seconds=item.duration_seconds,
                expected_owner_id=item.owner_id,
                expected_segment_id=item.segment_id,
            ),
        )
        for pending in (self._streams, self._languages):
            while len(pending) > self.MAX_PENDING:
                pending.popitem(last=False)
        if not getattr(item, 'live_receipt_overlap_samples', ()):
            return leaf_timings.call('decode', decode_pcm16_wav, body)
        return leaf_timings.call('decode', decode_pcm16_wav, body, item.live_receipt_overlap_samples)

    def stream(self, item):
        stream = self._streams.pop(id(item), (None, None))[1]
        return ('shadow:' + stream) if item.shadow and stream else stream

    def language(self, item):
        """Intake's resolved STT language ('' unknown); None when intake did not record one."""
        return self._languages.pop(id(item), (None, None))[1]


MAX_SELF_LID_PROBE_SECONDS = 30.0
# Earlier intake persisted the language endpoint's millisecond-rounded duration.
SELF_LID_DURATION_TOLERANCE_SECONDS = 0.0005 + 1 / 16000 + 1e-9


def _finite_number(value: object) -> TypeGuard[int | float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _valid_self_lid_context(context, *, duration_seconds, expected_owner_id, expected_segment_id) -> bool:
    """Bind self-LID permission to the authenticated upload that produced the unit."""
    if (
        isinstance(context.get('version'), bool)
        or not isinstance(context.get('version'), int)
        or context.get('version') != INTAKE_CONTEXT_VERSION
        or not isinstance(expected_owner_id, str)
        or not expected_owner_id
        or context.get('owner_id') != expected_owner_id
        or not isinstance(expected_segment_id, str)
        or not expected_segment_id
        or context.get('segment_id') != expected_segment_id
        or not isinstance(context.get('source'), str)
        or not context['source'].strip()
        or any(not isinstance(context.get(key), str) or not context[key].strip() for key in ('job_id', 'content_id'))
        or not _finite_number(duration_seconds)
        or duration_seconds <= 0
    ):
        return False

    probe_seconds = context.get('stt_language_probe_seconds')
    if not _finite_number(probe_seconds) or not 0 < probe_seconds <= MAX_SELF_LID_PROBE_SECONDS:
        return False
    expected_probe_seconds = min(float(duration_seconds), MAX_SELF_LID_PROBE_SECONDS)
    return abs(probe_seconds - expected_probe_seconds) <= SELF_LID_DURATION_TOLERANCE_SECONDS


def stt_language(
    context,
    *,
    duration_seconds=None,
    expected_owner_id=None,
    expected_segment_id=None,
):
    if not isinstance(context, dict) or 'stt_language' not in context:
        return None
    value = context['stt_language']
    if not isinstance(value, str):
        return None
    from config.prerecorded_language import (
        MIN_AUDIO_LID_CONFIDENCE,
        audio_lid_confidence_floor,
        language_class,
        self_lid_confidence_floor,
    )

    evidence = context.get('stt_language_evidence')
    confidence = context.get('stt_language_confidence')
    classification = language_class(value)

    if evidence == 'self_lid':
        if (
            not 2 <= len(value) <= 8
            or not value.isascii()
            or value != value.lower()
            or not value.replace('-', '').isalpha()
            or any(not part for part in value.split('-'))
            or not _finite_number(duration_seconds)
            or not _valid_self_lid_context(
                context,
                duration_seconds=duration_seconds,
                expected_owner_id=expected_owner_id,
                expected_segment_id=expected_segment_id,
            )
            or not _finite_number(confidence)
            or not 0 <= confidence <= 1
        ):
            return None
        if classification == 'supported':
            minimum = self_lid_confidence_floor(min(float(duration_seconds), MAX_SELF_LID_PROBE_SECONDS))
            if minimum is None or confidence < minimum:
                return None
        # An authenticated unsupported top language remains unavailable to the
        # fixed Parakeet worker and is retained for its multilingual recovery.
        return value

    if classification == 'supported':
        # Older intake copied the app's primary language even in multilingual
        # mode. Such a hint is not proof that this audio is supported.
        minimum = audio_lid_confidence_floor(duration_seconds) if evidence == 'audio_lid' else MIN_AUDIO_LID_CONFIDENCE
        if (
            evidence not in ('declared', 'audio_lid')
            or not _finite_number(confidence)
            or not minimum <= confidence <= 1
        ):
            return None
    return value


def decode_pcm16_wav(body, overlap_samples=()):
    """Bounded canonical staging format; callers decrypt/fetch before this step."""
    with wave.open(io.BytesIO(body), 'rb') as handle:
        if (handle.getnchannels(), handle.getsampwidth(), handle.getframerate()) != (1, 2, 16000):
            raise ValueError('staging requires 16kHz mono PCM16 WAV')
        if not 0 < handle.getnframes() <= 7200 * 16000:
            raise ValueError('invalid staged audio length')
        raw = handle.readframes(handle.getnframes())
        if len(raw) != handle.getnframes() * 2:
            raise ValueError('truncated staged WAV')
    raw = mask_pcm(raw, overlap_samples)
    return np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768


def arm_parakeet_decoding(model, config):
    """Pin decoding; with phrase boosting, reserve and proxy its multi-model before any graph capture.

    Boosting fails open: if the biasing decoder cannot be armed, re-pin the plain
    decoder (nothing has been captured yet) and serve unboosted.
    """
    if config.parakeet_phrase_boosting:
        try:
            pin_parakeet_decoding(model, cuda_graphs=config.asr_cuda_graphs, phrase_boosting=True)
            return phrase_boost.install(model, cuda_graphs=config.asr_cuda_graphs)
        except Exception as exc:
            if is_fatal_cuda_error(exc):
                raise  # A poisoned CUDA context is never served; the chain quarantines it.
            logger.error('event=batch_asr_phrase_boost_unavailable exception_type=%s', type(exc).__name__)
            record_fallback(
                component='stt_prerecorded',
                from_mode='parakeet_phrase_boost',
                to_mode='parakeet_unboosted',
                reason='unavailable',
                outcome='degraded',
                log=logger,
            )
    pin_parakeet_decoding(model, cuda_graphs=config.asr_cuda_graphs)
    return None


def create_local_worker(
    *,
    fetch_audio,
    persist_result,
    vad_model,
    parakeet_model,
    pyannote_model,
    cohere_words=None,
    live_words=None,
    single_speaker=None,
    on_failure=None,
):
    """Compose once per GPU process after explicit model startup.

    fetch_audio/persist_result own decryption/encryption and durable references.
    Scheduler owns leases/heartbeats; invoke process_batch on its blocking worker
    lane. No API or vendor calls are introduced. Alternative providers must be
    explicitly registered in PipelineWorker, never silently mapped to Parakeet.
    """
    config = provider_config()
    if config.pool_kind != 'dedicated_batch':
        raise ValueError('local model chain requires the dedicated batch GPU pool')
    if config.words == 'cohere2':
        if cohere_words is None or parakeet_model is not None or config.parakeet_phrase_boosting:
            raise ValueError('Cohere requires a dedicated worker without Parakeet or phrase boosting')
        providers: dict[str, Any] = {'cohere2': cohere_words}
        recover_words = None
        set_vocabulary_sink(None)
    else:
        boost = arm_parakeet_decoding(parakeet_model, config)
        if config.kernel_fastpath and config.asr_cuda_graphs:
            # After phrase boosting reserved its multi-model, before any capture.
            reserve_tdt_graph(parakeet_model, rows=config.batch_size)
        words = ParakeetWords(parakeet_model, cuda_graphs=config.asr_cuda_graphs, boost=boost)
        # Only an armed decoder asks /authorize-compute for vocabularies (SCA-9157 PR 2);
        # off, the client sends no header and the server reads nothing.
        set_vocabulary_sink(words.vocabularies.offer if words.vocabularies is not None else None)
        providers = {'parakeet': words}
        recover_words = words.recover_empty
    if config.shared_embedding_trunk:
        install_shared_trunk(pyannote_model, fastpath=config.kernel_fastpath)
    reuse = VadSegmentationReuse.install(pyannote_model, vad_model) if config.vad_segmentation_reuse else None
    # Resolve dynamically: run_process binds its private registry after loading.
    staged = StagedAudio(fetch_audio, timings_of=lambda: worker.timings)

    def persist(item, payload):
        with leaf_timings.active(worker.timings):
            return persist_result(item, payload)

    worker = PipelineWorker(
        decode=staged.decode,
        vad=PyannoteVAD(vad_model, segmentation_reuse=reuse),
        words_providers=providers,
        recover_words=recover_words,
        diarizers={
            'pyannote': PyannoteDiarizer(pyannote_model, timings_of=lambda: worker.timings, segmentation_reuse=reuse)
        },
        persist=persist,
        config=config,
        live_words=live_words,
        single_speaker=single_speaker,
        on_failure=on_failure,
        stream_of=staged.stream,
        language_of=staged.language,
    )
    return worker
