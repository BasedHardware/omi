"""Single-flight UDS consumer. Start one process per independent MPS client."""

import argparse
import json
import select
import socket
import struct
import time
from typing import Protocol

import numpy as np

WORK, CANCEL, RESULT, CANCELLED, FAILED, FATAL = range(1, 7)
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
        item = self.resolve(unit)
        if item.live_receipt_overlap_samples or round(item.duration_seconds * 16000) != len(samples):
            raise ValueError('unsupported or mismatched input')
        self.item, self.samples = item, samples
        try:
            results = self.worker.process_batch([item], authorize_dispatch=self.authorize_dispatch)
            if len(results) != 1 or results[0].segment_id != item.segment_id or self.payload is None:
                raise RuntimeError('no publishable result')
            return {'outcome': results[0].outcome, 'payload': self.payload}
        finally:
            self.item = self.samples = self.payload = None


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
    if not unit or not 9 <= length <= 13 + MAX_PCM:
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
        if kind != WORK or size <= 4 or size % 2:
            raise ValueError('invalid work')
        delay = struct.unpack('!I', read_exact(conn, 4))[0]
        if delay and (not baseline or delay > 60000):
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
    parser.add_argument('--sim', action='store_true', required=True, help='local replay only')
    parser.add_argument('--baseline', action='store_true')
    args = parser.parse_args()
    with socket.socket(socket.AF_UNIX) as conn:
        conn.connect(args.socket)
        try:
            serve(conn, Sim(), baseline=args.baseline)
        except EOFError:
            pass


if __name__ == '__main__':
    main()
