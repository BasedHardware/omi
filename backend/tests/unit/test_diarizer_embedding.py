"""Tests for diarizer embedding.py"""

import io
import importlib.util
import sys
import threading
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, mock_open, patch
import wave

import numpy as np
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]
MODULE_PATH = BACKEND_DIR / "diarizer" / "embedding.py"


def _load_module():
    fake_torch = ModuleType("torch")
    fake_torch.cuda = SimpleNamespace(is_available=lambda: False)
    fake_torch.device = lambda value: value

    fake_torchaudio = ModuleType("torchaudio")
    fake_torchaudio.info = MagicMock()
    fake_torchaudio.load = MagicMock(return_value=("waveform", 16000))

    fake_fastapi = ModuleType("fastapi")

    class HTTPException(Exception):
        def __init__(self, status_code, detail=None):
            self.status_code = status_code
            self.detail = detail

    fake_fastapi.HTTPException = HTTPException
    fake_fastapi.UploadFile = object

    class _FakeModel:
        @classmethod
        def from_pretrained(cls, *args, **kwargs):
            return cls()

    class _FakeInference:
        def __init__(self, *args, **kwargs):
            pass

        def to(self, device):
            self.device = device

        def __call__(self, value):
            return np.array([0.1, 0.2], dtype=np.float32)

    fake_pyannote = ModuleType("pyannote")
    fake_pyannote_audio = ModuleType("pyannote.audio")
    fake_pyannote_audio.Model = _FakeModel
    fake_pyannote_audio.Inference = _FakeInference

    with patch.dict(
        sys.modules,
        {
            "torch": fake_torch,
            "torchaudio": fake_torchaudio,
            "fastapi": fake_fastapi,
            "pyannote": fake_pyannote,
            "pyannote.audio": fake_pyannote_audio,
        },
    ):
        spec = importlib.util.spec_from_file_location("test_diarizer_embedding_full", MODULE_PATH)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module


def test_get_audio_duration_from_file_wave_success():
    mod = _load_module()
    mock_wave = MagicMock()
    mock_wave.getframerate.return_value = 16000
    mock_wave.getnframes.return_value = 32000

    with patch.object(mod.wave, "open", MagicMock(return_value=MagicMock(__enter__=MagicMock(return_value=mock_wave)))):
        duration = mod._get_audio_duration_from_file("dummy.wav")
        assert duration == 2.0


def test_get_audio_duration_from_file_wave_zero_framerate():
    mod = _load_module()
    mock_wave = MagicMock()
    mock_wave.getframerate.return_value = 0

    with patch.object(mod.wave, "open", MagicMock(return_value=MagicMock(__enter__=MagicMock(return_value=mock_wave)))):
        duration = mod._get_audio_duration_from_file("dummy.wav")
        assert duration == 0.0


def test_get_audio_duration_from_file_fallback_to_torchaudio(monkeypatch):
    mod = _load_module()
    # wave.open raises wave.Error
    monkeypatch.setattr(mod.wave, "open", MagicMock(side_effect=wave.Error))

    mock_info = SimpleNamespace(sample_rate=16000, num_frames=48000)
    mod.torchaudio.info.return_value = mock_info

    duration = mod._get_audio_duration_from_file("dummy.mp3")
    assert duration == 3.0
    mod.torchaudio.info.assert_called_once_with("dummy.mp3")


def test_get_audio_duration_from_file_fallback_zero_sample_rate(monkeypatch):
    mod = _load_module()
    monkeypatch.setattr(mod.wave, "open", MagicMock(side_effect=wave.Error))

    mock_info = SimpleNamespace(sample_rate=0, num_frames=48000)
    mod.torchaudio.info.return_value = mock_info

    duration = mod._get_audio_duration_from_file("dummy.mp3")
    assert duration == 0.0


def test_get_audio_duration_from_file_all_fail(monkeypatch):
    mod = _load_module()
    monkeypatch.setattr(mod.wave, "open", MagicMock(side_effect=wave.Error))
    mod.torchaudio.info.side_effect = Exception("failed")

    duration = mod._get_audio_duration_from_file("dummy.mp3")
    assert duration == 0.0


def test_validate_audio_duration_success():
    mod = _load_module()
    mod.MIN_EMBEDDING_AUDIO_DURATION = 0.5
    with patch.object(mod, "_get_audio_duration_from_file", return_value=1.0):
        mod._validate_audio_duration("dummy.wav")  # Should not raise


def test_validate_audio_duration_too_short():
    mod = _load_module()
    mod.MIN_EMBEDDING_AUDIO_DURATION = 0.5
    with patch.object(mod, "_get_audio_duration_from_file", return_value=0.2):
        with pytest.raises(mod.HTTPException) as exc:
            mod._validate_audio_duration("dummy.wav")
        assert exc.value.status_code == 422
        assert exc.value.detail["error"] == "audio_too_short"


def test_embedding_endpoint_success():
    mod = _load_module()
    mod._validate_audio_duration = MagicMock()
    mod._load_audio_for_inference = MagicMock(return_value={"waveform": "wf", "sample_rate": 16000})
    mod.embedding_inference = MagicMock(return_value=np.array([1.1, 2.2], dtype=np.float32))

    upload = SimpleNamespace(filename="test.wav", file=io.BytesIO(b"data"))

    with patch("builtins.open", mock_open()):
        with patch.object(mod.os.path, "exists", return_value=True):
            with patch.object(mod.os, "remove"):
                result = mod.embedding_endpoint(upload)

    np.testing.assert_allclose(result, [1.1, 2.2], rtol=1e-5)
    mod.embedding_inference.assert_called_once_with({"waveform": "wf", "sample_rate": 16000})


def test_embedding_endpoint_v2_success():
    mod = _load_module()
    mod._validate_audio_duration = MagicMock()
    mod._load_audio_for_inference = MagicMock(return_value={"waveform": "wf", "sample_rate": 16000})
    mod.embedding_inference_v2 = MagicMock(return_value=np.array([3.3, 4.4], dtype=np.float32))

    upload = SimpleNamespace(filename="test_v2.wav", file=io.BytesIO(b"data"))

    with patch("builtins.open", mock_open()):
        with patch.object(mod.os.path, "exists", return_value=True):
            with patch.object(mod.os, "remove") as mock_remove:
                result = mod.embedding_endpoint_v2(upload)
                mock_remove.assert_called_once()

    np.testing.assert_allclose(result, [3.3, 4.4], rtol=1e-5)
    mod.embedding_inference_v2.assert_called_once_with({"waveform": "wf", "sample_rate": 16000})


def test_initialize_embeddings():
    mod = _load_module()
    mod._get_inference = MagicMock()

    # Test batch_only=False
    mod.initialize_embeddings(batch_only=False)
    assert mod._get_inference.call_count == 2
    mod._get_inference.assert_any_call(1)
    mod._get_inference.assert_any_call(2)

    mod._get_inference.reset_mock()

    # Test batch_only=True
    mod.initialize_embeddings(batch_only=True)
    mod._get_inference.assert_called_once_with(2)


def test_embedding_inference():
    mod = _load_module()
    mock_inference = MagicMock(return_value="mock_result_1")
    mod._get_inference = MagicMock(return_value=mock_inference)

    audio = {"waveform": "wf", "sample_rate": 16000}
    result = mod.embedding_inference(audio)

    mod._get_inference.assert_called_once_with(1)
    mock_inference.assert_called_once_with(audio)
    assert result == "mock_result_1"


def test_embedding_inference_v2():
    mod = _load_module()
    mock_inference = MagicMock(return_value="mock_result_2")
    mod._get_inference = MagicMock(return_value=mock_inference)

    audio = {"waveform": "wf", "sample_rate": 16000}
    result = mod.embedding_inference_v2(audio)

    mod._get_inference.assert_called_once_with(2)
    mock_inference.assert_called_once_with(audio)
    assert result == "mock_result_2"


def test_load_audio_for_inference():
    mod = _load_module()
    mod.torchaudio.load.return_value = ("mock_wf", 48000)

    result = mod._load_audio_for_inference("dummy.wav")

    mod.torchaudio.load.assert_called_once_with("dummy.wav")
    assert result == {"waveform": "mock_wf", "sample_rate": 48000}


def test_get_inference():
    mod = _load_module()

    # We need to clear the lru_cache since we'll be mocking things
    mod._get_inference.cache_clear()

    with patch.object(mod.torch, 'device') as mock_device, patch.object(
        mod.torch.cuda, 'is_available', return_value=True
    ), patch.object(mod.Model, 'from_pretrained') as mock_from_pretrained, patch.object(
        mod.os, 'getenv', return_value="fake_token"
    ):

        # Call with version 1
        inference = mod._get_inference(1)

        mock_device.assert_called_once_with("cuda")
        mock_from_pretrained.assert_called_once_with("pyannote/embedding", token="fake_token")

        mock_from_pretrained.reset_mock()

        # Call with version 2
        inference_v2 = mod._get_inference(2)

        mock_from_pretrained.assert_called_once_with(
            "pyannote/wespeaker-voxceleb-resnet34-LM",
            revision="837717ddb9ff5507820346191109dc79c958d614",
            token="fake_token",
        )


def test_get_inference_cpu():
    mod = _load_module()

    # We need to clear the lru_cache since we'll be mocking things
    mod._get_inference.cache_clear()

    with patch.object(mod.torch, 'device') as mock_device, patch.object(
        mod.torch.cuda, 'is_available', return_value=False
    ), patch.object(mod.Model, 'from_pretrained') as mock_from_pretrained, patch.object(
        mod.os, 'getenv', return_value="fake_token"
    ):

        # Call with version 1
        inference = mod._get_inference(1)

        mock_device.assert_called_once_with("cpu")


_EMBEDDING_UPLOAD_LIMIT = 50 * 1024 * 1024
_EMBEDDING_ENDPOINTS = [
    ('embedding_endpoint', 'embedding_inference'),
    ('embedding_endpoint_v2', 'embedding_inference_v2'),
]


@pytest.mark.parametrize('infer_name', ['embedding_inference', 'embedding_inference_v2'])
def test_same_version_inference_serializes(infer_name):
    mod = _load_module()
    guard = threading.Lock()
    active, peaks = [], []

    def fake_inference(_audio):
        with guard:
            active.append(1)
            peaks.append(len(active))
        time.sleep(0.05)
        with guard:
            active.pop()

    mod._get_inference = lambda _version: fake_inference
    start = threading.Barrier(2)
    infer = getattr(mod, infer_name)

    def run():
        start.wait()
        infer({})

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(peaks) == 2
    assert max(peaks) == 1


def test_v1_and_v2_inference_run_concurrently():
    mod = _load_module()
    inside = threading.Barrier(2, timeout=2.0)

    def fake_inference(_audio):
        inside.wait()
        return 'ok'

    mod._get_inference = lambda _version: fake_inference
    errors = []

    def run(infer):
        try:
            infer({})
        except Exception as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=run, args=(infer,)) for infer in (mod.embedding_inference, mod.embedding_inference_v2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert errors == []


def _prepare_upload_endpoint(mod, inference_name):
    mod._validate_audio_duration = MagicMock()
    mod._load_audio_for_inference = MagicMock(return_value={})
    inference = MagicMock(return_value=np.array([1.0], dtype=np.float32))
    setattr(mod, inference_name, inference)
    return inference


@pytest.mark.parametrize('endpoint,inference_name', _EMBEDDING_ENDPOINTS)
def test_oversized_upload_is_rejected_and_removed(tmp_path, monkeypatch, endpoint, inference_name):
    mod = _load_module()
    inference = _prepare_upload_endpoint(mod, inference_name)
    monkeypatch.chdir(tmp_path)
    (tmp_path / '_temp').mkdir()
    upload = SimpleNamespace(filename='big.wav', file=io.BytesIO(bytes(_EMBEDDING_UPLOAD_LIMIT + 1)))

    with pytest.raises(mod.HTTPException) as exc:
        getattr(mod, endpoint)(upload)

    assert exc.value.status_code == 413
    assert exc.value.detail == 'Audio file exceeds maximum size of 50 MiB'
    assert list((tmp_path / '_temp').iterdir()) == []
    inference.assert_not_called()


@pytest.mark.parametrize('endpoint,inference_name', _EMBEDDING_ENDPOINTS)
@pytest.mark.parametrize('size', [1024, _EMBEDDING_UPLOAD_LIMIT])
def test_upload_within_limit_reaches_inference(tmp_path, monkeypatch, endpoint, inference_name, size):
    mod = _load_module()
    inference = _prepare_upload_endpoint(mod, inference_name)
    monkeypatch.chdir(tmp_path)
    (tmp_path / '_temp').mkdir()
    upload = SimpleNamespace(filename='ok.wav', file=io.BytesIO(bytes(size)))

    assert getattr(mod, endpoint)(upload) == [1.0]
    inference.assert_called_once_with({})
    assert list((tmp_path / '_temp').iterdir()) == []
