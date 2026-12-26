"""Shared pyannote trunk and VAD segmentation reuse.

The model-level tests need torch + pyannote.audio (the batch GPU image, or any
CPU venv with the pinned pyannote 4.0.3). They build randomly initialized
community-1 architectures, so no gated checkpoint or network is needed, and
compare against the unchanged per-pair pyannote calls.
"""

from types import SimpleNamespace

import numpy as np
import pytest

from config.batch_pipeline_providers import ProviderConfig, provider_config
from diarizer import batch_pipeline_flight as flight

RATE = 16000


def synthetic_audio(seconds, seed):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    voices = [
        np.sin(2 * np.pi * f * t) * (np.sin(2 * np.pi * r * t + p) > 0)
        for f, r, p in ((180, 0.21, 0.0), (310, 0.13, 1.7), (95, 0.31, 2.9))
    ]
    signal = 0.25 * sum(voices) + 0.02 * rng.standard_normal(len(t))
    return signal.astype(np.float32)


# ---- pure helpers -----------------------------------------------------------


def test_packed_batches_cross_owner_boundaries_in_order():
    batches = list(flight.packed_batches([3, 0, 2, 4], 4))
    assert batches == [[(0, 0), (0, 1), (0, 2), (2, 0)], [(2, 1), (3, 0), (3, 1), (3, 2)], [(3, 3)]]


def test_only_allocator_exhaustion_is_recoverable():
    class OutOfMemoryError(RuntimeError):
        pass

    assert flight.is_out_of_memory(OutOfMemoryError('CUDA out of memory. Tried to allocate'))
    try:
        try:
            raise RuntimeError('CUDA out of memory')
        except RuntimeError as inner:
            raise MemoryError('batch_size (8) is probably too large') from inner
    except MemoryError as outer:
        assert flight.is_out_of_memory(outer)
    assert not flight.is_out_of_memory(RuntimeError('CUDA error: device-side assert triggered'))
    assert not flight.is_out_of_memory(ValueError('bad shape'))


def test_shared_trunk_kill_switch_ships_on(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_SHARED_EMBEDDING_TRUNK_ENABLED', raising=False)
    assert ProviderConfig().shared_embedding_trunk is True
    for value in ('', 'true', 'True', 'on', 'yes'):
        monkeypatch.setenv('BATCH_PIPELINE_SHARED_EMBEDDING_TRUNK_ENABLED', value)
        assert provider_config().shared_embedding_trunk is True
    for value in ('false', 'FALSE', ' false '):
        monkeypatch.setenv('BATCH_PIPELINE_SHARED_EMBEDDING_TRUNK_ENABLED', value)
        assert provider_config().shared_embedding_trunk is False


def serial_embedding_double(calls):
    def get_embeddings(file, segmentation, exclude_overlap=False, hook=None):
        calls.append((file, exclude_overlap))
        return 'per-pair'

    return SimpleNamespace(get_embeddings=get_embeddings)


@pytest.mark.parametrize('version', [None, '3.4.0', '4.1.0'])
def test_shared_trunk_keeps_the_per_pair_forward_outside_the_pinned_pyannote(monkeypatch, version):
    monkeypatch.setattr(flight, '_pyannote_version', lambda: version)
    diarizer = serial_embedding_double([])
    original = diarizer.get_embeddings
    assert flight.install_shared_trunk(diarizer) is False
    assert diarizer.get_embeddings is original


def test_shared_trunk_falls_back_per_call_and_keeps_fatal_cuda_quarantine(monkeypatch):
    calls, outcomes = [], []
    diarizer = serial_embedding_double(calls)
    monkeypatch.setattr(flight, '_shared_trunk_supported', lambda model: True)
    monkeypatch.setattr(flight, 'torch', SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False)))

    def shared(model, files, binarized_list, *, exclude_overlap=None, tf32=False):
        assert tf32 is False  # Without the kernel fast path the trunk stays FP32.
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return [outcome]

    monkeypatch.setattr(flight, 'shared_trunk_embeddings', shared)
    assert flight.install_shared_trunk(diarizer) is True

    class OutOfMemoryError(RuntimeError):
        pass

    outcomes[:] = ['shared', OutOfMemoryError('CUDA out of memory'), ValueError('bad shape')]
    assert diarizer.get_embeddings({'waveform': 1}, 'seg', exclude_overlap=True) == 'shared'
    assert diarizer.get_embeddings({'waveform': 2}, 'seg', exclude_overlap=True) == 'per-pair'
    assert diarizer.get_embeddings({'waveform': 3}, 'seg') == 'per-pair'
    assert calls == [({'waveform': 2}, True), ({'waveform': 3}, False)]
    # Path-like files keep pyannote's own audio loading.
    assert diarizer.get_embeddings('unit.wav', 'seg') == 'per-pair'
    outcomes[:] = [RuntimeError('CUDA error: an illegal memory access was encountered')]
    with pytest.raises(RuntimeError, match='illegal memory access'):
        diarizer.get_embeddings({'waveform': 4}, 'seg')
    assert len(calls) == 3


# ---- real pyannote equivalence (CPU) --------------------------------------------


@pytest.fixture
def pyannote_pair(tmp_path_factory):
    # Function scope: these tests install hooks on the pipeline, so every
    # test needs a fresh, unpatched instance for its serial references.
    torch = pytest.importorskip('torch')
    pytest.importorskip('pyannote.audio')
    from pyannote.audio.core.plda import PLDA
    from pyannote.audio.core.task import Problem, Resolution, Specifications
    from pyannote.audio.models.embedding import WeSpeakerResNet34
    from pyannote.audio.models.segmentation import PyanNet
    from pyannote.audio.pipelines import SpeakerDiarization, VoiceActivityDetection

    torch.manual_seed(0)
    segmentation = PyanNet(sample_rate=RATE)
    segmentation.specifications = Specifications(
        problem=Problem.MONO_LABEL_CLASSIFICATION,
        resolution=Resolution.FRAME,
        duration=10.0,
        min_duration=10.0,
        warm_up=(0.0, 0.0),
        classes=['speaker#1', 'speaker#2', 'speaker#3'],
        powerset_max_classes=2,
        permutation_invariant=True,
    )
    segmentation.build()
    segmentation.eval()
    with torch.no_grad():
        # A random classifier is bias-dominated (one powerset class everywhere).
        # Sharpen it so local-speaker activity, counting and masks vary.
        segmentation.classifier.weight.mul_(60.0)
        segmentation.classifier.bias.zero_()
    embedding = WeSpeakerResNet34(sample_rate=RATE).eval()

    root = tmp_path_factory.mktemp('plda')
    rng = np.random.default_rng(0)
    lda = np.linalg.qr(rng.standard_normal((256, 256)))[0][:, :128]
    np.savez(root / 'xvec_transform.npz', mean1=np.zeros(256), mean2=np.zeros(128), lda=lda)
    tr = np.linalg.qr(rng.standard_normal((128, 128)))[0]
    np.savez(root / 'plda.npz', mu=np.zeros(128), tr=tr, psi=np.linspace(5.0, 0.1, 128))
    plda = PLDA(root / 'xvec_transform.npz', root / 'plda.npz')

    diarizer = SpeakerDiarization(
        segmentation=segmentation,
        embedding=embedding,
        plda=plda,
        clustering='VBxClustering',
        embedding_exclude_overlap=True,
        segmentation_batch_size=8,
        embedding_batch_size=8,
    )
    diarizer.instantiate(
        {'segmentation': {'min_duration_off': 0.0}, 'clustering': {'threshold': 0.6, 'Fa': 0.07, 'Fb': 0.8}}
    )
    # Same composition as batch_pipeline_startup.load_worker.
    vad = VoiceActivityDetection(segmentation=diarizer._segmentation.model)
    vad.instantiate({'min_duration_on': 0.0, 'min_duration_off': 0.0})
    vad._segmentation.batch_size = 8
    return torch, diarizer, vad


def test_serial_shared_trunk_matches_per_pair_pyannote(pyannote_pair):
    torch, diarizer, vad = pyannote_pair
    from diarizer.batch_pipeline_models import PyannoteDiarizer

    clips = [synthetic_audio(s, i) for i, s in enumerate((3.5, 10.0, 12.25, 21.5, 26.0))]
    files = [{'waveform': torch.from_numpy(c).unsqueeze(0), 'sample_rate': RATE} for c in clips]
    serial_diarization = [PyannoteDiarizer(diarizer)(c) for c in clips]
    # Powerset segmentation is already binary multilabel, as apply() uses it.
    binarized = [diarizer._segmentation(f) for f in files]
    serial_embeddings = [
        diarizer.get_embeddings(f, b, exclude_overlap=overlap)
        for f, b in zip(files, binarized)
        for overlap in (True, False)
    ]
    original = diarizer.get_embeddings

    assert flight.install_shared_trunk(diarizer) is True
    assert diarizer.get_embeddings is not original
    shared_embeddings = [
        diarizer.get_embeddings(f, b, exclude_overlap=overlap)
        for f, b in zip(files, binarized)
        for overlap in (True, False)
    ]
    for value, reference in zip(shared_embeddings, serial_embeddings):
        assert value.shape == reference.shape
        np.testing.assert_array_equal(np.isnan(value), np.isnan(reference))
        np.testing.assert_allclose(value, reference, rtol=0, atol=1e-4, equal_nan=True)
    assert sum(len(d['turns']) for d in serial_diarization) > 20
    assert [PyannoteDiarizer(diarizer)(c) for c in clips] == serial_diarization


# ---- serial VAD segmentation reuse ------------------------------------------


def reuse_double(monkeypatch, *, duration=10.0, step=1.0):
    # Window/step in seconds; the double's audio counts samples at RATE.
    monkeypatch.setattr(flight, 'SlidingWindow', lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setattr(flight, 'SlidingWindowFeature', lambda data, frames: SimpleNamespace(data=data, frames=frames))
    calls = []
    inference = SimpleNamespace(
        duration=duration,
        step=step,
        model=SimpleNamespace(audio=SimpleNamespace(get_num_samples=lambda seconds: int(seconds * RATE))),
    )
    diarizer = SimpleNamespace(
        _segmentation=inference,
        get_segmentations=lambda file, hook=None: calls.append(file) or 'computed',
    )
    vad = SimpleNamespace(_segmentation=SimpleNamespace(pre_aggregation_hook=lambda scores: scores.max(axis=-1)))
    reuse = flight.VadSegmentationReuse(diarizer, vad)
    return reuse, diarizer, vad, calls


def vad_scores(reuse, vad, samples, chunks):
    scores = np.random.default_rng(len(samples)).random((chunks, 589, 3)).astype(np.float32)
    with reuse.capturing(samples):
        aggregated = vad._segmentation.pre_aggregation_hook(scores)
    np.testing.assert_array_equal(aggregated, scores.max(axis=-1))  # VAD itself is unchanged
    return scores


def test_vad_segmentation_reuse_hands_the_vad_scores_to_that_waveform_only(monkeypatch):
    reuse, diarizer, vad, calls = reuse_double(monkeypatch)
    samples = synthetic_audio(12.25, 0)
    # 10s window, 1s step: 3 complete chunks plus the padded ragged tail.
    scores = vad_scores(reuse, vad, samples, 4)
    # An equal copy is a different waveform (e.g. a compacted or other unit).
    assert reuse.take(samples.copy()) is None
    feature = reuse.take(samples)
    assert feature.data is scores
    assert (feature.frames.start, feature.frames.duration, feature.frames.step) == (0.0, 10.0, 1.0)
    # Consumed once; a second diarization of the same array recomputes.
    assert reuse.take(samples) is None
    assert reuse.counts == {'reused': 1, 'shape_mismatch': 0}

    file = {'waveform': 'w', flight.VAD_SEGMENTATION_KEY: feature}
    assert diarizer.get_segmentations(file) is feature and calls == []
    plain = {'waveform': 'w'}
    assert diarizer.get_segmentations(plain) == 'computed' and calls == [plain]


def test_vad_segmentation_reuse_never_retains_scores_without_a_live_capture(monkeypatch):
    reuse, _, vad, _ = reuse_double(monkeypatch)
    samples = synthetic_audio(10.0, 1)
    # A VAD call outside capturing() (e.g. a qualification run) records nothing.
    vad._segmentation.pre_aggregation_hook(np.zeros((1, 589, 3), dtype=np.float32))
    assert reuse.take(samples) is None and reuse._scores == {}
    # Silence is forgotten explicitly; a freed waveform drops its scores.
    vad_scores(reuse, vad, samples, 1)
    reuse.forget(samples)
    assert reuse._scores == {}
    other = synthetic_audio(3.5, 2)
    vad_scores(reuse, vad, other, 1)
    assert len(reuse._scores) == 1
    del other
    assert reuse._scores == {}
    # Non-weak-referenceable inputs are never cached.
    with reuse.capturing([0.0] * RATE):
        vad._segmentation.pre_aggregation_hook(np.zeros((1, 589, 3), dtype=np.float32))
    assert reuse._scores == {}


def test_vad_segmentation_reuse_shape_mismatch_falls_back_to_pyannote(monkeypatch):
    reuse, _, vad, _ = reuse_double(monkeypatch)
    samples = synthetic_audio(21.5, 3)
    vad_scores(reuse, vad, samples, 5)  # Inference.slide would produce 13 chunks.
    assert reuse.take(samples) is None
    assert reuse.counts == {'reused': 0, 'shape_mismatch': 1}
    for seconds, chunks in ((3.5, 1), (10.0, 1), (12.0, 3), (21.5, 13)):
        assert reuse._expected_chunks(int(seconds * RATE)) == chunks


def test_vad_segmentation_reuse_kill_switch_ships_on(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_VAD_SEGMENTATION_REUSE_ENABLED', raising=False)
    assert ProviderConfig().vad_segmentation_reuse is True
    assert provider_config().vad_segmentation_reuse is True
    for value in ('false', 'FALSE', ' false '):
        monkeypatch.setenv('BATCH_PIPELINE_VAD_SEGMENTATION_REUSE_ENABLED', value)
        assert provider_config().vad_segmentation_reuse is False


def test_vad_segmentation_reuse_unsupported_models_keep_pyannote(monkeypatch):
    monkeypatch.setattr(flight, 'unsupported_reason', lambda d, v: 'same_forward_batch')
    monkeypatch.setattr(flight, 'SlidingWindowFeature', object)
    original = lambda file, hook=None: None
    diarizer = SimpleNamespace(get_segmentations=original)
    assert flight.VadSegmentationReuse.install(diarizer, SimpleNamespace()) is None
    assert diarizer.get_segmentations is original


@pytest.mark.parametrize('enabled, installs', [('true', 1), ('false', 0)])
def test_local_worker_wires_vad_segmentation_reuse(monkeypatch, enabled, installs):
    from diarizer import batch_pipeline_models as models

    marker = object()
    installed = []
    monkeypatch.setenv('BATCH_PIPELINE_VAD_SEGMENTATION_REUSE_ENABLED', enabled)
    monkeypatch.setenv('BATCH_PIPELINE_POOL_KIND', 'dedicated_batch')
    monkeypatch.setattr(models, 'pin_parakeet_decoding', lambda model, **kw: None)
    monkeypatch.setattr(models, 'install_shared_trunk', lambda d, **kw: False)
    monkeypatch.setattr(
        models.VadSegmentationReuse, 'install', classmethod(lambda cls, d, v: installed.append((d, v)) or marker)
    )
    pyannote_model, vad_model = object(), object()
    worker = models.create_local_worker(
        fetch_audio=lambda item: b'',
        persist_result=lambda item, payload: '',
        vad_model=vad_model,
        parakeet_model=object(),
        pyannote_model=pyannote_model,
    )
    assert installed == [(pyannote_model, vad_model)] * installs
    expected = marker if installs else None
    assert worker.vad.segmentation_reuse is expected
    assert worker.diarize.segmentation_reuse is expected


def test_vad_segmentation_reuse_matches_serial_pyannote_exactly(pyannote_pair):
    _, diarizer, vad = pyannote_pair
    from diarizer.batch_pipeline_models import PyannoteDiarizer, PyannoteVAD

    # Below one window, exact window multiple, ragged tails and multi-batch units.
    clips = [synthetic_audio(s, i) for i, s in enumerate((3.5, 10.0, 12.25, 21.5))]
    serial_vad = [PyannoteVAD(vad)(c) for c in clips]
    serial = [PyannoteDiarizer(diarizer)(c) for c in clips]
    assert sum(len(d['turns']) for d in serial) > 20

    reuse = flight.VadSegmentationReuse.install(diarizer, vad)
    assert reuse is not None
    reuse_vad = PyannoteVAD(vad, segmentation_reuse=reuse)
    reuse_diarizer = PyannoteDiarizer(diarizer, segmentation_reuse=reuse)
    assert [reuse_vad(c) for c in clips] == serial_vad
    assert [reuse_diarizer(c) for c in clips] == serial
    assert reuse.counts == {'reused': sum(1 for spans in serial_vad if spans), 'shape_mismatch': 0}
    # A compacted (new) waveform still runs pyannote's own segmentation.
    tail = clips[3][: 15 * RATE].copy()
    assert reuse_diarizer(tail) == PyannoteDiarizer(diarizer)(tail)
    assert reuse.counts['reused'] == sum(1 for spans in serial_vad if spans)
