from concurrent.futures import ThreadPoolExecutor
from functools import partial
from types import SimpleNamespace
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
    assert not runner.inputs and not runner.payloads
    with pytest.raises(ValueError):
        runner.infer(1, samples[:-1])


def test_flight_one_model_call_mixed_results_and_crossed_cancel(monkeypatch):
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    entered, release = threading.Event(), threading.Event()
    calls = []

    def build(*, decode, persist):
        def process_batch(items, *, authorize_dispatch):
            calls.append([item.segment_id for item in items])
            assert [runner.worker.language_of(item) for item in items] == ['de', 'en'] * 4
            for item in items:
                assert decode(item).tolist() == [int(item.segment_id) / 32768]
            entered.set()
            assert release.wait(3)
            assert authorize_dispatch({'1', '2', '3'}) == {'1': None, '3': None}
            results = []
            for item in reversed(items):
                if item.segment_id == '4':
                    continue  # Missing terminal result must not shift its neighbors.
                if item.segment_id == '5':
                    results.append(worker.FailedWork('5', 0.5, None))
                    continue
                persist(item, {'id': item.segment_id})
                results.append(worker.WorkResult(item.segment_id, 'memory:only', 'success'))
            return results

        return SimpleNamespace(process_batch=process_batch, timings=SimpleNamespace())

    runner = worker.RealRunner(build_worker=build)
    client, server = socket.socketpair()
    with ThreadPoolExecutor(max_workers=1) as pool, server, client:
        client.settimeout(5)
        server.settimeout(5)
        task = pool.submit(worker.serve, server, runner)
        worker.respond(client, worker.FLIGHT, 8)
        for unit in range(1, 9):
            hints = json.dumps({'language': 'de' if unit % 2 else 'en', 'language_receipt_enabled': False}).encode()
            worker.respond(
                client, worker.CHECKED_WORK, unit, struct.pack('!I', len(hints)) + hints + struct.pack('<h', unit)
            )
        assert entered.wait(3)
        worker.respond(client, worker.CANCEL, 2)
        release.set()
        for unit in (1, 3):
            assert worker.header(client) == (0, worker.RECHECK, unit)
            worker.respond(client, worker.GRANTED, unit)
        for unit in range(1, 9):
            size, kind, actual = worker.header(client)
            assert actual == unit
            if unit in (2, 4):
                assert (size, kind) == (0, worker.CANCELLED if unit == 2 else worker.FAILED)
                continue
            assert kind == worker.RESULT
            reply = json.loads(worker.read_exact(client, size))
            assert (reply['busy_ns'] > 0) == (unit == 1)
            if unit == 5:
                assert reply['result']['outcome'] == 'fail'
            else:
                assert reply['result']['payload'] == {'id': str(unit)}
        worker.respond(client, worker.CANCEL, 1)
        client.shutdown(socket.SHUT_WR)
        with pytest.raises(EOFError):
            task.result(timeout=3)
    assert calls == [list('12345678')]
    assert not runner.inputs and not runner.payloads and not runner.languages


@pytest.mark.parametrize('count', [1, 9])
def test_flight_count_bounds(count):
    client, server = socket.socketpair()
    with client, server:
        worker.respond(client, worker.FLIGHT, count)
        with pytest.raises(ValueError, match='flight count'):
            worker.serve(server, worker.Sim())


def test_flight_pcm_budget_and_duplicate_handles(monkeypatch):
    monkeypatch.setattr(worker, 'MAX_PCM', 10)
    for unit in (1, 2):
        client, server = socket.socketpair()
        with client, server:
            worker.respond(client, worker.FLIGHT, 2)
            send(client, 1)
            send(client, unit)
            with pytest.raises(ValueError):
                worker.serve(server, worker.Sim())
