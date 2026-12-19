"""Kernel fast path (SCA-5987): kill switch, TDT graph reservation, scoped TF32, two-anchor bypass.

Model doubles only; the dev-L4 replay in omi-knowledge-base
projects/compute-cost/evidence/2026-12-17-dev-l4-kernel-and-mps-bench.md is the
numerical parity proof.
"""

from types import SimpleNamespace

import numpy as np
import pytest

from config.batch_pipeline_providers import ProviderConfig, provider_config
from diarizer import batch_pipeline_flight as flight
from diarizer import batch_pipeline_models as models
from diarizer.batch_pipeline_phrase_boost import BiasingIdsProxy


def counter(metric, label, value):
    return metric.labels(**{label: value})._value.get()


# ---- kill switch ------------------------------------------------------------------


def test_kernel_fastpath_ships_on_and_only_false_disables_it(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_KERNEL_FASTPATH_ENABLED', raising=False)
    assert ProviderConfig().kernel_fastpath is True
    assert provider_config().kernel_fastpath is True
    for value in ('', 'true', 'True', 'on', 'yes', 'garbage'):
        monkeypatch.setenv('BATCH_PIPELINE_KERNEL_FASTPATH_ENABLED', value)
        assert provider_config().kernel_fastpath is True
    for value in ('false', 'FALSE', ' false '):
        monkeypatch.setenv('BATCH_PIPELINE_KERNEL_FASTPATH_ENABLED', value)
        assert provider_config().kernel_fastpath is False


@pytest.mark.parametrize(
    'fastpath, cuda_graphs, reserved',
    [('true', 'true', True), ('false', 'true', False), ('true', 'false', False), ('false', 'false', False)],
)
def test_local_worker_wires_the_fast_path_only_from_the_flag(monkeypatch, fastpath, cuda_graphs, reserved):
    calls, trunks, order = [], [], []
    monkeypatch.setenv('BATCH_PIPELINE_KERNEL_FASTPATH_ENABLED', fastpath)
    monkeypatch.setenv('BATCH_PIPELINE_ASR_CUDA_GRAPHS_ENABLED', cuda_graphs)
    monkeypatch.setenv('BATCH_PIPELINE_FLIGHT_BATCHING_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_POOL_KIND', 'dedicated_batch')
    monkeypatch.setenv('BATCH_PIPELINE_MODEL_BATCH_SIZE', '6')
    monkeypatch.setattr(models, 'arm_parakeet_decoding', lambda model, config: order.append('arm'))
    monkeypatch.setattr(
        models, 'reserve_tdt_graph', lambda model, **kw: order.append('reserve') or calls.append((model, kw))
    )
    monkeypatch.setattr(models, 'install_shared_trunk', lambda d, **kw: trunks.append(kw) or True)
    monkeypatch.setattr(models.VadSegmentationReuse, 'install', classmethod(lambda cls, d, v: None))
    parakeet = object()
    models.create_local_worker(
        fetch_audio=lambda item: b'',
        persist_result=lambda item, payload: '',
        vad_model=object(),
        parakeet_model=parakeet,
        pyannote_model=object(),
    )
    # Reserve after phrase boosting armed its multi-model, never before.
    assert order == (['arm', 'reserve'] if reserved else ['arm'])
    assert calls == ([(parakeet, {'rows': 6})] if reserved else [])
    assert trunks == [{'fastpath': fastpath == 'true'}]


# ---- TDT graph reservation --------------------------------------------------------


class Projected:
    """Stands in for the projected encoder output tensor NeMo passes to _graph_reinitialize."""

    def __init__(self, *shape):
        self.shape = shape

    def new_zeros(self, *shape):
        return Projected(*shape)


class Computer:
    def __init__(self):
        self.captured = []

    def _graph_reinitialize(self, encoder_output_projected):
        self.captured.append(encoder_output_projected.shape)


def parakeet_with(computer):
    return SimpleNamespace(decoding=SimpleNamespace(decoding=SimpleNamespace(decoding_computer=computer)))


def test_reservation_captures_once_at_the_reserved_shape_and_grows_like_stock():
    computer = Computer()
    reserved_before = counter(models.TDT_GRAPH_CAPTURES, 'shape', 'reserved')
    grown_before = counter(models.TDT_GRAPH_CAPTURES, 'shape', 'grown')
    assert models.reserve_tdt_graph(parakeet_with(computer), rows=8) is True

    computer._graph_reinitialize(Projected(3, 410, 640))
    computer._graph_reinitialize(Projected(8, 900, 640))
    assert computer.captured == [(8, 900, 640), (8, 900, 640)]
    # A longer padded retry grows only the dimension it exceeds.
    computer._graph_reinitialize(Projected(1, 1500, 640))
    assert computer.captured[-1] == (8, 1500, 640)
    assert counter(models.TDT_GRAPH_CAPTURES, 'shape', 'reserved') - reserved_before == 2
    assert counter(models.TDT_GRAPH_CAPTURES, 'shape', 'grown') - grown_before == 1


def test_reservation_through_the_phrase_boost_proxy_lands_on_the_real_computer():
    computer = Computer()
    proxy = BiasingIdsProxy(computer)
    assert models.reserve_tdt_graph(parakeet_with(proxy), rows=8, steps=500) is True
    # NeMo's own cuda_graphs_impl calls self._graph_reinitialize on the real computer.
    computer._graph_reinitialize(Projected(2, 100, 640))
    assert computer.captured == [(8, 500, 640)]


def test_unknown_decoder_layout_keeps_stock_capture():
    assert models.reserve_tdt_graph(object(), rows=8) is False
    assert models.reserve_tdt_graph(parakeet_with(SimpleNamespace(_graph_reinitialize=None)), rows=8) is False


# ---- WeSpeaker-only TF32 ------------------------------------------------------------


def fake_torch():
    return SimpleNamespace(
        backends=SimpleNamespace(
            cuda=SimpleNamespace(matmul=SimpleNamespace(allow_tf32=False)), cudnn=SimpleNamespace(allow_tf32=False)
        )
    )


def tf32_state(torch):
    return torch.backends.cuda.matmul.allow_tf32, torch.backends.cudnn.allow_tf32


def test_wespeaker_tf32_is_scoped_and_restored_even_on_failure(monkeypatch):
    torch = fake_torch()
    monkeypatch.setattr(flight, 'torch', torch)
    with flight.wespeaker_tf32(True):
        assert tf32_state(torch) == (True, True)
    assert tf32_state(torch) == (False, False)
    with pytest.raises(ValueError):
        with flight.wespeaker_tf32(True):
            raise ValueError('trunk failed')
    assert tf32_state(torch) == (False, False)
    # A caller's own setting is restored, not forced off.
    torch.backends.cudnn.allow_tf32 = True
    with flight.wespeaker_tf32(True):
        pass
    assert tf32_state(torch) == (False, True)
    with flight.wespeaker_tf32(False):
        assert tf32_state(torch) == (False, True)


# ---- two-anchor single-speaker bypass ---------------------------------------------


def binarized(active):
    """(chunks, frames, speakers) activity from a (chunks, speakers) map of active frame counts."""
    active = np.asarray(active)
    data = np.zeros((active.shape[0], 10, active.shape[1]))
    for chunk, speaker in zip(*np.nonzero(active)):
        data[chunk, : active[chunk, speaker], speaker] = 1
    return SimpleNamespace(data=data)


@pytest.mark.parametrize(
    'active, expected',
    [
        # More than two active chunks, one local speaker each (slots may differ).
        ([[0, 0, 0], [3, 0, 0], [0, 0, 0], [0, 5, 0], [2, 0, 0]], ((1, 0), (4, 0))),
        ([[0, 4, 0], [3, 0, 0], [0, 0, 7]], ((0, 1), (2, 2))),
        # Two active chunks are not enough.
        ([[3, 0, 0], [0, 0, 0], [2, 0, 0]], None),
        # Any chunk with two active local speakers disqualifies the unit.
        ([[3, 0, 0], [3, 2, 0], [2, 0, 0], [2, 0, 0]], None),
        # Silence.
        ([[0, 0, 0], [0, 0, 0], [0, 0, 0]], None),
    ],
)
def test_single_speaker_anchor_qualification(active, expected):
    assert flight.single_speaker_anchors(binarized(active)) == expected


def anchor_diarizer(monkeypatch, first, last):
    rows_seen, forwards = [], []

    def rows(diarizer, file, binarized, exclude_overlap, *, only=None):
        rows_seen.append((only, exclude_overlap))
        return iter([('wave-first', 'masks'), ('wave-last', 'masks')])

    def forward(embedding, pulled, *, tf32):
        forwards.append((len(pulled), tf32))
        pooled = np.zeros((2, 3, 4), dtype=np.float32)
        pooled[0, 0], pooled[1, 0] = first, last
        return pooled

    monkeypatch.setattr(flight, 'trunk_embedding_rows', rows)
    monkeypatch.setattr(flight, '_trunk_forward', forward)
    return SimpleNamespace(_embedding=object()), rows_seen, forwards


QUALIFYING = [[2, 0, 0], [3, 0, 0], [0, 0, 0], [4, 0, 0]]


def test_agreeing_anchors_bypass_with_their_mean(monkeypatch):
    diarizer, rows_seen, forwards = anchor_diarizer(monkeypatch, [1, 0, 0, 0], [0.9, 0.3, 0, 0])
    before = counter(flight.SINGLE_SPEAKER_ANCHORS, 'outcome', 'bypassed')
    out = flight.anchor_bypass_embeddings(diarizer, {}, binarized(QUALIFYING), True, tf32=True)
    assert isinstance(out, flight.SingleSpeakerEmbeddings)
    assert out.shape == (4, 3, 4)
    np.testing.assert_allclose(out[2, 1], [0.95, 0.15, 0, 0], rtol=1e-6)
    # Only the first and last active chunks are cropped and embedded, in one TF32 forward.
    assert rows_seen == [((0, 3), True)]
    assert forwards == [(2, True)]
    assert counter(flight.SINGLE_SPEAKER_ANCHORS, 'outcome', 'bypassed') - before == 1


@pytest.mark.parametrize(
    'first, last',
    [
        ([1, 0, 0, 0], [0.8, 0.6, 0, 0]),  # cosine 0.8 < 0.85
        ([1, 0, 0, 0], [-1, 0, 0, 0]),
        ([0, 0, 0, 0], [1, 0, 0, 0]),  # zero norm
        ([np.nan, 0, 0, 0], [1, 0, 0, 0]),
    ],
)
def test_disagreeing_or_degenerate_anchors_keep_full_embedding(monkeypatch, first, last):
    diarizer, _, _ = anchor_diarizer(monkeypatch, first, last)
    before = counter(flight.SINGLE_SPEAKER_ANCHORS, 'outcome', 'rejected')
    assert flight.anchor_bypass_embeddings(diarizer, {}, binarized(QUALIFYING), False, tf32=True) is None
    assert counter(flight.SINGLE_SPEAKER_ANCHORS, 'outcome', 'rejected') - before == 1


def test_unqualified_units_never_run_the_anchor_forward(monkeypatch):
    diarizer, rows_seen, forwards = anchor_diarizer(monkeypatch, [1, 0, 0, 0], [1, 0, 0, 0])
    two_speakers = [[2, 0, 0], [3, 3, 0], [4, 0, 0]]
    assert flight.anchor_bypass_embeddings(diarizer, {}, binarized(two_speakers), False, tf32=True) is None
    assert rows_seen == [] and forwards == []


def test_single_speaker_clustering_assigns_one_cluster_and_otherwise_delegates():
    calls = []

    def vbx(embeddings, segmentations=None, **kwargs):
        calls.append((embeddings, kwargs))
        return 'vbx'

    clustering = flight.SingleSpeakerClustering(vbx)
    marker = np.broadcast_to(np.arange(4.0), (5, 3, 4)).view(flight.SingleSpeakerEmbeddings)
    hard, soft, centroids = clustering(embeddings=marker, segmentations='seg', num_clusters=None)
    assert hard.shape == (5, 3) and not hard.any()
    assert soft.shape == (5, 3, 1)
    np.testing.assert_array_equal(centroids, [[0, 1, 2, 3]])
    # pyannote apply marks inactive speakers in place; the result must be writable.
    hard[0, 1] = -2
    assert calls == []
    plain = np.zeros((5, 3, 4))
    assert clustering(embeddings=plain, segmentations='seg', num_clusters=None) == 'vbx'
    assert calls[0][0] is plain
    # Attribute reads reach pyannote's own clustering.
    clustering = flight.SingleSpeakerClustering(SimpleNamespace(expects_num_clusters=False, threshold=0.6))
    assert clustering.threshold == 0.6


@pytest.mark.parametrize('fastpath', [True, False])
def test_shared_trunk_fast_path_bypasses_or_embeds_in_tf32(monkeypatch, fastpath):
    shared_calls, bypass = [], {'result': None}
    clustering = SimpleNamespace(expects_num_clusters=False)
    diarizer = SimpleNamespace(
        get_embeddings=lambda file, seg, exclude_overlap=False, hook=None: 'per-pair', clustering=clustering
    )
    monkeypatch.setattr(flight, '_shared_trunk_supported', lambda model: True)
    monkeypatch.setattr(
        flight, 'anchor_bypass_embeddings', lambda d, file, seg, exclude_overlap, *, tf32: bypass['result']
    )

    def shared(model, files, binarized_list, *, exclude_overlap=None, tf32=False):
        shared_calls.append(tf32)
        return ['shared']

    monkeypatch.setattr(flight, 'shared_trunk_embeddings', shared)
    assert flight.install_shared_trunk(diarizer, fastpath=fastpath) is True
    assert isinstance(diarizer.clustering, flight.SingleSpeakerClustering) is fastpath
    assert diarizer.get_embeddings({'waveform': 1}, 'seg') == 'shared'
    assert shared_calls == [fastpath]
    bypass['result'] = 'single'
    assert diarizer.get_embeddings({'waveform': 2}, 'seg') == ('single' if fastpath else 'shared')
    assert shared_calls == [fastpath] * (1 if fastpath else 2)


def test_anchor_failure_falls_back_to_the_stock_per_pair_forward(monkeypatch):
    diarizer = SimpleNamespace(
        get_embeddings=lambda file, seg, exclude_overlap=False, hook=None: 'per-pair',
        clustering=SimpleNamespace(),
    )
    monkeypatch.setattr(flight, '_shared_trunk_supported', lambda model: True)
    monkeypatch.setattr(flight, 'torch', SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False)))

    def broken(*a, **kw):
        raise ValueError('bad crop')

    monkeypatch.setattr(flight, 'anchor_bypass_embeddings', broken)
    assert flight.install_shared_trunk(diarizer, fastpath=True) is True
    assert diarizer.get_embeddings({'waveform': 1}, 'seg') == 'per-pair'
