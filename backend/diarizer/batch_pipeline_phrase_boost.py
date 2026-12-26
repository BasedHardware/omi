"""Per-owner GPU phrase boosting (GPU-PB) for the batch worker's Parakeet decoder.

Dev-L4 qualification on NeMo 2.7.1 (omi-knowledge-base 861c22d2,
projects/compute-cost/evidence/2026-12-14-parakeet-gpupb-dev-l4-qualification.md)
fixed the shape of this module. Each rule below is one of its findings:

1. One per-stream-biasing decoder per process, and ids injected through a thin
   proxy on ``decoding_computer``. ``partial_hypothesis`` biasing crashes TDT
   ``timestamps=True`` (``Hypothesis.merge_`` drops ``token_duration``) and
   fills NeMo's unbounded ``_BIASING_MODEL_CACHE``. A second (baseline) graph
   computer on the same model fails replay with an illegal memory access.
2. Reserve the multi-model for ``CAPACITY`` maximum-size trees before the first
   CUDA-graph capture. Buffers never shrink, so steady state never reallocates;
   any later reallocation is counted (it resets and recaptures the graphs).
3. At most ``CAPACITY`` (128) resident trees: the 129th live model reallocates
   ``model2*``. Evictions run only between batches, on the GPU thread.
4. Trees are built on the CPU (~17 ms for 100 phrases) by ``prepare`` on any
   thread; the GPU thread pays only ``add_model`` (<1 ms) and ``remove_model``.
5. Boosting never fails a transcription: a bad or oversized vocabulary leaves
   that owner unboosted (id -1, which the Triton kernel scores as zero).

Change note: docs/listen_pusher_pipeline/changes/2026-12-14-parakeet-per-owner-phrase-boosting.md
"""

from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
import logging
import queue
import random
import string
import threading
import time
from typing import Any

from prometheus_client import Counter, Gauge, Histogram

from utils.observability.fallback import record_fallback

try:
    from nemo.collections.asr.parts.context_biasing.biasing_multi_model import (  # type: ignore[reportMissingImports]  # Optional GPU runtime dependency
        GPUBiasingMultiModel,
    )
    from nemo.collections.asr.parts.context_biasing.boosting_graph_batched import (  # type: ignore[reportMissingImports]  # Optional GPU runtime dependency
        BoostingTreeModelConfig,
        GPUBoostingTreeModel,
    )
except ImportError:
    GPUBiasingMultiModel = None
    BoostingTreeModelConfig = None
    GPUBoostingTreeModel = None

logger = logging.getLogger(__name__)

# alpha 0.8: 0 distractor false positives, AMI-gold WER 22.59% -> 22.21%, natural
# target recall +7.4 pp. 1.5 brought distractor false positives and +0.6 pt WER.
ALPHA = 0.8
# NeMo 2.7.1 GPUBiasingMultiModel.INIT_NUM_MODELS; one more live model reallocates.
CAPACITY = 128
MAX_PHRASES = 100
MAX_PHRASE_CHARS = 64
UNBOOSTED = -1

LOOKUPS = Counter(
    'omi_batch_asr_phrase_boost_lookups_total',
    'Batch ASR windows by phrase-boost resolution (hit, miss, unboosted, failed)',
    ['outcome'],
    registry=None,
)
EVICTIONS = Counter(
    'omi_batch_asr_phrase_boost_evictions_total', 'Resident boosting trees evicted from the GPU LRU', registry=None
)
RESIDENT = Gauge(
    'omi_batch_asr_phrase_boost_resident_trees', 'Boosting trees resident in the GPU multi-model', registry=None
)
BUILD_SECONDS = Histogram(
    'omi_batch_asr_phrase_boost_build_seconds',
    'CPU boosting-tree build time; inline builds ran on the GPU thread because nothing prepared them',
    ['path'],
    buckets=(0.005, 0.01, 0.02, 0.05, 0.1, 0.25, 1.0),
    registry=None,
)
REALLOCATIONS = Counter(
    'omi_batch_asr_phrase_boost_reallocations_total',
    'Multi-model reallocations after startup reservation; each resets and recaptures CUDA graphs. Must stay 0',
    registry=None,
)
ACTIVE = Gauge(
    'omi_batch_asr_phrase_boost_active', '1 when this process decodes with per-owner phrase boosting', registry=None
)
OWNER_MISMATCHES = Counter(
    'omi_batch_asr_phrase_boost_owner_mismatches_total',
    'Owner cache entries rejected before passing a row to the decoder',
    registry=None,
)
COLLECTORS = (OWNER_MISMATCHES, LOOKUPS, EVICTIONS, RESIDENT, BUILD_SECONDS, REALLOCATIONS, ACTIVE)

Key = tuple[str, str]
# is_fatal_cuda_error matches this prefix: the chain quarantines and the pod restarts.
POLICY_VIOLATED = 'worker CUDA graph policy violated: phrase boost decoder state unusable; restart required'


@dataclass(frozen=True)
class Vocabulary:
    """One owner's boosting vocabulary. ``vocab_hash`` names the content; a change makes a new key."""

    owner_id: str
    vocab_hash: str
    phrases: tuple[str, ...]

    @property
    def key(self) -> Key:
        return (self.owner_id, self.vocab_hash)


def sanitize(phrases: Iterable[Any]) -> tuple[str, ...]:
    """Strings only, whitespace collapsed, at most MAX_PHRASE_CHARS, deduplicated in order, at most MAX_PHRASES."""
    out: dict[str, None] = {}
    for phrase in phrases:
        if not isinstance(phrase, str):
            continue
        cleaned = ' '.join(phrase.split())
        if not cleaned or len(cleaned) > MAX_PHRASE_CHARS:
            continue
        out.setdefault(cleaned, None)
        if len(out) == MAX_PHRASES:
            break
    return tuple(out)


def reservation_phrases() -> list[str]:
    """MAX_PHRASES distinct maximum-length nonsense phrases: about as large as a sanitized tree can get.

    Random letters tokenize into near-single-character pieces and share almost
    no prefixes, so a real vocabulary of names and terms (440 states for 100
    phrases on dev L4) is far smaller. ``PhraseBoost`` refuses any tree larger
    than this one, so the reservation always holds CAPACITY admitted trees.
    """
    rng = random.Random(20261214)
    letters = string.ascii_lowercase
    phrases = []
    while len(phrases) < MAX_PHRASES:
        words = []
        while sum(len(w) + 1 for w in words) < MAX_PHRASE_CHARS:
            words.append(''.join(rng.choice(letters) for _ in range(rng.randint(3, 9))))
        phrase = ' '.join(words)[:MAX_PHRASE_CHARS].strip()
        if phrase not in phrases:
            phrases.append(phrase)
    return phrases


def nemo_tree_factory(tokenizer) -> Callable[[Sequence[str]], Any]:
    config_type, tree_type = BoostingTreeModelConfig, GPUBoostingTreeModel
    if config_type is None or tree_type is None:
        raise RuntimeError('phrase boosting requires the NeMo runtime')

    def build(phrases: Sequence[str]):
        # Built on the CPU in float32; add_model copies it into the multi-model.
        return tree_type.from_config(config_type(key_phrases_list=list(phrases)), tokenizer=tokenizer)

    return build


class BiasingIdsProxy:
    """Stands in for NeMo's label-looping computer and supplies ``multi_biasing_ids`` for one call.

    Everything else (graph mode, state, flags) reads through to the computer, so
    ``assert_decoding_mode`` still checks the real one.
    """

    def __init__(self, computer):
        self.__dict__['computer'] = computer
        self.__dict__['ids'] = None

    def __call__(self, *args, multi_biasing_ids=None, **kwargs):
        ids = self.__dict__['ids']
        return self.__dict__['computer'](*args, multi_biasing_ids=multi_biasing_ids if ids is None else ids, **kwargs)

    def __getattr__(self, name):
        return getattr(self.__dict__['computer'], name)

    def __setattr__(self, name, value):
        setattr(self.__dict__['computer'], name, value)

    @contextmanager
    def bound(self, ids):
        self.__dict__['ids'] = ids
        try:
            yield
        finally:
            self.__dict__['ids'] = None


class PhraseBoost:
    """Bounded GPU LRU of boosting trees keyed by (owner_id, vocab_hash).

    ``prepare`` may run on any thread and only builds CPU trees. ``ids`` and
    every multi-model mutation run on the GPU thread between transcriptions.
    """

    def __init__(self, multi_model, build_tree: Callable[[Sequence[str]], Any], *, capacity=CAPACITY, alpha=ALPHA):
        if not 1 <= capacity <= CAPACITY:
            raise ValueError(f'phrase boost capacity must be in [1, {CAPACITY}]')
        self.multi_model = multi_model
        self.build_tree = build_tree
        self.capacity = capacity
        self.alpha = alpha
        self.max_states = 0
        self.max_arcs = 0
        self._lock = threading.Lock()
        self._prepared: OrderedDict[Key, Any] = OrderedDict()  # CPU trees awaiting add_model; under _lock
        self._resident: OrderedDict[Key, int] = OrderedDict()  # GPU thread writes; membership read under _lock
        # Keys whose tree could not be built: never rebuilt inline on the GPU thread every batch.
        self._failed: OrderedDict[Key, None] = OrderedDict()  # under _lock
        self._warmed = False
        self._poisoned = False

    @property
    def resident_keys(self) -> list[Key]:
        """Resident (owner_id, vocab_hash) keys, least recently used first."""
        with self._lock:
            return list(self._resident)

    @property
    def resident_slots(self) -> dict[Key, int]:
        """Resident key to multi-model id, least recently used first."""
        with self._lock:
            return dict(self._resident)

    @property
    def prepared_keys(self) -> list[Key]:
        with self._lock:
            return list(self._prepared)

    def reserve(self):
        """Grow the multi-model to hold ``capacity`` reservation-size trees, then empty it. Before any capture."""
        if self._warmed:
            raise RuntimeError('phrase boost reservation runs once, before the first transcription')
        tree = self.build_tree(reservation_phrases())
        self.max_states = int(tree.num_states)
        self.max_arcs = int(tree.num_arcs_extended)
        ids = [self.multi_model.add_model(tree, alpha=self.alpha) for _ in range(self.capacity)]
        # Newest first: each removal is then at the buffer tail and compacts nothing.
        for model_id in reversed(ids):
            self.multi_model.remove_model(model_id)
        self.multi_model.reallocation_callbacks.append(REALLOCATIONS.inc)
        self._warmed = True
        RESIDENT.set(0)

    def prepare(self, vocabulary: Vocabulary | None) -> bool:
        """Build one owner's tree off the GPU thread. True if it is resident or ready to add."""
        if vocabulary is None:
            return False
        key = vocabulary.key
        with self._lock:
            if key in self._failed:
                return False
            if key in self._resident or key in self._prepared:
                return True
        tree = self._build(vocabulary, 'prepared')
        if tree is None:
            return False
        with self._lock:
            if key in self._resident:
                return True
            self._prepared[key] = tree
            self._prepared.move_to_end(key)
            while len(self._prepared) > self.capacity:
                self._prepared.popitem(last=False)
        return True

    def ids(self, vocabularies: Sequence[Vocabulary | None]) -> list[int]:
        """A fresh row-aligned id vector for one batch, -1 for every unboosted row.

        GPU thread, between batches only. The batch's resident keys are
        protected before any eviction, every missing tree is added, and only
        then are rows resolved against the final key-to-slot mapping.
        """
        if self._poisoned:
            raise RuntimeError(POLICY_VIOLATED)
        if not self._warmed:
            raise RuntimeError('phrase boost used before its startup reservation')
        if len(vocabularies) > self.capacity:
            raise ValueError('batch is larger than the phrase boost capacity')
        rows: list[Key | None] = [v.key if v is not None and v.phrases else None for v in vocabularies]
        wanted = {v.key: v for v in vocabularies if v is not None and v.phrases}
        protected = {key for key in wanted if key in self._resident}
        for key in protected:
            self._resident.move_to_end(key)
        added: set[Key] = set()
        for key, vocabulary in wanted.items():
            if key in protected:
                continue
            tree = self._tree_for(vocabulary)
            if tree is None:
                continue
            self._evict_for(protected | added)
            self._add(key, tree)
            added.add(key)
        RESIDENT.set(len(self._resident))
        out = []
        for key in rows:
            model_id = self._resident.get(key) if key is not None else None
            if model_id is None:
                LOOKUPS.labels('unboosted' if key is None or not sanitize(wanted[key].phrases) else 'failed').inc()
                out.append(UNBOOSTED)
            else:
                LOOKUPS.labels('miss' if key in added else 'hit').inc()
                out.append(model_id)
        return out

    def _tree_for(self, vocabulary: Vocabulary):
        key = vocabulary.key
        with self._lock:
            tree = self._prepared.pop(key, None)
            failed = key in self._failed
        if tree is not None or failed:
            return tree
        return self._build(vocabulary, 'inline')

    def _add(self, key: Key, tree):
        try:
            model_id = self.multi_model.add_model(tree, alpha=self.alpha)
        except Exception as exc:
            raise self._poison('add_model') from exc
        with self._lock:
            self._resident[key] = model_id

    def _evict_for(self, keep: set[Key]):
        while len(self._resident) >= self.capacity:
            victim = next((k for k in self._resident if k not in keep), None)
            if victim is None:  # Unreachable: capacity >= batch size, checked in ids().
                raise RuntimeError('phrase boost LRU cannot evict a tree this batch uses')
            with self._lock:
                model_id = self._resident.pop(victim)
            try:
                self.multi_model.remove_model(model_id)
            except Exception as exc:
                raise self._poison('remove_model') from exc
            EVICTIONS.inc()

    def _poison(self, operation: str) -> RuntimeError:
        """A failed multi-model mutation may have left the GPU buffers half-written: stop using them."""
        self._poisoned = True
        logger.error('event=batch_asr_phrase_boost_mutation_failed operation=%s', operation)
        return RuntimeError(POLICY_VIOLATED)

    def _build(self, vocabulary: Vocabulary, path: str):
        phrases = sanitize(vocabulary.phrases)
        if not phrases:
            return None
        started = time.perf_counter()
        try:
            tree = self.build_tree(phrases)
        except Exception as exc:
            # Never log phrases or owner ids.
            logger.warning('event=batch_asr_phrase_boost_build_failed exception_type=%s', type(exc).__name__)
            return self._failed_key(vocabulary.key)
        BUILD_SECONDS.labels(path).observe(time.perf_counter() - started)
        if int(tree.num_states) > self.max_states or int(tree.num_arcs_extended) > self.max_arcs:
            # Larger than the reservation tree: adding it could reallocate and recapture.
            logger.warning('event=batch_asr_phrase_boost_tree_oversize phrases=%d', len(phrases))
            return self._failed_key(vocabulary.key)
        return tree

    def _failed_key(self, key: Key):
        with self._lock:
            self._failed[key] = None
            self._failed.move_to_end(key)
            while len(self._failed) > self.capacity:
                self._failed.popitem(last=False)
        record_fallback(
            component='stt_prerecorded',
            from_mode='parakeet_phrase_boost',
            to_mode='parakeet_unboosted',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return None


# Owners whose latest vocabulary a worker remembers between authorize and ASR.
MAX_OWNERS = 1024
# Vocabularies waiting for the prepare thread; past this an offer is dropped and
# the GPU thread builds that tree inline if the owner reaches ASR first.
PREPARE_QUEUE = 256


class OwnerVocabularies:
    """Latest vocabulary per owner from ``/authorize-compute`` (SCA-9157 PR 2).

    ``offer`` is the compute client's sink: it records each owner's latest
    vocabulary and queues it for ``prepare`` on one daemon thread, so tree builds
    never run on the authorize caller's thread or the GPU thread. ``of`` gives
    the ASR call site its per-row vocabulary. An owner the server sent with no
    phrases is forgotten (unboosted); an owner it omitted keeps its last one.
    """

    def __init__(self, prepare: Callable[[Vocabulary], Any], *, max_owners: int = MAX_OWNERS):
        self._prepare = prepare
        self._max_owners = max_owners
        self._latest: OrderedDict[str, Vocabulary] = OrderedDict()
        self._lock = threading.Lock()
        self._queue: queue.Queue[Vocabulary] = queue.Queue(maxsize=PREPARE_QUEUE)
        self._thread: threading.Thread | None = None

    def offer(self, vocabularies: dict[str, tuple[str, tuple[str, ...]]]) -> None:
        for owner_id, (vocab_hash, phrases) in vocabularies.items():
            cleaned = sanitize(phrases)
            vocabulary = Vocabulary(owner_id, vocab_hash, cleaned) if vocab_hash and cleaned else None
            with self._lock:
                self._latest.pop(owner_id, None)
                if vocabulary is None:
                    continue
                self._latest[owner_id] = vocabulary
                while len(self._latest) > self._max_owners:
                    self._latest.popitem(last=False)
            # prepare is a cheap no-op for a resident, prepared or failed key.
            self._enqueue(vocabulary)

    def of(self, owner_id: str) -> Vocabulary | None:
        with self._lock:
            vocabulary = self._latest.get(owner_id)
            if vocabulary is not None and vocabulary.owner_id != owner_id:
                OWNER_MISMATCHES.inc()
                return None
            return vocabulary

    def _enqueue(self, vocabulary: Vocabulary) -> None:
        if self._thread is None:
            with self._lock:
                if self._thread is None:
                    self._thread = threading.Thread(target=self._run, name='phrase-boost-prepare', daemon=True)
                    self._thread.start()
        try:
            self._queue.put_nowait(vocabulary)
        except queue.Full:
            logger.warning('event=batch_asr_phrase_boost_prepare_dropped')

    def _run(self) -> None:
        while True:
            vocabulary = self._queue.get()
            try:
                self._prepare(vocabulary)
            except Exception as exc:
                logger.warning('event=batch_asr_phrase_boost_prepare_failed exception_type=%s', type(exc).__name__)


def biasing_for(words) -> Callable[[Sequence[str]], list[Vocabulary | None]] | None:
    """Row-aligned vocabularies for a words provider with an armed boost; None leaves its ASR call unchanged."""
    vocabularies = getattr(words, 'vocabularies', None)
    if not isinstance(vocabularies, OwnerVocabularies):
        return None
    return lambda owners: [vocabularies.of(owner_id) for owner_id in owners]


def install(model, *, cuda_graphs: bool, capacity=CAPACITY, build_tree=None) -> tuple[PhraseBoost, BiasingIdsProxy]:
    """Reserve, proxy and arm the single per-stream-biasing decoder ``pin_parakeet_decoding`` built.

    Call after pinning with phrase boosting and before the first transcription.
    """
    decoding = model.decoding.decoding
    computer = decoding.decoding_computer
    multi_model = getattr(computer, 'biasing_multi_model', None)
    if multi_model is None or (GPUBiasingMultiModel is not None and not isinstance(multi_model, GPUBiasingMultiModel)):
        raise RuntimeError('phrase boosting requires a per-stream biasing multi-model')
    if cuda_graphs and not multi_model.compatible_with_cuda_graphs():
        raise RuntimeError('phrase boosting multi-model cannot run inside CUDA graphs')
    boost = PhraseBoost(multi_model, build_tree or nemo_tree_factory(model.tokenizer), capacity=capacity)
    boost.reserve()
    proxy = BiasingIdsProxy(computer)
    decoding.decoding_computer = proxy
    ACTIVE.set(1)
    return boost, proxy
