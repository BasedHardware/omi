"""Diarizer embedding inference is serialized and uploads are size-bounded."""

import io
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from tests.unit.test_diarizer_embedding import _load_module

LIMIT = 50 * 1024 * 1024
ENDPOINTS = [('embedding_endpoint', 'embedding_inference'), ('embedding_endpoint_v2', 'embedding_inference_v2')]


def test_v1_and_v2_inference_never_overlap():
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

    def run(infer):
        start.wait()
        infer({})

    threads = [
        threading.Thread(target=run, args=(infer,)) for infer in (mod.embedding_inference, mod.embedding_inference_v2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(peaks) == 2
    assert max(peaks) == 1


def _prepare(mod, inference_name):
    mod._validate_audio_duration = MagicMock()
    mod._load_audio_for_inference = MagicMock(return_value={})
    inference = MagicMock(return_value=np.array([1.0], dtype=np.float32))
    setattr(mod, inference_name, inference)
    return inference


@pytest.mark.parametrize('endpoint,inference_name', ENDPOINTS)
def test_oversized_upload_is_rejected_and_removed(tmp_path, monkeypatch, endpoint, inference_name):
    mod = _load_module()
    inference = _prepare(mod, inference_name)
    monkeypatch.chdir(tmp_path)
    (tmp_path / '_temp').mkdir()
    upload = SimpleNamespace(filename='big.wav', file=io.BytesIO(bytes(LIMIT + 1)))

    with pytest.raises(mod.HTTPException) as exc:
        getattr(mod, endpoint)(upload)

    assert exc.value.status_code == 413
    assert exc.value.detail == 'Audio file exceeds maximum size of 50 MiB'
    assert list((tmp_path / '_temp').iterdir()) == []
    inference.assert_not_called()


@pytest.mark.parametrize('endpoint,inference_name', ENDPOINTS)
@pytest.mark.parametrize('size', [1024, LIMIT])
def test_upload_within_limit_reaches_inference(tmp_path, monkeypatch, endpoint, inference_name, size):
    mod = _load_module()
    inference = _prepare(mod, inference_name)
    monkeypatch.chdir(tmp_path)
    (tmp_path / '_temp').mkdir()
    upload = SimpleNamespace(filename='ok.wav', file=io.BytesIO(bytes(size)))

    assert getattr(mod, endpoint)(upload) == [1.0]
    inference.assert_called_once_with({})
    assert list((tmp_path / '_temp').iterdir()) == []
