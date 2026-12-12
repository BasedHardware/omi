"""Single-flight UDS consumer. Start one process per independent MPS client."""

import argparse
import json
import os
import select
import socket
import struct
import time
from types import SimpleNamespace
from typing import Protocol

import numpy as np

# The isolated simulator is launched by filename with -I and only needs NumPy.
# Real mode runs as a module in the joint image with its offline model cache.
if __package__:
    from prometheus_client import Histogram

    from config.stt_cap_dispatch import offline_admission_enabled
    from diarizer import batch_pipeline_startup as startup
    from diarizer.batch_pipeline import is_fatal_cuda_error
    from utils.batch_pipeline.contracts import (
        FailedWork,
        HeldWork,
        Priority,
        RecoveryWork,
        ValidationFailureWork,
        WorkItem,
        WorkResult,
    )

WORK, CANCEL, RESULT, CANCELLED, FAILED, FATAL, CHECKED_WORK, RECHECK, GRANTED = range(1, 10)
HEADER = struct.Struct('!IBQ')
MAX_PCM = 1800 * 32000
MAX_RESULT = 4 << 20


class Runner(Protocol):
    def infer(self, unit: int, samples: np.ndarray) -> dict: ...

    def fatal(self, error: Exception) -> bool: ...


class PipelineRunner:
    """Bind a process-local PipelineWorker factory with the existing pinned
    ParakeetWords/PyannoteVAD/PyannoteDiarizer adapters. The caller resolves
    opaque handles to authenticated WorkItems and supplies the chain's actual
    per-dispatch policy. No default grants, model loading or publication here.
    """

    def __init__(self, build_worker, resolve, authorize_dispatch, is_fatal_cuda_error):
        self.resolve = resolve
        self.authorize_dispatch = authorize_dispatch
        self.fatal = is_fatal_cuda_error
        self.worker = build_worker(decode=self._decode, persist=self._collect)
        self.item = self.samples = self.payload = None

    def _decode(self, item):
        if item is not self.item:
            raise ValueError('unexpected decode')
        return self.samples

    def _collect(self, item, payload):
        if item is not self.item:
            raise ValueError('unexpected result')
        self.payload = payload
        return 'memory:gpufeed'

    def infer(self, unit, samples):
        return self.run(self.resolve(unit), samples, self.authorize_dispatch)

    def run(self, item, samples, authorize_dispatch):
        if item.live_receipt_overlap_samples or round(item.duration_seconds * 16000) != len(samples):
            raise ValueError('unsupported or mismatched input')
        self.item, self.samples = item, samples
        try:
            results = self.worker.process_batch([item], authorize_dispatch=authorize_dispatch)
            if len(results) != 1 or results[0].segment_id != item.segment_id:
                raise RuntimeError('invalid runner response')
            return disposition(results[0], self.payload)
        finally:
            self.item = self.samples = self.payload = None


def disposition(result, payload):
    if isinstance(result, WorkResult) and payload is not None:
        return {
            'outcome': result.outcome,
            'payload': payload,
            'language_receipt': result.language_receipt,
            'worker_image_digest': result.worker_image_digest,
        }
    if isinstance(result, HeldWork):
        return {'outcome': 'defer', 'retry_after_s': result.retry_after, 'held_reason': result.reason}
    if not isinstance(result, (FailedWork, RecoveryWork, ValidationFailureWork)):
        raise RuntimeError('unknown worker disposition')
    evidence = {
        'measured_held_vad_speech_seconds': result.measured_held_vad_speech_seconds,
        'worker_vad_receipt': result.worker_vad_receipt,
    }
    if isinstance(result, (ValidationFailureWork, RecoveryWork)):
        stage = result.stage if isinstance(result, ValidationFailureWork) else 'assemble_words'
        evidence['worker_failure'] = {'stage': stage, 'reason': result.reason}
    if isinstance(result, RecoveryWork):
        evidence.update(quarantine=True, padded_retry=result.padded_retry)
    return {'outcome': 'fail', 'evidence': evidence}


def build_real_worker(*, decode, persist):
    if os.environ.get('HF_HUB_OFFLINE') != '1':
        raise RuntimeError('real inference requires a prewarmed offline cache')
    if startup.torch is None or startup.torch.cuda.device_count() != 1 or not startup.torch.cuda.is_bf16_supported():
        raise RuntimeError('one visible BF16 CUDA GPU required')
    # load_worker also probes Kubernetes. Use its model-only composition instead.
    model = startup.load_local_worker(
        SimpleNamespace(persist_result=persist),
        device='cuda:0',
        dtype='bfloat16',
        model_batch_size=startup._model_batch_size_override(),
    )
    model.decode = decode
    return model


class RealRunner(PipelineRunner):
    """One model owner per process. No artifact client, token or user identity."""

    def __init__(self, *, language=None, build_worker=build_real_worker):
        self.local_language = language
        self.language = None
        super().__init__(build_worker, None, None, is_fatal_cuda_error)
        self.worker.language_of = lambda _: self.language
        self.worker.stream_of = lambda _: None

    def infer(self, unit, samples):
        if not self.local_language:
            raise ValueError('local corpus language required')
        return self._execute(unit, samples, self.local_language, False, None)

    def checked(self, unit, samples, hints, conn):
        if self.local_language or not offline_admission_enabled(str(unit), 'batch'):
            raise ValueError('checked dispatch requires enforcement')

        def authorize(required):
            if required != {str(unit)}:
                return {}
            respond(conn, RECHECK, unit)
            if header(conn) != (0, GRANTED, unit):
                return {}
            return {str(unit): None}

        return self._execute(unit, samples, hints['language'], hints['language_receipt_enabled'], authorize)

    def _execute(self, unit, samples, language, receipt, authorize):
        item = WorkItem(
            str(unit),
            str(unit),
            0,
            f'memory:{unit}',
            len(samples) / 16000,
            Priority.FRESH,
            unit_kind='capture_span',
            shadow=authorize is None,
            requires_compute_admission=authorize is not None,
            language_receipt_enabled=receipt or None,
        )
        # Use the pipeline's existing phase boundaries. No extra CUDA sync or model wrappers.
        histogram = Histogram('gpufeed_seconds', 'Per-unit stage wall time', ['stage'], registry=None)
        self.worker.timings.duration = histogram
        self.language = language
        try:
            result = self.run(item, samples, authorize)
            result['phase_seconds'] = {
                sample.labels['stage']: sample.value
                for metric in histogram.collect()
                for sample in metric.samples
                if sample.name.endswith('_sum') and sample.labels['stage'].startswith('chain_')
            }
            return result
        finally:
            self.language = None


class Sim:
    def infer(self, unit, samples):
        for seconds in (0.10, 0.34, 0.29):
            time.sleep(seconds)
        return {'samples': len(samples)}

    def fatal(self, error):
        return False


def read_exact(conn, size):
    data = bytearray(size)
    view = memoryview(data)
    while view:
        count = conn.recv_into(view)
        if not count:
            raise EOFError
        view = view[count:]
    return data


def header(conn):
    length, kind, unit = HEADER.unpack(read_exact(conn, HEADER.size))
    if not unit or not 9 <= length <= 13 + MAX_PCM + (1024 if kind == CHECKED_WORK else 0):
        raise ValueError('invalid frame')
    return length - 9, kind, unit


def respond(conn, kind, unit, payload=b''):
    conn.sendall(HEADER.pack(9 + len(payload), kind, unit) + payload)


def serve(conn, runner: Runner, *, baseline=False):
    last = None
    while True:
        size, kind, unit = header(conn)
        # The previous reply and its cancel can cross on the socket.
        if kind == CANCEL and not size and unit == last:
            continue
        if kind not in (WORK, CHECKED_WORK) or size <= 4 or (kind == WORK and size % 2):
            raise ValueError('invalid work')
        delay = struct.unpack('!I', read_exact(conn, 4))[0]
        hints = None
        if kind == CHECKED_WORK:
            if not isinstance(runner, RealRunner) or not 0 < delay <= min(1024, size - 6):
                raise ValueError('invalid checked work')
            hints = json.loads(read_exact(conn, delay))
            size -= delay
            delay = 0
        if size % 2 or size > MAX_PCM + 4 or (delay and (not baseline or delay > 60000)):
            raise ValueError('invalid simulated delay')
        raw = read_exact(conn, size - 4)
        samples = np.frombuffer(raw, dtype='<i2').astype(np.float32)
        samples *= np.float32(1 / 32768)
        del raw
        waited = time.monotonic_ns()
        if baseline:
            # This process cannot take another item during fetch or admission.
            time.sleep(delay / 1000)
            time.sleep(1.8)
        started = time.monotonic_ns()
        try:
            if hints is not None and isinstance(runner, RealRunner):
                result = runner.checked(unit, samples, hints, conn)
            else:
                result = runner.infer(unit, samples)
            busy = time.monotonic_ns() - started
            payload = json.dumps(
                {'busy_ns': busy, 'wait_ns': started - waited, 'result': result}, allow_nan=False
            ).encode()
            if len(payload) > MAX_RESULT:
                raise ValueError('result too large')
            kind = RESULT
        except Exception as exc:
            if runner.fatal(exc):
                respond(conn, FATAL, unit)
                return
            kind, payload = FAILED, b''
        finally:
            del samples
        # A running kernel must drain before this process returns its credit.
        if select.select([conn], [], [], 0)[0]:
            if header(conn) != (0, CANCEL, unit):
                raise ValueError('unexpected control frame')
            kind, payload = CANCELLED, b''
        respond(conn, kind, unit, payload)
        last = unit


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--socket', required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--sim', action='store_true', help='local replay only')
    mode.add_argument('--mode', choices=['real'])
    parser.add_argument('--language', help='declared local corpus language, disables leased work')
    parser.add_argument('--baseline', action='store_true')
    args = parser.parse_args()
    if args.mode and (args.baseline or not __package__):
        parser.error('launch real workers with python -m diarizer.inference_worker')
    runner = RealRunner(language=args.language) if args.mode else Sim()
    with socket.socket(socket.AF_UNIX) as conn:
        conn.connect(args.socket)
        try:
            serve(conn, runner, baseline=args.baseline)
        except EOFError:
            pass


if __name__ == '__main__':
    main()
