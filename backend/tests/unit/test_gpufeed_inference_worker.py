from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
import socket
import struct
import threading
from unittest.mock import Mock

import numpy as np
import pytest

from diarizer import inference_worker as worker
from diarizer.batch_pipeline import PipelineWorker, is_fatal_cuda_error
from utils.batch_pipeline.contracts import Priority, WorkItem


def send(conn, unit):
    data = struct.pack('!I', 0) + struct.pack('<hhh', -32768, 0, 32767)
    conn.sendall(worker.HEADER.pack(9 + len(data), worker.WORK, unit) + data)


def test_pcm_cancel_drains_and_fatal_exits_without_error_text():
    entered, release = threading.Event(), threading.Event()

    class Probe:
        def infer(self, unit, samples):
            assert samples.dtype == np.float32
            assert samples.tolist() == [-1, 0, 32767 / 32768]
            if unit == 1:
                entered.set()
                assert release.wait(3)
            if unit == 3:
                raise RuntimeError('cuda out of memory: private detail')
            return {'samples': len(samples)}

        fatal = staticmethod(is_fatal_cuda_error)

    client, server = socket.socketpair()
    with ThreadPoolExecutor(max_workers=1) as pool, server, client:
        client.settimeout(5)
        server.settimeout(5)
        task = pool.submit(worker.serve, server, Probe())
        send(client, 1)
        assert entered.wait(3)
        worker.respond(client, worker.CANCEL, 1)
        release.set()
        assert worker.header(client) == (0, worker.CANCELLED, 1)
        send(client, 2)
        size, kind, unit = worker.header(client)
        assert (kind, unit) == (worker.RESULT, 2)
        assert json.loads(worker.read_exact(client, size))['result'] == {'samples': 3}
        worker.respond(client, worker.CANCEL, 2)  # crossed the previous reply
        send(client, 3)
        assert worker.header(client) == (0, worker.FATAL, 3)
        task.result(timeout=3)


@pytest.mark.parametrize('length', [8, 12, 14, worker.MAX_PCM + 14])
def test_invalid_frame_rejected_before_allocation(length):
    client, server = socket.socketpair()
    with server, client:
        server.settimeout(1)
        client.sendall(worker.HEADER.pack(length, worker.WORK, 1))
        with pytest.raises(ValueError):
            worker.serve(server, worker.Sim())


def test_real_pipeline_worker_preserves_model_contract(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_SHORT_SPEECH_SINGLE_ENABLED', 'false')
    item = WorkItem('unit', 'owner', 100, 'memory:unit', 2, Priority.FRESH)
    words = Mock()
    words.transcribe_batch.return_value = [[{'word': 'hello', 'timestamp': [0.1, 0.2]}]]
    diarize = Mock(return_value={'turns': []})
    build = partial(
        PipelineWorker,
        language_of=lambda _: 'en',
        vad=lambda _: [(0, 2)],
        words_providers={'parakeet': words},
        diarizers={'pyannote': diarize},
        io_concurrency=1,
    )
    runner = worker.PipelineRunner(build, lambda _: item, lambda _: {}, is_fatal_cuda_error)
    samples = np.ones(32000, dtype=np.float32)
    result = runner.infer(1, samples)
    assert result['outcome'] == 'success'
    assert result['payload']['words'][0]['word'] == 'hello'
    words.transcribe_batch.assert_called_once()
    diarize.assert_called_once()
    assert runner.samples is runner.item is runner.payload is None
    with pytest.raises(ValueError):
        runner.infer(1, samples[:-1])
