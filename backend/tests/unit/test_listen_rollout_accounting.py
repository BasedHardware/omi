import asyncio
from pathlib import Path
import shutil
import subprocess
import time

import pytest
from redis import Redis

from scripts import listen_rollout_receipt as receipt
from utils.observability import listen_rollout as accounting


@pytest.fixture
def redis_socket(tmp_path):
    binary = shutil.which('redis-server')
    if not binary:
        pytest.skip('Redis server is required to execute the accounting Lua')
    # macOS has a short Unix-domain socket path limit.
    path = Path('/tmp') / f'omi-rollout-test-{accounting.uuid4().hex}.sock'
    with subprocess.Popen(
        [binary, '--port', '0', '--unixsocket', str(path), '--save', '', '--dir', str(tmp_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as server:
        try:
            for _ in range(100):
                if path.exists() or server.poll() is not None:
                    break
                time.sleep(0.02)
            client = Redis(unix_socket_path=str(path), socket_timeout=1, decode_responses=True)
            assert client.ping()
            yield client
        finally:
            server.terminate()
            server.wait(timeout=5)
            path.unlink(missing_ok=True)


def test_settlement_keeps_the_original_revision_and_handles_out_of_order_writes(redis_socket):
    redis = redis_socket
    now = int(redis.time()[0]) * 1000
    end = now - 123_000

    def write(event, socket, at, revision, outcome, capture):
        redis.eval(
            accounting._RECORD,
            2,
            capture,
            'pending',
            event,
            socket,
            at,
            f'{socket}:a:{revision}:',
            outcome,
            '1',
        )

    write('end', 'lep1-old', end, 'oldrevision', 'ended', 'capture1')
    write('start', 'new', end + 1, 'newrevision', '', 'capture1')
    write('start', 'new2', end + 120_000, 'newrevision', '', 'capture2')
    write('end', 'old2', end, 'oldrevision', 'planned_drain', 'capture2')
    write('end', 'old3', end, 'oldrevision', 'ended', 'capture3')
    write('start', 'late', end + 120_001, 'newrevision', '', 'capture3')
    write('end', 'unknown', end, 'oldrevision', 'unclassified', 'capture4')

    for _ in range(2):
        _, *rows = redis.eval(accounting._SETTLE, 2, 'pending', 'revisions', 'a:newrevision', 'ends:', 500)
        assert {identity: dict(zip(values[::2], values[1::2])) for identity, values in rows} == {
            'a:newrevision': {},
            'a:oldrevision': {
                'reconnected': '1',
                'lep1_reconnected': '1',
                'planned_reconnected': '1',
                'ended': '1',
                'unclassified': '1',
            },
        }


@pytest.mark.parametrize('rejection', [1008, 1013])
def test_failed_upgrade_counts_once(monkeypatch, rejection):
    monkeypatch.setattr(accounting, 'BACKEND', 'a')
    monkeypatch.setattr(accounting, 'REVISION', 'testupgrade')
    outcome = 'client_error' if rejection == 1008 else 'server_error'
    counter = accounting._UPGRADES.labels('a', 'testupgrade', outcome)
    previous = counter._value.get()

    async def app(scope, receive, send):
        await send({'type': 'websocket.close', 'code': rejection})

    async def send(message):
        pass

    asyncio.run(accounting.ListenRolloutMiddleware(app)({'type': 'websocket', 'path': '/v4/listen'}, None, send))
    assert counter._value.get() == previous + 1


def test_accept_without_an_observed_close_still_accounts_for_the_end(monkeypatch):
    monkeypatch.setattr(accounting, 'BACKEND', 'a')
    monkeypatch.setattr(accounting, 'REVISION', 'testaccepted')
    writes = []

    async def write(self, event, at, outcome):
        writes.append((event, outcome))

    monkeypatch.setattr(accounting.Socket, '_write', write)
    accepted = accounting._UPGRADES.labels('a', 'testaccepted', 'accepted')
    previous = accepted._value.get()

    async def app(scope, receive, send):
        await send({'type': 'websocket.accept'})
        assert accepted._value.get() == previous + 1

    async def send(message):
        pass

    asyncio.run(accounting.ListenRolloutMiddleware(app)({'type': 'websocket', 'path': '/v4/listen'}, None, send))
    assert writes == [('end', 'unclassified')]
    assert accepted._value.get() == previous + 1


@pytest.mark.parametrize(('capture_id', 'expected'), [('capture', 'planned_drain'), (None, 'planned_unclassified')])
def test_planned_end_without_identity_stays_unclassified(monkeypatch, capture_id, expected):
    monkeypatch.setattr(accounting, 'is_draining', lambda: True)
    socket = accounting.Socket()
    socket.bind_capture('synthetic-owner', capture_id)
    outcomes = []

    async def write(event, at, outcome):
        outcomes.append(outcome)

    monkeypatch.setattr(socket, '_write', write)

    async def close():
        socket.end(1012)
        await asyncio.gather(*socket.writes)

    asyncio.run(close())
    assert outcomes == [expected]


def test_jittered_drain_close_counts_as_planned_without_the_sigterm_marker(monkeypatch):
    monkeypatch.setattr(accounting, 'is_draining', lambda: False)
    monkeypatch.setattr(accounting.LISTEN_DRAIN, '_task', object())  # preStop drain under way
    socket = accounting.Socket()
    socket.bind_capture('synthetic-owner', 'capture')
    outcomes = []

    async def write(event, at, outcome):
        outcomes.append(outcome)

    monkeypatch.setattr(socket, '_write', write)

    async def close():
        socket.end(1012)
        await asyncio.gather(*socket.writes)

    asyncio.run(close())
    assert outcomes == ['planned_drain']


def test_receipt_refuses_missing_series_counter_resets_and_missing_legacy_scrapes():
    steps = {15: 1.0, 30: 2.0, 45: 3.0}
    assert receipt.counter_deltas({('pod', 'ok'): steps}, {'pod'}, 15, 45, (('ok',),)) == {('ok',): 2}
    assert receipt.counter_deltas({('pod', 'ok'): steps}, {'pod', 'newpod'}, 15, 45, (('ok',),)) is None
    assert receipt.counter_deltas({('pod', 'ok'): {**steps, 45: 0.0}}, {'pod'}, 15, 45, (('ok',),)) is None
    up = {('legacy',): {15: 15.0, 30: 30.0}}
    pods = {'legacy': ('a', 'oldrevision', 0, 60)}
    complete, rows = receipt.coverage(up, {}, pods, 15, 30)
    assert not complete
    assert rows == [{'backend': 'a', 'revision': 'oldrevision', 'expected': 2, 'fresh': 0}]


def test_receipt_rejects_unsettled_missing_outcomes_and_low_classification_is_visible():
    offset = receipt.SETTLED_OFFSET
    samples = {
        (kind,): {offset: 0.0, offset + 15: last}
        for kind, last in zip(accounting.END_OUTCOMES, (4.0, 90.0, 6.0, 2.0, 8.0, 1.0))
    }
    counts = receipt.outcome_counts(samples, 0, 15)
    assert receipt.population(counts) == {'bad': 4, 'total': 94, 'coverage': 104 / 111}
    del samples['unclassified',]
    assert receipt.outcome_counts(samples, 0, 15) is None


def test_planned_ends_without_identity_reduce_arm_coverage():
    counts = dict.fromkeys(accounting.END_OUTCOMES, 0)
    counts.update(ended=94, planned_unclassified=6)
    assert receipt.population(counts) == {'bad': 0, 'total': 94, 'coverage': 0.94}


def test_receipt_accepts_daytime_dispatch_and_requires_aligned_evidence():
    manifest = {
        'control_sha': 'a' * 40,
        'image_source_sha': 'b' * 40,
        'image_digest': 'sha256:' + 'c' * 64,
        'run_url': 'https://github.com/BasedHardware/omi/actions/runs/123',
        'helm_revision': 1,
        'dispatch': '2026-12-18T16:00:00Z',
        'drain_end': '2026-12-18T16:15:00Z',
        'start': '2026-12-18T16:05:00Z',
        'end': '2026-12-18T16:10:00Z',
        'arms': {'a': 'abc'},
        'pods': [
            {
                'pod': 'prod-omi-backend-listen-abc-123',
                'backend': 'a',
                'revision': 'abc',
                'ready': '2026-12-18T16:00:00Z',
            }
        ],
    }
    _, bounds, _, _ = receipt.load_manifest(manifest)
    assert bounds[0] == receipt.instant(manifest['dispatch'])
    with pytest.raises(ValueError, match='aligned'):
        receipt.load_manifest({**manifest, 'end': '2026-12-18T16:11:00Z'})
