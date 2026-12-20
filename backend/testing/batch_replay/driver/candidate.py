"""One isolated candidate process per corpus case."""

from contextlib import contextmanager, nullcontext
import hashlib
import http.client
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import time

from testing.batch_replay.emit.canonical import canonical
from testing.batch_replay.fixtures.audio import pcm_chunks

_LIMIT = 32 * 1024 * 1024
_SANDBOX = (
    '(version 1)(allow default)(deny network*)'
    '(allow network-bind (local ip "localhost:*"))'
    '(allow network-inbound (local ip "localhost:*"))'
    '(allow network-outbound (remote ip "localhost:*"))'
)


@contextmanager
def candidate_process(binary, directory, proxy=None):
    binary = Path(binary).resolve(strict=True)
    env = {'HOME': str(directory), 'TMPDIR': str(directory), 'PATH': '/usr/bin:/bin'}
    if proxy:
        env['BATCH_REPLAY_FIRESTORE_PROXY'] = proxy
    with subprocess.Popen(
        ['/usr/bin/sandbox-exec', '-p', _SANDBOX, str(binary), '--listen', '127.0.0.1:0'],
        cwd=directory,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                port = None
                line = bytearray()
                # One bounded readiness line. Do not block on a partial line.
                deadline = time.monotonic() + 15
                while b'\n' not in line and len(line) < 128:
                    if not selector.select(max(0, deadline - time.monotonic())):
                        break
                    data = os.read(process.stdout.fileno(), 128)
                    if not data:
                        break
                    line.extend(data)
                if b'\n' in line:
                    port = json.loads(line.split(b'\n', 1)[0])['port']
                if type(port) is not int or not 1 <= port <= 65535:
                    raise ValueError('candidate did not publish a valid loopback port')
            yield port
        finally:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            # Reap the group even if its leader exited before its own children.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def request(port, method, path, value=None):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=32)
    try:
        headers = {'Content-Type': 'application/json'} if value is not None else {}
        connection.request(method, '/replay/v1/' + path, canonical(value) if value is not None else None, headers)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError('candidate rejected replay request')
        raw = response.read(_LIMIT + 1)
        if len(raw) > _LIMIT:
            raise ValueError('candidate response exceeds replay size limit')
        return raw
    finally:
        connection.close()


def run_candidate(binary, directory, case, *, final=False):
    if final:
        from testing.batch_replay.fixtures.audio import pcm_bytes

        for audio in case['audio']:
            path = directory / ('audio-' + audio['sha256'])
            if not path.exists():
                path.write_bytes(pcm_bytes(audio))
    if final:
        stage_fixtures(directory, case)
    target = os.environ.get('BATCH_REPLAY_EMULATOR')
    if target:
        from testing.batch_replay.meter.firestore import FirestoreMeter

        meter_context = FirestoreMeter(target, ['go'])
    else:
        meter_context = nullcontext()
    with meter_context as meter:
        proxy = meter.endpoint('go') if meter else None
        with candidate_process(binary, directory, proxy) as port:
            request(port, 'POST', 'step', {'step': {'do': 'init', 'case': case, **({'final': True} if final else {})}})
            with meter.window() if meter else nullcontext():
                records, checkpoints = drive_final(port, case) if final else drive(port, case)
        if meter:
            counts = meter.snapshot()['go']
            checkpoints[-1]['firestore'] = {key: counts[key] for key in ('reads', 'writes', 'deletes')}
    return records, checkpoints


def drive(port, case):
    checkpoints = []
    for index, step in enumerate([*case['script'], {'do': 'checkpoint'}]):
        request(port, 'POST', 'step', {'step': step})
        if step['do'] == 'checkpoint':
            checkpoint = json.loads(request(port, 'GET', 'checkpoint'))
            if checkpoint['step'] != index:
                raise ValueError('candidate checkpoint has unexpected step index')
            checkpoints.append(checkpoint)
    records = request(port, 'GET', 'records')
    if not records or not records.endswith(b'\n'):
        raise ValueError('candidate records must be nonempty newline-terminated JSONL')
    count = records.count(b'\n')
    previous = 0
    for checkpoint in checkpoints:
        end = checkpoint['records']
        if type(end) is not int or not previous <= end <= count:
            raise ValueError('candidate checkpoint has invalid record count')
        previous = end
    if previous != count:
        raise ValueError('candidate records extend beyond the final checkpoint')
    return records, checkpoints


def drive_final(port, case):
    for step in case['script']:
        request(port, 'POST', 'step', {'step': step})
    request(port, 'POST', 'step', {'step': {'do': 'finish'}})
    checkpoint = json.loads(request(port, 'GET', 'checkpoint'))
    if checkpoint['step'] != len(case['script']):
        raise ValueError('candidate checkpoint has unexpected final step index')
    return request(port, 'GET', 'final'), [checkpoint]


def stage_fixtures(directory, case):
    for audio in case['audio']:
        expected = audio['sha256']
        if len(expected) != 64 or any(char not in '0123456789abcdef' for char in expected):
            raise ValueError('invalid replay PCM digest')
        path = directory / ('audio-' + expected)
        if path.exists():
            continue
        digest = hashlib.sha256()
        with path.open('xb') as file:
            for pcm in pcm_chunks(audio):
                file.write(pcm)
                digest.update(pcm)
        if digest.hexdigest() != expected:
            raise ValueError('replay PCM digest mismatch')
