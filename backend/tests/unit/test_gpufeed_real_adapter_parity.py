"""Compare PipelineWorker directly with the Go scheduler and real Unix socket codec."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
from types import SimpleNamespace

import numpy as np
import pytest

from diarizer import inference_worker as ipc
from diarizer.batch_pipeline import PipelineWorker, is_fatal_cuda_error
from utils.batch_pipeline.contracts import FailedWork, Priority, WorkItem, WorkResult
from utils.batch_pipeline.errors import FatalGpuError


class BatchPipelineModels:
    """Stub only model forwards. Keep actual windowing, VAD evidence and disposition."""

    def vad(self, samples):
        if not samples.any():
            return []
        assert samples.dtype == np.float32 and samples[1:3].tolist() == [-1, 32767 / 32768]
        if samples[0] == 4 / 32768:
            raise RuntimeError('CUDA out of memory: private detail')
        return [(0.0, 2.0)]

    def transcribe_batch(self, windows):
        if windows[0][0] == 3 / 32768:
            raise RuntimeError('retryable model error')
        return [[{'word': 'hello', 'timestamp': [0.1, 0.3]}, {'word': 'world', 'timestamp': [1.2, 1.5]}]]

    def diarize(self, samples):
        return {
            'turns': [
                {'start': 0.0, 'end': 1.0, 'speaker': 'SPEAKER_00'},
                {'start': 1.0, 'end': 2.0, 'speaker': 'SPEAKER_01'},
            ]
        }

    def build(self, decode, persist):
        return PipelineWorker(
            decode=decode,
            persist=persist,
            language_of=lambda _: 'en',
            vad=self.vad,
            words_providers={'parakeet': self},
            diarizers={'pyannote': self.diarize},
            io_concurrency=1,
        )


@pytest.fixture
def models(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_SHORT_SPEECH_SINGLE_ENABLED', 'false')
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    monkeypatch.setenv('HF_HUB_OFFLINE', '1')
    return BatchPipelineModels()


def direct(models, unit):
    pcm = np.zeros(32000, dtype='<i2')
    if unit != 2:
        pcm[:3] = [unit, -32768, 32767]
    payload = {}

    def collect(_, result):
        payload.update(result)
        return 'memory:direct'

    runner = models.build(lambda _: pcm.astype(np.float32) / 32768, collect)
    item = WorkItem(
        str(unit),
        str(unit),
        0,
        f'memory:{unit}',
        2,
        Priority.FRESH,
        unit_kind='capture_span',
        requires_compute_admission=True,
    )
    (result,) = runner.process_batch([item], authorize_dispatch=lambda ids: dict.fromkeys(ids))
    if isinstance(result, FailedWork):
        return {
            'outcome': 'fail',
            'evidence': {
                'measured_held_vad_speech_seconds': result.measured_held_vad_speech_seconds,
                'worker_vad_receipt': result.worker_vad_receipt,
            },
        }
    assert isinstance(result, WorkResult)
    return {
        'outcome': result.outcome,
        'payload': payload,
        'language_receipt': result.language_receipt,
        'worker_image_digest': result.worker_image_digest,
    }


def consumer(listener):
    conn, _ = listener.accept()
    with conn:
        conn.settimeout(15)
        runner = ipc.RealRunner()
        try:
            ipc.serve(conn, runner)
        except EOFError:
            return 'drained'
        return 'retired'


def test_paired_real_adapter_over_go_feed(models, monkeypatch):
    go = shutil.which('go')
    if not go:
        pytest.skip('cross-language loopback requires Go')
    builds = []

    def load(artifacts, **settings):
        builds.append(settings)
        return models.build(lambda _: pytest.fail('storage reached'), artifacts.persist_result)

    cuda = SimpleNamespace(device_count=lambda: 1, is_bf16_supported=lambda: True)
    monkeypatch.setattr(ipc.startup, 'torch', SimpleNamespace(cuda=cuda))
    monkeypatch.setattr(ipc.startup, 'load_local_worker', load)
    monkeypatch.setenv('BATCH_PIPELINE_MODEL_BATCH_SIZE', '8')
    with pytest.raises(FatalGpuError) as error:
        direct(models, 4)
    assert is_fatal_cuda_error(error.value)
    expected = [direct(models, unit) for unit in (1, 2, 3, 5)]
    assert [row['outcome'] for row in expected] == ['success', 'silence', 'fail', 'success']
    assert expected[0]['payload']['words'][1]['timestamp'] == [1.2, 1.5]
    assert expected[0]['payload']['diarization']['turns'][1]['speaker'] == 'SPEAKER_01'
    assert expected[1]['payload']['speech_seconds'] == 0
    assert expected[2]['evidence']['worker_vad_receipt']['speech_samples'] == 32000
    with tempfile.TemporaryDirectory(dir='/tmp') as directory, socket.socket(socket.AF_UNIX) as listener:
        path = directory + '/feed.sock'
        listener.bind(path)
        listener.listen(2)
        listener.settimeout(120)
        with ThreadPoolExecutor(max_workers=2) as pool:
            consumers = [pool.submit(consumer, listener) for _ in range(2)]
            result = subprocess.run(
                [go, 'test', '-count=1', '-v', '-run', '^TestRealRunnerBridge$', './internal/adapters/gpuipc'],
                cwd=Path(__file__).resolve().parents[3] / 'backend-go',
                env={**os.environ, 'GPUFEED_TEST_SOCKET': path},
                capture_output=True,
                text=True,
                timeout=120,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            assert sorted(task.result() for task in consumers) == ['drained', 'retired']
    assert builds == [{'device': 'cuda:0', 'dtype': 'bfloat16', 'model_batch_size': 8}] * 2
    actual = json.loads(next(line for line in result.stdout.splitlines() if line.startswith('[{')))
    for row in actual:
        timings = row.pop('phase_seconds')
        assert timings.keys() == {'chain_vad_phase', 'chain_asr_phase', 'chain_assemble_phase', 'chain_diarize_phase'}
        assert all(seconds >= 0 for seconds in timings.values())
    assert actual == expected


def test_local_replay_requires_declared_language_and_cannot_accept_checked_work(models):
    runner = ipc.RealRunner(language='en', build_worker=models.build)
    silent = np.zeros(32000, dtype=np.float32)
    assert runner.infer(1, silent)['outcome'] == 'silence'
    with pytest.raises(ValueError, match='enforcement'):
        runner.checked(2, silent, {}, None)
    with pytest.raises(ValueError, match='language'):
        ipc.RealRunner(build_worker=models.build).infer(3, silent)


def test_dispatch_refusal_prevents_asr_and_publication(models, monkeypatch):
    calls = []
    monkeypatch.setattr(models, 'transcribe_batch', lambda _: calls.append('asr'))
    runner = ipc.RealRunner(build_worker=models.build)
    samples = np.zeros(32000, dtype=np.float32)
    samples[1:3] = [-1, 32767 / 32768]
    client, server = socket.socketpair()
    with client, server:
        client.settimeout(2)
        server.settimeout(2)
        ipc.respond(client, ipc.CANCEL, 7)
        result = runner.checked(7, samples, {'language': 'en', 'language_receipt_enabled': False}, server)
        assert ipc.header(client) == (0, ipc.RECHECK, 7)
    assert result['outcome'] == 'defer' and 'payload' not in result
    assert not calls
