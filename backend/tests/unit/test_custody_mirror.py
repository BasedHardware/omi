import asyncio
import hashlib
import json
import logging
import struct
from unittest.mock import AsyncMock, MagicMock

import pytest

from config.listen_finalization import pushd_mirror_endpoint
from scripts.join_custody_mirrors import compare
from utils import custody_mirror as mirror


def audio(start, pcm):
    return struct.pack('<Id', 101, start) + pcm


GOLDENS = [
    (2, 488000, '362446b34e79ea3bbe93e19964d80789ff1133109717cc2c9d9e5b84754e1e71'),
    (4, 48000, 'a12c17c0c0ad021212a49e3e542dcdcf1c7655fde4b4b18f6d3985f34618b7d7'),
    (2, 28000, 'aa48ecd864d571f2b33f771627807dab15128f128d70111961f435c5a6961989'),
]


def test_windows():
    noise = bytes(range(256)) * 125
    silence = bytes(16000)
    streams = [
        [audio(0, noise)] + [audio(i, silence) for i in range(2, 61)],
        [
            audio(0, silence),
            struct.pack('<I', 103) + b'a',
            audio(1, noise),
            struct.pack('<I', 103) + b'b',
            audio(3, silence),
            struct.pack('<I', 104) + b'{"conversation_id":"b","finalization_route":"external"}',
            audio(4, noise),
        ],
        [struct.pack('<I', 103) + b'b', audio(4, noise), audio(4, noise), audio(5.5, silence), audio(7, silence)],
    ]
    for stream, expected in zip(streams, GOLDENS, strict=True):
        d = mirror.WindowDigest(8000, True, bytes(32))
        for frame in stream:
            d.accept(frame)
        d.cut()
        assert (d.windows, d.samples, d.chain.hexdigest()) == expected


def test_cohort(monkeypatch):
    monkeypatch.setenv('HOSTED_PUSHD_API_URL', 'http://shadow')
    monkeypatch.setenv('LISTEN_PUSHD_ROUTE_MODE', 'shadow')
    monkeypatch.delenv('LISTEN_PUSHD_MIRROR_PERCENT', raising=False)
    assert pushd_mirror_endpoint('x', private_cloud=True) is None
    monkeypatch.setenv('LISTEN_PUSHD_MIRROR_PERCENT', '100')
    assert pushd_mirror_endpoint('x', private_cloud=True) == 'http://shadow'
    assert pushd_mirror_endpoint('x', private_cloud=False) is None
    monkeypatch.setenv('LISTEN_PUSHD_ROUTE_MODE', 'serve')
    assert pushd_mirror_endpoint('x', private_cloud=True) is None


@pytest.mark.asyncio
async def test_tee(monkeypatch, caplog, capsys):
    primary, shadow = AsyncMock(), AsyncMock()
    connect = MagicMock()
    connect.return_value.__aenter__.return_value = shadow
    monkeypatch.setattr(mirror.websockets, 'connect', connect)
    caplog.set_level(logging.INFO, logger=mirror.__name__)
    socket = mirror.attach_mirror(primary, 'http://shadow', 'private-uid', 8000, 'unknown', 2, None, True)
    frames = [struct.pack('<I', 103) + b'private-cid', audio(1, b'private-noise!')]
    for frame in frames:
        await socket.send(bytearray(frame))
    await socket.close()
    await socket.task
    assert [call.args[0] for call in shadow.send.await_args_list] == frames
    assert primary.send.await_count == 2
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row == {
        'event': 'custody_mirror',
        'mirror_id': socket.mirror_id,
        'windows': 1,
        'samples': 7,
        'digest': row['digest'],
        'saw103': 1,
        'reconnect': 1,
    }
    assert len(row['digest']) == 64
    assert 'saw103=' not in caplog.text
    assert 'private-' not in caplog.text and 'private-' not in lines[0]
    assert '/v1/trigger/mirror?' in connect.call_args.args[0]


@pytest.mark.asyncio
async def test_bounded_overflow(monkeypatch, caplog):
    primary = AsyncMock()
    connect = MagicMock()
    connect.return_value.__aenter__.side_effect = asyncio.Event().wait
    monkeypatch.setattr(mirror.websockets, 'connect', connect)
    socket = mirror.attach_mirror(primary, 'http://shadow', 'x', 8000, 'unknown', None, None, False)
    await asyncio.sleep(0)
    for _ in range(70):
        await socket.send(b'1234')
    await socket.close()
    with pytest.raises(asyncio.CancelledError):
        await socket.task
    assert f'event=custody_mirror_drop reason=queue mirror_id={socket.mirror_id}' in caplog.text
    assert primary.send.await_count == 70
    primary.close.assert_awaited_once()


def test_gate():
    left, right = [], []
    for i in range(500):
        mid = f'{i:032x}'
        digest = 'a' * 64
        left.append(
            f'event=custody_mirror mirror_id={mid} windows=1 samples=8 digest={digest} saw103={int(i<50)} reconnect={int(i<13)}'
        )
        right.append(json.dumps(dict(event='custody_mirror', mirror_id=mid, windows=1, samples=8, digest=digest)))
    assert compare(left, reversed(right))['passed']
    assert not compare(left[:-1], right[:-1])['passed']
    assert compare(left, right[:-1])['missing'] == 1
    assert compare(left, [right[0].replace('a' * 64, 'b' * 64)] + right[1:])['mismatch'] == 1
    with pytest.raises(ValueError):
        compare(left + left[:1], right)


def test_gate_json_listen_rows_and_dropped_ids():
    listen, pushd = [], []
    for i in range(500):
        mid = f'{i:032x}'
        digest = 'a' * 64
        listen.append(
            json.dumps(
                dict(
                    event='custody_mirror',
                    mirror_id=mid,
                    windows=1,
                    samples=8,
                    digest=digest,
                    saw103=int(i < 50),
                    reconnect=int(i < 13),
                )
            )
        )
        pushd.append(json.dumps(dict(event='custody_mirror', mirror_id=mid, windows=1, samples=8, digest=digest)))
    assert compare(listen, reversed(pushd))['passed']
    idle = f'{999:032x}'
    dropped = json.dumps(dict(event='custody_mirror_drop', reason='transport', mirror_id=idle))
    still_counted = json.dumps(dict(event='custody_mirror', mirror_id=idle, windows=1, samples=8, digest='b' * 64))
    result = compare(listen + [dropped], pushd + [still_counted])
    assert result['matched'] == 500
    assert result['passed'] and result['missing'] == 0 and result['dropped'] == 1
    result = compare(listen + [dropped], pushd)
    assert result['passed'] and result['dropped'] == 1

    # A completed Listen socket needs a pushd success even after reaching the quota.
    completed = json.dumps(dict(json.loads(listen[0]), mirror_id=idle))
    pushd_drop = json.dumps(dict(event='custody_mirror_drop', mirror_id=idle))
    result = compare(listen + [completed], pushd + [pushd_drop])
    assert result['matched'] == 500 and result['missing'] == 1
    assert not result['passed']


@pytest.mark.asyncio
async def test_failed_dial_and_primary_errors_stay_separate(monkeypatch, caplog):
    primary = AsyncMock()
    connect = MagicMock()
    connect.return_value.__aenter__.side_effect = OSError('private-detail')
    monkeypatch.setattr(mirror.websockets, 'connect', connect)
    socket = mirror.attach_mirror(primary, 'http://shadow', 'private-uid', 8000, 'unknown', None, None, False)
    await socket.task
    await socket.send(b'1234')
    primary.send.assert_awaited_once()
    primary.send.side_effect = RuntimeError('primary')
    with pytest.raises(RuntimeError, match='primary'):
        await socket.send(b'1234')
    assert 'private-' not in caplog.text
    assert 'private-' not in connect.call_args.args[0]


@pytest.mark.asyncio
async def test_no_credentials_or_transcripts(monkeypatch):
    primary, shadow = AsyncMock(), AsyncMock()
    connect = MagicMock()
    connect.return_value.__aenter__.return_value = shadow
    monkeypatch.setattr(mirror.websockets, 'connect', connect)
    socket = mirror.attach_mirror(primary, 'http://shadow', 'x', 8000, 'unknown', None, None, False)
    await socket.send(struct.pack('<I', 102) + b'{"segments":[]}')
    await socket.send(struct.pack('<I', 105) + b'{}')
    await socket.send(struct.pack('<I', 104) + b'{"conversation_id":"x","byok_keys":{"provider":"secret"}}')
    await socket.close()
    await socket.task
    shadow.send.assert_not_awaited()
    assert primary.send.await_count == 3


def test_release_route_is_explicit_exclusive_and_reversible(monkeypatch, tmp_path):
    from config import listen_finalization as lf

    def endpoint(tasks=True, byok=True):
        return lf.pushd_endpoint('test', cloud_tasks=tasks, listen_local_byok=byok)

    route = tmp_path / 'route'
    monkeypatch.setattr(lf, '_PUSHD_ROUTE', route)
    monkeypatch.setenv('LISTEN_PUSHD_ROUTE_MODE', 'shadow')
    monkeypatch.setenv('LISTEN_PUSHD_MIRROR_PERCENT', '0')
    monkeypatch.setenv('LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED', 'true')
    monkeypatch.setenv('HOSTED_PUSHD_API_URL', 'http://mirror')
    monkeypatch.setenv('PUSHER_SHARED_SECRET', 'test')
    assert endpoint() is None
    for value in (b'off', b'100', b'serve:0', b'serve:101', b'serve:-1', b'serve:1.0', b'\xff'):
        route.write_bytes(value)
        assert endpoint() is None
    route.write_text('serve:100')
    selected = endpoint()
    assert selected == 'http://prod-omi-pushd-serve.prod-omi-backend.svc.cluster.local:8080'
    assert not lf.pushd_mirror_endpoint('test', private_cloud=True)
    assert endpoint(tasks=False) is None
    assert endpoint(byok=False) is None
    for name, value in (
        ('LISTEN_PUSHD_ROUTE_MODE', 'off'),
        ('LISTEN_PUSHD_MIRROR_PERCENT', '100'),
        ('LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED', 'false'),
        ('PUSHER_SHARED_SECRET', ''),
    ):
        with monkeypatch.context() as patch:
            patch.setenv(name, value)
            assert endpoint() is None
    route.write_text('off')
    assert endpoint() is None
    assert selected == lf._PUSHD_SERVE


def test_mirror_probe():
    # pushd mirror-probe -seed step3. Two seconds per frame, one gap before t=3.
    pcm = bytes(range(256)) * 125
    digest = mirror.WindowDigest(8000, True, hashlib.sha256(b'step3').digest())
    for frame in [
        audio(0, pcm),
        audio(3, pcm),
        struct.pack('<I', 103) + b'probe',
        audio(5, pcm),
        struct.pack('<I', 104) + b'{"conversation_id":"probe","finalization_route":"external"}',
        audio(7, pcm),
    ]:
        digest.accept(frame)
    digest.cut()
    assert digest.saw103
    assert (digest.windows, digest.samples) == (4, 64000)
    assert digest.chain.hexdigest() == '6be8637ebf1250cf1e650ab6d31cb660090323a1e347b7397f3c0d523fa746ac'
