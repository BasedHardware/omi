"""Synthetic QA only. Real Listen/Pusher codec, capture, chunk and artifact writers."""

from dataclasses import replace
import hashlib
import json
import struct
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosedError

from database import raw_live_routes, raw_live_route_writes
from routers import pusher
from routers.listen.receiver import ListenReceiver
from tests.unit.test_audio_durable_outbox import Bucket, Socket, _window_harness, remote  # noqa: F401
from tests.unit.test_batch_pipeline_artifacts import item, setup
from tests.unit.test_listen_audio_timeline_stack import UID, _Stack, _disconnect_frame, _frame, _run_receiver_frames
from tests.unit.test_listen_packet_projection import _write_chunk, capture, enable_packet_qa  # noqa: F401
from tests.unit.utils.test_listen_pusher_session import FakePusherWebSocket, frame_type, make_session
from utils import encryption, listen_packet_wire as wire, listen_pusher_session
from utils.batch_pipeline import live
from utils.batch_pipeline.record_packet_projection import bind_packets
from utils.other import storage, raw_audio_read
from utils.other.audio_opus import _get_opuslib
from utils.pusher_protocol import audio_timeline_ack_frame


@pytest.mark.parametrize('mode', ['disabled', 'invalid', 'unframed', 'custom', 'multi', 'edge'])
def test_receiver_skips_packet_identity_outside_scope(monkeypatch, mode):
    enable_packet_qa(monkeypatch)
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
    if mode == 'disabled':
        monkeypatch.delenv('LISTEN_PACKET_PROJECTION_QA_OWNER_SHA256')
    elif mode == 'invalid':
        monkeypatch.setenv('LISTEN_PACKET_PROJECTION_QA_OWNER_SHA256', '*')
    elif mode == 'unframed':
        monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '0')

    class Request:
        sample_rate = 16000
        listen_edge = mode == 'edge'

        @property
        def uid(self):
            raise AssertionError('packet tagging touched uid')

    class Host:
        use_custom_stt = mode == 'custom'
        is_multi_channel = mode == 'multi'
        state = SimpleNamespace()

        @property
        def request(self):
            if self.use_custom_stt or self.is_multi_channel:
                raise AssertionError('packet tagging touched request')
            return Request()

    receiver = ListenReceiver(Host(), [], {})
    assert receiver.raw_archive._packet_tags is False


async def _session(ws, **kwargs):
    config = dict(uid='owner', sample_rate=16000, max_audio_buffer_size=64000, audio_timeline_spans=True)
    session = make_session(ws=ws, current_conversation_id='record', config_overrides={**config, **kwargs})
    await session.connect()
    return session


def _send(session, c, start=1000):
    for i in range(2):
        session.audio_bytes_send(
            c.audio[i * 640 : i * 640 + 640],
            received_at=start + i * 0.02,
            conversation_id='record',
            start_wall=start + i * 0.02,
            packet_tag=c.left[i].packet,
        )


async def test_tagged_uncertain_prefix_trim_and_capability_loss(capture, monkeypatch):
    enable_packet_qa(monkeypatch)
    ws = FakePusherWebSocket(incoming=[audio_timeline_ack_frame()], send_errors=[None, OSError()])
    ws.response_headers = {wire.CAPABILITY: '1'}
    session = await _session(ws)
    _send(session, capture)
    await session._audio_bytes_flush()
    assert session.audio_runs[0].uncertain
    monkeypatch.setattr(listen_pusher_session, 'reconcile_audio_chunk_prefix', lambda *a, **kw: (666, []))
    await session._audio_bytes_flush()
    start, pcm, cuts = wire.decode_audio(ws.sent[-1], 'owner', 'record')
    assert start == 1000 + 333 / 16000 and pcm == capture.audio[666:1280]
    assert cuts == [replace(capture.left[1], offset=13, samples=307)]
    ws.response_headers = {}
    _send(session, capture)
    await session._audio_bytes_flush()
    assert frame_type(ws.sent[-1]) == 101


async def test_replacement_sockets_reconcile_committed_prefix_then_lose_tags(capture, remote, monkeypatch):
    enable_packet_qa(monkeypatch)
    _window_harness(remote, monkeypatch)
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', storage.upload_audio_chunks_batch)

    class LostSend(FakePusherWebSocket):
        response_headers = {wire.CAPABILITY: '1'}

        async def send(self, data):
            await super().send(data)
            if frame_type(data) == wire.OPCODE:
                raise ConnectionClosedError(None, None)

    first, retry = (LostSend(incoming=[audio_timeline_ack_frame()]) for _ in range(2))
    legacy = FakePusherWebSocket(incoming=[audio_timeline_ack_frame()])
    sockets = iter((first, retry, legacy))

    async def connect(*args, **kwargs):
        assert kwargs['audio_timeline'] == 2
        return next(sockets)

    session = make_session(
        current_conversation_id='record',
        config_overrides=dict(uid='owner', sample_rate=16000, max_audio_buffer_size=64000, audio_timeline_spans=True),
        deps_overrides={'connect_to_pusher': connect},
    )
    await session.connect()
    _send(session, capture, start=2000)
    await session._audio_bytes_flush()
    assert session.audio_runs[0].uncertain
    start, pcm, cuts = wire.decode_audio(first.sent[-1], 'owner', 'record')
    # Only 13 samples of packet two reached durable storage. Exercise actual
    # storage reconciliation on both replacement sockets.
    receipt, prefix = _write_chunk(remote, pcm[:666], start, [cuts[0], replace(cuts[1], samples=13)], 0)
    await session.reconnect_task
    assert session.pusher_ws is retry and first.closed_codes
    await session._audio_bytes_flush()
    at, tail, cuts = wire.decode_audio(retry.sent[-1], 'owner', 'record')
    assert at == start + 333 / 16000 and tail == capture.audio[666:1280]
    assert cuts == [replace(capture.left[1], offset=13, samples=307)]
    await session.reconnect_task
    assert session.pusher_ws is legacy and retry.closed_codes
    await session._audio_bytes_flush()
    assert legacy.sent == [struct.pack('<I', 103) + b'record', struct.pack('<Id', 101, at) + tail]
    assert not session.audio_runs and session.audio_total_size == 0

    peer = Peer(legacy.sent)
    peer.headers = {}
    await pusher._websocket_util_trigger(peer, 'owner', 16000, audio_timeline=2)
    assert peer.sent == [audio_timeline_ack_frame()] and not peer.upgrade
    left, right = sorted(remote.list_blobs('chunks/owner/record/2000'), key=lambda blob: blob.name)
    assert left.name == prefix['path'] and left.data + right.data == capture.audio[:1280]
    assert 'listen_stream_v1' not in right.stored_metadata
    suffix = type(receipt)(**json.loads(right.stored_metadata['framed_receipt']))
    assert all('listen_cuts_v1' not in row for row in json.loads(remote.blob(suffix.manifest_path).data)['frames'])
    capture.windows.update({left.name: receipt, right.name: suffix})
    writer = capture.writer()
    assert writer.project('record', left.name, left.generation).bind(prefix)['listen_packets_v1'][0]['frames'] == 333
    with pytest.raises(ValueError):
        writer.project('record', right.name, right.generation)


@pytest.mark.parametrize('mode', ['default', 'wrong-owner', 'old-peer', 'unknown-version', 'unframed', 'go', 'mirror'])
async def test_no_tag_transport_without_both_capabilities(capture, monkeypatch, mode):
    enable_packet_qa(monkeypatch, 'different' if mode == 'wrong-owner' else 'owner')
    if mode == 'default':
        monkeypatch.delenv('LISTEN_PACKET_PROJECTION_QA_OWNER_SHA256')
    if mode == 'unframed':
        monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '0')
    ws = FakePusherWebSocket(incoming=[audio_timeline_ack_frame()])
    if mode != 'old-peer':
        ws.response_headers = {wire.CAPABILITY: '2' if mode == 'unknown-version' else '1'}
    session = await _session(ws)
    if mode in ('go', 'mirror'):
        session.config = replace(session.config, **{'pushd_url' if mode == 'go' else 'mirror_url': 'go'})
    _send(session, capture)
    await session._audio_bytes_flush()
    assert ws.sent[-1] == struct.pack('<Id', 101, 1000) + capture.audio[:1280]


def test_duplicate_upgrade_headers_cannot_enable_transport():
    headers = Headers([(wire.CAPABILITY, '1'), (wire.CAPABILITY, '1')])
    assert not wire.supported(SimpleNamespace(response_headers=headers))


def test_wire_rejects_wrong_conversation_corruption_and_lengths(capture):
    data = wire.encode_audio('owner', 'record', 1000, capture.audio[:1280], capture.left[:2])
    with pytest.raises(ValueError):
        wire.decode_audio(data, 'owner', 'other')
    for bad in (data[:-1], data + b'x', data[:-1] + bytes([data[-1] ^ 1]), data[:18]):
        with pytest.raises((struct.error, ValueError)):
            wire.decode_audio(bad, 'owner', 'record')
    assert wire.encode_audio('owner', 'record', 1000, b'bad', capture.left) is None
    assert wire.trim_prefix(capture.left, 1) is None


class Peer(Socket):
    headers = {'X-Pusher-Secret': 'synthetic'}

    async def accept(self, headers=()):
        self.upgrade = dict(headers)


@pytest.mark.parametrize('mode', ['overlap', 'fractional', 'conflict', 'legacy', 'unverified'])
async def test_real_pusher_cuts_and_original_ack(capture, remote, monkeypatch, mode):
    enable_packet_qa(monkeypatch)
    _window_harness(remote, monkeypatch)
    monkeypatch.setenv('PUSHER_SHARED_SECRET', 'synthetic')
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', storage.upload_audio_chunks_batch)
    body = capture.audio[:1280]
    frames = [struct.pack('<I', 103) + b'record']
    if mode in ('legacy', 'unverified'):
        frames.append(struct.pack('<Id', 101, 2000) + body)
    else:
        samples = 320 if mode == 'fractional' else 250
        prefix = body[: 2 * samples]
        first = replace(capture.left[0], samples=samples)
        if mode == 'conflict':
            prefix = bytes(len(prefix))
            first = replace(first, packet=replace(first.packet, pcm_sha256=hashlib.sha256(prefix).hexdigest()))
        frames.append(wire.encode_audio('owner', 'record', 2000, prefix, [first]))
        frames.append(wire.encode_audio('owner', 'record', 2000, body, capture.left[:2]))
    sock = Peer(frames)
    if mode == 'unverified':
        sock.headers = {}
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_timeline=2)
    assert sock.sent == [audio_timeline_ack_frame()]
    assert bool(sock.upgrade) == (mode != 'unverified')
    [blob] = remote.list_blobs('chunks/owner/record/2000')
    receipt = json.loads(blob.stored_metadata['framed_receipt'])
    rows = json.loads(remote.blob(receipt['manifest_path']).data)['frames']
    if mode == 'overlap':
        assert blob.data == body
        assert blob.stored_metadata['listen_stream_v1'] == capture.left[0].packet.stream
        assert [[r['packet']['sequence'] for r in row['listen_cuts_v1']] for row in rows] == [[0], [0, 1]]
        assert rows[-1]['listen_cuts_v1'][0]['offset'] == 250
    elif mode == 'fractional':
        # The existing timeline rule truncates this binary float at 319.
        assert blob.data == body[:640] + body[638:]
        assert rows[-1]['listen_cuts_v1'][0]['offset'] == 319
        capture.windows[blob.name] = type(capture.receipts[0])(**receipt)
        with pytest.raises(ValueError, match='different packet projection'):
            capture.writer().project('record', blob.name, blob.generation)
    else:
        assert 'listen_cuts_v1' not in rows[-1]


@pytest.mark.parametrize('protection', ['standard', 'enhanced'])
async def test_real_opus_receive_to_tagged_frame(capture, monkeypatch, remote, protection):
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: protection)
    monkeypatch.setattr(encryption, 'derive_key', lambda uid: b'b' * 32)
    enable_packet_qa(monkeypatch, UID)
    _window_harness(remote, monkeypatch)
    monkeypatch.setenv('PUSHER_SHARED_SECRET', 'synthetic')
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', storage.upload_audio_chunks_batch)
    archive = Bucket()
    archive.name = 'synthetic-regional'
    client = SimpleNamespace(bucket={remote.name: remote, archive.name: archive}.__getitem__)
    remote.client = client
    monkeypatch.setattr(storage, "_get_storage_client", lambda: client)
    monkeypatch.setattr(live, 'private_cloud_sync_bucket', remote.name)
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', archive.name)
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    published = []
    monkeypatch.setattr(
        raw_audio_read, "receipt_for_path", lambda uid, path, **kw: next(r for r in published if r["path"] == path)
    )
    monkeypatch.setattr(raw_live_route_writes, 'reserve', lambda *a: {'bucket': archive.name})
    monkeypatch.setattr(raw_live_route_writes, 'publish', lambda uid, cid, row: published.append(row))
    monkeypatch.setattr(raw_live_routes, 'committed_receipts', lambda *a, **k: published)
    stack = _Stack(monkeypatch, v2=True, conversation_id='record')
    try:
        monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', 'true')
        stack.host.request.codec = 'opus'
        stack.host.request.client_device_context = None
        stack.host.private_cloud_sync_enabled = True
        stack.receiver.raw_archive.durable = True
        stack.receiver.opus_decoder = _get_opuslib().Decoder(16000, 1)
        ws = FakePusherWebSocket(incoming=[audio_timeline_ack_frame()])
        ws.response_headers = {wire.CAPABILITY: '1'}
        session = await _session(ws, uid=UID)
        stack.host.audio_bytes_send = session.audio_bytes_send
        await _run_receiver_frames(
            stack, [_frame(packet, 0.02, 0.02) for packet in capture.packets] + [_disconnect_frame()]
        )
        await session._audio_bytes_flush()
        _, pcm, cuts = wire.decode_audio(ws.sent[-1], UID, 'record')
        assert pcm == capture.audio
        assert [c.packet.sha256 for c in cuts] == [hashlib.sha256(p).hexdigest() for p in capture.packets]
    finally:
        stack.restore()
    assert len(published) == 1
    app = FastAPI()
    app.include_router(pusher.router)
    with TestClient(app) as test:
        with test.websocket_connect(
            f'/v1/trigger/listen?uid={UID}&sample_rate=16000&audio_timeline=2', headers=Peer.headers
        ) as socket:
            assert (wire.CAPABILITY.encode(), b'1') in socket.extra_headers
            assert socket.receive_bytes() == audio_timeline_ack_frame()
    # Let disconnect drain fully. TestClient cancels the task on context exit.
    sock = Peer(ws.sent)
    await pusher._websocket_util_trigger(sock, UID, 16000, audio_timeline=2)
    assert len(published) == 2
    for blob in [*remote.blobs.values(), *archive.blobs.values()]:
        blob.metageneration = 1
    chunks = storage.list_audio_chunks(UID, 'record', require_archive=True, source_metadata=True, strict_raw=True)
    store, _, _ = setup(protection)
    store.authorize_read = lambda work, *, read_budget: store.authorize(work)
    assert all(r['path'].endswith('.enc') == (protection == 'enhanced') for r in published)
    [(start, duration, refs)] = live.retained_record_units(
        UID, 'record', chunks, client, store.key_for_owner(UID), record_source_proof=True
    )
    work = replace(item(conversation_id='record'), owner_id=UID, capture_at=start, duration_seconds=duration)
    manifest = dict(owner_id=UID, conversation_id='record', capture_at=start, context={}, references=refs)
    result = await bind_packets(client, store, work, manifest)
    [ref] = result['references']
    assert ref['pusher_window_v1'] == published[1]
    assert ref['path'].endswith('.enc') == (protection == 'enhanced')
    [cut] = ref['listen_packets_v1']
    assert cut['path'] == published[0]['path'] and cut['frames'] == 1600
