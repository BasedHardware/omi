"""Per-owner Parakeet phrase boosting with fakes; no GPU or NeMo."""

from copy import deepcopy
import threading
from types import SimpleNamespace

import pytest

from config.batch_pipeline_providers import provider_config
from diarizer import batch_pipeline_phrase_boost as pb
from diarizer.batch_pipeline import is_fatal_cuda_error
from diarizer.batch_pipeline_models import ParakeetWords, arm_parakeet_decoding, pin_parakeet_decoding


class FakeMultiModel:
    """Mirrors NeMo 2.7.1 GPUBiasingMultiModel id reuse and reservation growth."""

    def __init__(self, compatible=True):
        self.num_models = 0
        self.num_models_reserved = 128
        self.free_ids = set()
        self.live = {}
        self.arcs_total = 0
        self.arcs_reserved = 1_000_000
        self.reallocation_callbacks = []
        self.compatible = compatible
        self.calls = []

    def compatible_with_cuda_graphs(self):
        return self.compatible

    def add_model(self, tree, alpha=1.0):
        reallocated = False
        if self.free_ids:
            model_id = min(self.free_ids)
            self.free_ids.discard(model_id)
        else:
            if self.num_models >= self.num_models_reserved:
                self.num_models_reserved *= 2
                reallocated = True
            model_id = self.num_models
            self.num_models += 1
        if self.arcs_total + tree.num_arcs_extended > self.arcs_reserved:
            self.arcs_reserved += max(self.arcs_reserved, self.arcs_total + tree.num_arcs_extended - self.arcs_reserved)
            reallocated = True
        self.arcs_total += tree.num_arcs_extended
        self.live[model_id] = (tree, alpha)
        self.calls.append(('add', model_id))
        if reallocated:
            for callback in self.reallocation_callbacks:
                callback()
        return model_id

    def remove_model(self, model_id):
        tree, _ = self.live.pop(model_id)
        self.arcs_total -= tree.num_arcs_extended
        self.free_ids.add(model_id)
        self.calls.append(('remove', model_id))


def tree_of(phrases):
    if any(p == 'boom' for p in phrases):
        raise ValueError('tokenizer failure')
    # A 100-phrase name list is ~16.8k extended arcs on dev L4 (8192-token root padding twice).
    tokens = sum(len(p) for p in phrases)
    return SimpleNamespace(phrases=tuple(phrases), num_states=tokens + 1, num_arcs_extended=2 * 8192 + tokens)


def vocab(owner, version='v1', phrases=('Vesper Line', 'Multica')):
    return pb.Vocabulary(owner, f'{owner}-{version}', tuple(phrases))


def boost(capacity=pb.CAPACITY, multi_model=None, build=tree_of):
    b = pb.PhraseBoost(multi_model or FakeMultiModel(), build, capacity=capacity)
    b.reserve()
    return b


def sample(counter, *labels):
    return counter.labels(*labels)._value.get() if labels else counter._value.get()


def test_reservation_grows_buffers_once_then_steady_state_never_reallocates():
    mm = FakeMultiModel()
    b = pb.PhraseBoost(mm, tree_of)
    b.reserve()
    assert mm.arcs_reserved >= 128 * b.max_arcs and mm.live == {}
    assert mm.num_models_reserved == 128 and mm.free_ids == set(range(128))
    # Removal ran newest first, so compaction never shifts a buffer.
    assert [c for c in mm.calls if c[0] == 'remove'][0] == ('remove', 127)
    before = sample(pb.REALLOCATIONS)
    for owner in range(600):  # 4+ full LRU turnovers of realistic trees.
        b.ids([vocab(f'o{owner}')])
    assert len(mm.live) == 128 and mm.num_models_reserved == 128
    assert sample(pb.REALLOCATIONS) == before
    # The recapture counter is armed: a reallocation after reservation is counted.
    huge = SimpleNamespace(num_states=1, num_arcs_extended=mm.arcs_reserved)
    mm.add_model(huge)
    assert sample(pb.REALLOCATIONS) == before + 1


def test_reservation_runs_once_and_is_required_before_use():
    b = pb.PhraseBoost(FakeMultiModel(), tree_of)
    with pytest.raises(RuntimeError, match='reservation'):
        b.ids([None])
    b.reserve()
    with pytest.raises(RuntimeError, match='once'):
        b.reserve()


def test_lru_is_bounded_at_capacity_and_evicts_least_recent():
    mm = FakeMultiModel()
    b = boost(capacity=4, multi_model=mm)
    evictions = sample(pb.EVICTIONS)
    ids = {o: b.ids([vocab(o)])[0] for o in 'abcd'}
    b.ids([vocab('a')])  # a is now most recent; b is least recent.
    [e] = b.ids([vocab('e')])
    assert len(mm.live) == 4 and [k[0] for k in b.resident_keys] == ['c', 'd', 'a', 'e']
    assert e == ids['b']  # NeMo reuses the freed id; no new slot, no reallocation.
    assert sample(pb.EVICTIONS) == evictions + 1
    assert sample(pb.RESIDENT) == 4
    with pytest.raises(ValueError, match='capacity'):
        pb.PhraseBoost(mm, tree_of, capacity=129)


def test_eviction_never_removes_a_tree_the_same_batch_uses():
    mm = FakeMultiModel()
    b = boost(capacity=3, multi_model=mm)
    b.ids([vocab('a'), vocab('b'), vocab('c')])
    ids = b.ids([vocab('a'), vocab('d'), vocab('b')])
    assert ids[0] in mm.live and ids[2] in mm.live and ids[1] in mm.live
    assert len(set(ids)) == 3
    with pytest.raises(ValueError, match='capacity'):
        b.ids([vocab(o) for o in 'wxyz'])


def test_keys_are_owner_and_hash_so_owners_never_share_or_bleed():
    mm = FakeMultiModel()
    b = boost(multi_model=mm)
    same = ('Plaud',)
    a1, b1, none, a2 = b.ids(
        [vocab('alice', phrases=same), vocab('bob', phrases=same), None, vocab('alice', 'v2', phrases=('Astra',))]
    )
    assert none == pb.UNBOOSTED
    assert len({a1, b1, a2}) == 3
    assert mm.live[a2][0].phrases == ('Astra',) and mm.live[a1][0].phrases == ('Plaud',)
    assert all(alpha == pb.ALPHA == 0.8 for _, alpha in mm.live.values())


def test_prepared_trees_are_added_without_an_inline_build():
    built = []

    def counting(phrases):
        built.append(threading.current_thread().name)
        return tree_of(phrases)

    b = boost(build=counting)
    built.clear()
    worker = threading.Thread(target=lambda: b.prepare(vocab('alice')), name='admission')
    worker.start()
    worker.join()
    assert built == ['admission']
    assert b.prepare(vocab('alice')) is True and built == ['admission']  # Already prepared: no rebuild.
    hits = sample(pb.LOOKUPS, 'miss')
    [model_id] = b.ids([vocab('alice')])
    assert model_id != pb.UNBOOSTED and built == ['admission']
    assert sample(pb.LOOKUPS, 'miss') == hits + 1
    assert b.prepare(vocab('alice')) is True and built == ['admission']  # Resident: no rebuild.
    assert b.prepare(None) is False


def test_prepared_cpu_trees_are_bounded():
    b = boost(capacity=2)
    for owner in 'abcde':
        b.prepare(vocab(owner))
    assert b.prepared_keys == [('d', 'd-v1'), ('e', 'e-v1')]


@pytest.mark.parametrize(
    'phrases, outcome',
    [
        ((), 'unboosted'),
        (('', '   '), 'unboosted'),
        (('x' * (pb.MAX_PHRASE_CHARS + 1),), 'unboosted'),
        ((None, 7), 'unboosted'),
        (('boom',), 'failed'),
    ],
)
def test_bad_vocabulary_fails_open_to_unboosted(phrases, outcome):
    mm = FakeMultiModel()
    b = boost(multi_model=mm)
    before = sample(pb.LOOKUPS, outcome)
    assert b.prepare(vocab('alice', phrases=phrases)) is False
    assert b.ids([vocab('alice', phrases=phrases), vocab('bob')])[0] == pb.UNBOOSTED
    assert sample(pb.LOOKUPS, outcome) == before + 1
    assert len(mm.live) == 1


def test_tree_larger_than_the_reservation_tree_is_refused():
    def build(phrases):
        tree = tree_of(phrases)
        if phrases == ('huge',):
            tree.num_arcs_extended = 10**9
        return tree

    mm = FakeMultiModel()
    b = boost(multi_model=mm, build=build)
    assert b.ids([vocab('alice', phrases=('huge',))]) == [pb.UNBOOSTED]
    assert mm.live == {}


def test_sanitize_caps_dedupes_and_collapses_whitespace():
    phrases = ['  Vesper   Line ', 'Vesper Line', 'Nik'] + [f'term {i}' for i in range(150)]
    out = pb.sanitize(phrases)
    assert out[:2] == ('Vesper Line', 'Nik') and len(out) == pb.MAX_PHRASES


def test_reservation_phrases_are_the_largest_sanitized_vocabulary():
    phrases = pb.reservation_phrases()
    assert pb.sanitize(phrases) == tuple(phrases)
    assert len(phrases) == pb.MAX_PHRASES and all(len(p) > pb.MAX_PHRASE_CHARS - 10 for p in phrases)


def test_proxy_injects_ids_only_while_bound_and_reads_through():
    class Computer:
        cuda_graphs_mode = 'full_graph'

        def __init__(self):
            self.seen = []

        def __call__(self, *args, multi_biasing_ids=None, **kwargs):
            self.seen.append(multi_biasing_ids)

    computer = Computer()
    proxy = pb.BiasingIdsProxy(computer)
    proxy(x=1, multi_biasing_ids='nemo-default')
    with proxy.bound([3, -1]):
        proxy(x=1, multi_biasing_ids='nemo-default')
    proxy(x=1, multi_biasing_ids=None)
    assert computer.seen == ['nemo-default', [3, -1], None]
    assert proxy.cuda_graphs_mode == 'full_graph'
    proxy.cuda_graphs_mode = 'no_while_loops'  # Writes land on the real computer.
    assert computer.cuda_graphs_mode == 'no_while_loops'


class FakeBiasingASR:
    """FakeASR whose greedy_batch decoder optionally owns a per-stream biasing multi-model."""

    def __init__(self, compatible=True):
        self.compatible = compatible
        self.cfg = SimpleNamespace(
            decoding=SimpleNamespace(
                strategy='greedy_batch', compute_timestamps=False, greedy=SimpleNamespace(use_cuda_graph_decoder=True)
            )
        )
        self.tokenizer = object()
        self.device = 'cuda:0'
        self.decoders_built = 0
        self.seen_ids = []
        self.change_decoding_strategy(self.cfg.decoding)

    def change_decoding_strategy(self, config, verbose=False):
        self.cfg.decoding = deepcopy(config)
        self.decoders_built += 1
        allowed = config.greedy.use_cuda_graph_decoder
        biasing = getattr(config.greedy, 'enable_per_stream_biasing', False)
        seen = self.seen_ids

        class Computer:
            allow_cuda_graphs = allowed
            cuda_graphs_mode = 'full_graph' if allowed else None
            full_graph = None
            biasing_multi_model = FakeMultiModel(self.compatible) if biasing else None

            def __call__(self, *a, multi_biasing_ids=None, **k):
                seen.append(multi_biasing_ids)

        self.decoding = SimpleNamespace(
            decoding=SimpleNamespace(disable_cuda_graphs=lambda: None, decoding_computer=Computer())
        )

    def transcribe(self, samples, **kwargs):
        assert 'partial_hypothesis' not in kwargs  # Rule 1: ids are injected, never merged hypotheses.
        self.decoding.decoding.decoding_computer(x=None, multi_biasing_ids=None)
        return [
            SimpleNamespace(text='hi', timestamp={'word': [{'word': 'hi', 'start': 0.1, 'end': 0.2}]}) for _ in samples
        ]


def config(enabled, cuda_graphs=True):
    return SimpleNamespace(parakeet_phrase_boosting=enabled, asr_cuda_graphs=cuda_graphs)


def armed(model, monkeypatch):
    monkeypatch.setattr(pb, 'nemo_tree_factory', lambda tokenizer: tree_of)
    words = ParakeetWords(model, cuda_graphs=True, boost=arm_parakeet_decoding(model, config(True)), ids_tensor=list)
    return words


def test_pin_builds_one_biasing_decoder_and_keeps_the_graph_assertion(monkeypatch):
    model = FakeBiasingASR()
    words = armed(model, monkeypatch)
    computer = model.decoding.decoding.decoding_computer
    assert isinstance(computer, pb.BiasingIdsProxy)
    assert model.cfg.decoding.greedy.enable_per_stream_biasing is True
    assert model.cfg.decoding.compute_timestamps is True  # No NeMo rebuild on transcribe(timestamps=True).
    built = model.decoders_built
    mm = computer.biasing_multi_model
    assert mm.free_ids == set(range(128))  # Reserved before any transcription.
    words.transcribe_batch([[0.0], [0.0]], biasing=[vocab('alice'), None])
    words.transcribe_batch([[0.0]])
    assert model.decoders_built == built
    first, second = model.seen_ids
    assert first[0] in mm.live and first[1] == pb.UNBOOSTED
    assert second == [pb.UNBOOSTED]  # A fresh vector every call: nothing from the last batch survives.
    computer.cuda_graphs_mode = None
    with pytest.raises(RuntimeError, match='graph policy'):
        words.transcribe_batch([[0.0]])


def test_all_unboosted_batch_binds_an_explicit_unboosted_vector(monkeypatch):
    model = FakeBiasingASR()
    words = armed(model, monkeypatch)
    words.transcribe_batch([[0.0], [0.0]], biasing=[None, vocab('x', phrases=())])
    assert model.seen_ids == [[pb.UNBOOSTED, pb.UNBOOSTED]]


def test_biasing_cardinality_mismatch_fails_open(monkeypatch):
    model = FakeBiasingASR()
    words = armed(model, monkeypatch)
    assert len(words.transcribe_batch([[0.0], [0.0]], biasing=[vocab('a')])) == 2
    assert model.seen_ids == [[pb.UNBOOSTED, pb.UNBOOSTED]]


def test_rebuilt_decoder_fails_closed_instead_of_silently_dropping_boosting(monkeypatch):
    model = FakeBiasingASR()
    words = armed(model, monkeypatch)
    pin_parakeet_decoding(model, cuda_graphs=True, phrase_boosting=True)
    with pytest.raises(RuntimeError, match='graph policy violated') as raised:
        words.transcribe_batch([[0.0]])
    assert is_fatal_cuda_error(raised.value)  # The chain quarantines and the pod restarts.


def test_disabled_is_the_plain_decoder_and_ignores_vocabularies():
    model = FakeBiasingASR()
    boost_pair = arm_parakeet_decoding(model, config(False))
    assert boost_pair is None
    assert model.cfg.decoding.greedy.enable_per_stream_biasing is False
    computer = model.decoding.decoding.decoding_computer
    assert computer.biasing_multi_model is None and not isinstance(computer, pb.BiasingIdsProxy)
    words = ParakeetWords(model, cuda_graphs=True, boost=boost_pair)
    assert words.prepare_vocabulary(vocab('alice')) is False
    words.transcribe_batch([[0.0]], biasing=[vocab('alice')])
    assert model.seen_ids == [None]


def test_unarmable_biasing_decoder_falls_back_to_plain_decoding(monkeypatch, caplog):
    model = FakeBiasingASR(compatible=False)
    monkeypatch.setattr(pb, 'nemo_tree_factory', lambda tokenizer: tree_of)
    assert arm_parakeet_decoding(model, config(True)) is None
    assert model.cfg.decoding.greedy.enable_per_stream_biasing is False
    assert model.decoding.decoding.decoding_computer.biasing_multi_model is None
    assert 'event=batch_asr_phrase_boost_unavailable' in caplog.text


@pytest.mark.parametrize(
    'value, expected', [(None, False), ('', False), ('false', False), ('TRUE', True), (' true ', True)]
)
def test_phrase_boosting_kill_switch_defaults_off(monkeypatch, value, expected):
    name = 'BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED'
    if value is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, value)
    assert provider_config().parakeet_phrase_boosting is expected


def test_failed_vocabulary_is_not_rebuilt_on_the_gpu_thread_every_batch():
    builds = []

    def build(phrases):
        builds.append(phrases)
        return tree_of(phrases)

    b = boost(build=build)
    builds.clear()
    bad = vocab('alice', phrases=('boom',))
    for _ in range(3):
        assert b.ids([bad]) == [pb.UNBOOSTED]
    assert b.prepare(bad) is False
    assert builds == [('boom',)]


def test_full_cache_mixed_batch_maps_every_row_to_its_own_final_slot():
    mm = FakeMultiModel()
    b = boost(multi_model=mm)
    owners = [f'o{i}' for i in range(128)]
    for owner in owners:
        b.ids([vocab(owner)])
    assert len(mm.live) == 128
    reallocations = sample(pb.REALLOCATIONS)
    [o0_slot] = b.ids([vocab('o0')])
    # o0 was just touched, so o1 and o2 are the two least recent. The batch adds two new
    # owners (two evictions, slot reuse) and uses o1 itself, later in the batch than the misses.
    batch = [vocab('new1'), None, vocab('o0'), vocab('new2'), vocab('o1'), vocab('new1'), vocab('dead', phrases=())]
    ids = b.ids(batch)
    by_slot = {model_id: key for key, model_id in b.resident_slots.items()}
    assert ids[1] == ids[6] == pb.UNBOOSTED
    assert ids[0] == ids[5] and by_slot[ids[0]] == ('new1', 'new1-v1')
    assert by_slot[ids[2]] == ('o0', 'o0-v1') and ids[2] == o0_slot
    assert by_slot[ids[3]] == ('new2', 'new2-v1')
    assert by_slot[ids[4]] == ('o1', 'o1-v1')  # Protected before eviction although it comes after the misses.
    evicted = {('o2', 'o2-v1'), ('o3', 'o3-v1')}
    assert not evicted & set(b.resident_keys) and len(mm.live) == 128
    assert {ids[0], ids[3]} <= set(mm.live) and len(set(ids[i] for i in (0, 2, 3, 4))) == 4
    assert sample(pb.REALLOCATIONS) == reallocations
    # An unboosted follow-up call gets its own all -1 vector.
    assert b.ids([None, None]) == [pb.UNBOOSTED, pb.UNBOOSTED]


class BrokenMultiModel(FakeMultiModel):
    def __init__(self, fail_on):
        super().__init__()
        self.fail_on = fail_on
        self.armed = False

    def add_model(self, tree, alpha=1.0):
        if self.armed and self.fail_on == 'add':
            raise RuntimeError('half-written buffers')
        return super().add_model(tree, alpha)

    def remove_model(self, model_id):
        if self.armed and self.fail_on == 'remove':
            raise RuntimeError('half-written buffers')
        return super().remove_model(model_id)


@pytest.mark.parametrize('fail_on', ['add', 'remove'])
def test_failed_multi_model_mutation_quarantines_instead_of_failing_open(fail_on):
    mm = BrokenMultiModel(fail_on)
    b = boost(capacity=1, multi_model=mm)
    b.ids([vocab('a')])
    mm.armed = True
    with pytest.raises(RuntimeError, match='graph policy violated') as raised:
        b.ids([vocab('b')])
    assert is_fatal_cuda_error(raised.value)
    mm.armed = False
    with pytest.raises(RuntimeError, match='graph policy violated'):
        b.ids([None])  # The decoder state stays unusable until the restart.


def test_unarmable_reservation_falls_back_to_plain_decoding(monkeypatch):
    model = FakeBiasingASR()

    def failing(phrases):
        raise RuntimeError('tokenizer unavailable')

    monkeypatch.setattr(pb, 'nemo_tree_factory', lambda tokenizer: failing)
    assert arm_parakeet_decoding(model, config(True)) is None
    assert model.decoding.decoding.decoding_computer.biasing_multi_model is None


def test_fatal_cuda_error_while_arming_is_never_served(monkeypatch):
    model = FakeBiasingASR()

    def poisoned(phrases):
        raise RuntimeError('CUDA error: an illegal memory access was encountered')

    monkeypatch.setattr(pb, 'nemo_tree_factory', lambda tokenizer: poisoned)
    with pytest.raises(RuntimeError, match='illegal memory access'):
        arm_parakeet_decoding(model, config(True))
