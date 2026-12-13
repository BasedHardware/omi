"""Single-flight UDS consumer. Start one process per independent MPS client."""

import argparse
import json
import os
import select
import socket
import struct
import time
from types import SimpleNamespace
from typing import Any, Protocol, TYPE_CHECKING

import numpy as np

# The isolated simulator is launched by filename with -I and only needs NumPy.
# Real mode runs as a module in the joint image with its offline model cache.
if TYPE_CHECKING or __package__:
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

WORK, CANCEL, RESULT, CANCELLED, FAILED, FATAL, CHECKED_WORK, RECHECK, GRANTED, FLIGHT = range(1, 11)
MAX_UNITS = 8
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
        self.inputs = {}
        self.payloads = {}

    def _decode(self, item):
        expected, samples = self.inputs[item.segment_id]
        if item is not expected:
            raise ValueError('unexpected decode')
        return samples

    def _collect(self, item, payload):
        if item is not self.inputs[item.segment_id][0]:
            raise ValueError('unexpected result')
        self.payloads[item.segment_id] = payload
        return 'memory:gpufeed'

    def infer(self, unit, samples):
        return self.run([(self.resolve(unit), samples)], self.authorize_dispatch)[0]

    def run(self, inputs, authorize_dispatch):
        items = [item for item, _ in inputs]
        for item, samples in inputs:
            if item.live_receipt_overlap_samples or round(item.duration_seconds * 16000) != len(samples):
                raise ValueError('unsupported or mismatched input')
        self.inputs = {item.segment_id: (item, samples) for item, samples in inputs}
        try:
            results = self.worker.process_batch(items, authorize_dispatch=authorize_dispatch)
            by_id = {result.segment_id: result for result in results}
            if len(by_id) != len(results) or not by_id.keys() <= self.inputs.keys():
                raise RuntimeError('invalid runner response')
            # A missing disposition fails only that unit. The worker may settle
            # validation failures before successful writes from earlier items.
            ordered = []
            for item in items:
                result = by_id.get(item.segment_id)
                payload = self.payloads.get(item.segment_id)
                if result is None or (isinstance(result, WorkResult) and payload is None):
                    ordered.append(None)
                else:
                    ordered.append(disposition(result, payload))
            return ordered
        finally:
            self.inputs.clear()
            self.payloads.clear()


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
    evidence: dict[str, Any] = {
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
    torch_mod: Any = getattr(startup, 'torch', None)
    if torch_mod is None or torch_mod.cuda.device_count() != 1 or not torch_mod.cuda.is_bf16_supported():
        raise RuntimeError('one visible BF16 CUDA GPU required')
    # load_worker also probes Kubernetes. Use its model-only composition instead.
    model = startup.load_local_worker(
        SimpleNamespace(persist_result=persist),
        device='cuda:0',
        dtype='bfloat16',
        model_batch_size=getattr(startup, '_model_batch_size_override')(),
    )
    model.decode = decode
    return model


class RealRunner(PipelineRunner):
    """One model owner per process. No artifact client, token or user identity."""

    def __init__(self, *, language=None, build_worker=build_real_worker):
        self.local_language = language
        super().__init__(build_worker, None, None, is_fatal_cuda_error)
        self.languages = {}
        self.worker.language_of = lambda item: self.languages[item.segment_id]
        self.worker.stream_of = lambda _: None

    def infer(self, unit, samples):
        return self.flight([(unit, samples, None)], None, set())[0]

    def checked(self, unit, samples, hints, conn):
        return self.flight([(unit, samples, hints)], conn, set())[0]

    def flight(self, frames, conn, cancelled):
        checked = frames[0][2] is not None
        if checked:
            if self.local_language or not all(offline_admission_enabled(str(u), 'batch') for u, _, _ in frames):
                raise ValueError('checked dispatch requires enforcement')
        elif not self.local_language:
            raise ValueError('local corpus language required')
        units = {unit for unit, _, _ in frames}

        def authorize(required):
            allowed = {}
            for key in sorted(required):
                unit = int(key)
                if unit not in units or unit in cancelled:
                    continue
                respond(conn, RECHECK, unit)
                while unit not in cancelled:
                    frame = header(conn)
                    if frame == (0, GRANTED, unit):
                        allowed[key] = None
                        break
                    record_cancel(frame, units, cancelled)
            return allowed

        inputs = []
        languages = {}
        for unit, samples, hints in frames:
            languages[str(unit)] = hints['language'] if checked else self.local_language
            item = WorkItem(
                str(unit),
                str(unit),
                0,
                f'memory:{unit}',
                len(samples) / 16000,
                Priority.FRESH,
                unit_kind='capture_span',
                shadow=not checked,
                requires_compute_admission=checked,
                language_receipt_enabled=(hints['language_receipt_enabled'] if checked else False) or None,
            )
            inputs.append((item, samples))
        histogram = Histogram('gpufeed_seconds', 'Flight stage wall time', ['stage'], registry=None)
        self.worker.timings.duration = histogram
        self.languages = languages
        try:
            results = self.run(inputs, authorize if checked else None)
            phases = {
                sample.labels['stage']: sample.value
                for metric in histogram.collect()
                for sample in metric.samples
                if sample.name.endswith('_sum') and sample.labels['stage'].startswith('chain_')
            }
            for result in results:
                if result is not None:
                    result['phase_seconds'] = phases
                    break
            return results
        finally:
            self.languages.clear()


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


def record_cancel(frame, units, cancelled):
    size, kind, unit = frame
    if size or kind != CANCEL or unit not in units:
        raise ValueError('unexpected control frame')
    cancelled.add(unit)


def read_flight(conn, first, baseline):
    size, kind, unit = first
    count = 1
    if kind == FLIGHT:
        if size or baseline or not 2 <= unit <= MAX_UNITS:
            raise ValueError('invalid flight count')
        count = unit
        first = header(conn)
    frames, units = [], set()
    remaining = MAX_PCM
    delay = 0
    for index in range(count):
        size, kind, unit = header(conn) if index else first
        if kind not in (WORK, CHECKED_WORK) or kind != first[1] or unit in units or size <= 4:
            raise ValueError('invalid work')
        units.add(unit)
        if kind == WORK and size % 2:
            raise ValueError('invalid PCM')
        delay = struct.unpack('!I', read_exact(conn, 4))[0]
        hints = None
        if kind == CHECKED_WORK:
            if not 0 < delay <= min(1024, size - 6):
                raise ValueError('invalid checked work')
            hints = json.loads(read_exact(conn, delay))
            if not isinstance(hints, dict):
                raise ValueError('invalid dispatch hints')
            size -= delay
            delay = 0
        if size % 2 or size - 4 > remaining or (delay and (not baseline or delay > 60000)):
            raise ValueError('invalid PCM or simulated delay')
        remaining -= size - 4
        raw = read_exact(conn, size - 4)
        samples = np.frombuffer(raw, dtype='<i2').astype(np.float32)
        samples *= np.float32(1 / 32768)
        del raw
        frames.append((unit, samples, hints))
    return frames, units, delay


def execute(conn, runner, frames, cancelled):
    if isinstance(runner, RealRunner):
        return runner.flight(frames, conn, cancelled)
    results = []
    for unit, samples, hints in frames:
        if hints is not None:
            raise ValueError('checked work requires real runner')
        try:
            results.append(runner.infer(unit, samples))
        except Exception as exc:
            if runner.fatal(exc):
                raise
            results.append(None)
    return results


def encode_result(result, busy, wait):
    if result is None:
        return FAILED, b''
    try:
        payload = json.dumps({'busy_ns': busy, 'wait_ns': wait, 'result': result}, allow_nan=False).encode()
    except (TypeError, ValueError, OverflowError):
        return FAILED, b''
    return (RESULT, payload) if len(payload) <= MAX_RESULT else (FAILED, b'')


def serve(conn, runner: Runner, *, baseline=False):
    last = set()
    while True:
        first = header(conn)
        if first[:2] == (0, CANCEL) and first[2] in last:
            continue
        frames, units, delay = read_flight(conn, first, baseline)
        cancelled = set()
        waited = time.monotonic_ns()
        if baseline:
            time.sleep(delay / 1000)
            time.sleep(1.8)
        started = time.monotonic_ns()
        try:
            results = execute(conn, runner, frames, cancelled)
        except Exception as exc:
            if runner.fatal(exc):
                respond(conn, FATAL, frames[0][0])
                return
            results = [None] * len(frames)
        busy, wait = time.monotonic_ns() - started, started - waited
        # A running kernel must drain before the process returns its credit.
        while select.select([conn], [], [], 0)[0]:
            record_cancel(header(conn), units, cancelled)
        result = None
        for unit, result in zip((frame[0] for frame in frames), results, strict=True):
            if unit in cancelled:
                respond(conn, CANCELLED, unit)
                continue
            kind, payload = encode_result(result, busy, wait)
            if kind == RESULT:
                busy = wait = 0  # Charge elapsed time once per flight.
            respond(conn, kind, unit, payload)
        last = units
        del frames, results, result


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
