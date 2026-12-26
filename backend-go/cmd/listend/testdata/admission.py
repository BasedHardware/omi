"""Record public listen refusal frames against a loopback FastAPI server."""

import asyncio
import base64
import json
import os
import re
import socket
import sys
from pathlib import Path
from unittest.mock import patch

def loopback_only(event, args):
    if event == 'socket.connect':
        _, addr = args
        if isinstance(addr, tuple) and addr[0] not in ('127.0.0.1', '::1'):
            raise OSError('listen recorder requires loopback')


sys.addaudithook(loopback_only)
here = Path(__file__).resolve().parent
sys.path[:0] = [str(here.parents[2]), str(here.parents[3] / 'backend')]
redis_addr = os.environ['REDIS_TEST_ADDR']
project = sys.argv[1]
assert re.fullmatch('demo-[a-z0-9-]+', project)
assert all(re.fullmatch(r'127[.]0[.]0[.]1:[0-9]+', addr) for addr in (redis_addr, os.environ['FIRESTORE_EMULATOR_HOST']))
os.environ.update(
    ENCRYPTION_SECRET='synthetic' * 8,
    GOOGLE_CLOUD_PROJECT=project,
    FIRESTORE_PROJECT=project,
    REDIS_DB_HOST='127.0.0.1',
    REDIS_DB_PORT=redis_addr.split(':')[1],
    REDIS_DB_PASSWORD=os.environ['REDIS_TEST_PASSWORD'],
    OMI_ENV_STAGE='local',
    LISTEN_EDGE_TRUSTED_CIDRS='127.0.0.1/32',
    ADMIN_KEY='apitest-admin-key-0123456789abcdef',
)

import uvicorn
import websockets
from fastapi import FastAPI
from parity.port_goldens.snapshot import Emulator, changed_documents, compact, loopback_emulator_host
from routers import transcribe
from routers.listen import receiver
from routers.listen.producer_wait import EarlyPackets
from routers.listen.runtime import ListenSessionRuntime
from utils.ws_drain import LISTEN_DRAIN, ListenDrainMiddleware

app = FastAPI()
app.include_router(transcribe.router)
app.add_middleware(ListenDrainMiddleware)
cid = '123e4567-e89b-12d3-a456-426614174000'
mobile = '/v4/listen'
web = '/v4/web/listen'
words = '/v4/live-words'
cases = [
    (mobile, '', None),
    (words, '', None),
    (mobile, 'malformed', None),
    (mobile, 'deleted', None),
    (words, 'deleted', None),
    (mobile + '?sample_rate=oops', 'invalid', None),
    (mobile + '?channels=oops', 'invalid', None),
    (mobile + '?codec=lc3&sample_rate=16000', 'lc3', None),
    (mobile + '?codec=opus&sample_rate=44100', 'opus', None),
    (mobile + '?codec=opus_fs320&sample_rate=22050', 'opusfs', None),
    (mobile + '?sample_rate=-1', 'negative', None),
    (mobile + '?sample_rate=16000&sample_rate=7', 'repeat', None),
    (mobile + '?sample_rate=7&client_conversation_id=' + cid, 'tombstone', None),
    (mobile + '?include_speech_profile=oops', 'invalid', None),
    (mobile + '?conversation_timeout=oops', 'invalid', None),
    (mobile + '?create_speakers=oops', 'invalid', None),
    (mobile + '?codec=pcm8&sample_rate=0&channels=2&language=auto&stt_service=soniox&source=phone'
     '&include_speech_profile=false&conversation_timeout=30&custom_stt=enabled&onboarding=enabled'
     '&speaker_auto_assign=enabled&create_speakers=false&vad_gate=disabled&call_id=test&conversation_role=meeting'
     '&speech_profile_redo=enabled&screen_evidence=enabled&local_preview=enabled', 'options', None),
    (web, '', None),
    (web, '', b'binary'),
    (web, '', '{'),
    (web, '', '[]'),
    (web, '', '{"type":"auth"}'),
    (web, 'deleted', None),
    (web + '?sample_rate=7', 'web', None),
] + [(mobile + '?sample_rate=7', 'burst', None)] * 4


async def observe(origin, path, user, first, *, device=False):
    headers = {"X-App-Platform": "ios", "X-Device-Id-Hash": "ABCDe012"} if device else {}
    if user:
        token = os.environ['ADMIN_KEY'] + 'uid-test-' + user
        if path.startswith(web):
            first = json.dumps(dict(type='auth', token=token))
        else:
            headers['Authorization'] = 'bad' if user == 'malformed' else 'Bearer ' + token
    frames = []
    try:
        async with websockets.connect(origin + path, extra_headers=headers, close_timeout=1) as ws:
            if first is not None:
                await ws.send(first)
            try:
                while True:
                    frames.append(json.loads(await asyncio.wait_for(ws.recv(), 6)))
            except websockets.ConnectionClosed as exc:
                assert exc.code != 1006, (path, exc)
                return [frames, exc.code, exc.reason]
    except websockets.InvalidStatusCode as exc:
        return [exc.status_code]


async def replay_claims(origin, edge):
    """Compare actual receiver consumption, including a disconnect while packets are held."""
    controls = json.loads((here / 'claims.json').read_bytes())
    seen = []
    decoded = []
    done = asyncio.Event()
    parse = receiver.parse_live_frame

    def observe_claim(claim, size):
        seen.append((len(decoded), claim['id']))
        return parse(claim, size)

    async def transcriber(buffer, *, force=False):
        if buffer:
            decoded.append(bytes(buffer))
            buffer.clear()

    async def receive(request):
        assert request.listen_edge == edge
        host = ListenSessionRuntime(request)
        host.receiver = receiver.ListenReceiver(host, [], {})
        host.receiver._flush_stt_buffer = transcriber
        early = host.early_packets = EarlyPackets(request.websocket)
        try:
            await asyncio.wait_for(early.left.wait(), 5)
            await host.receiver.receive_data()
            assert host.state.close_code == 1000
        finally:
            await early.close()
        done.set()

    subject = base64.urlsafe_b64encode(b'{"sub":"uid-test-frames"}').decode().rstrip('=')
    token = os.environ['ADMIN_KEY'] + 'fixture.' + subject + '.test'
    with patch.object(transcribe, 'run_listen_session', receive), patch.object(receiver, 'parse_live_frame', observe_claim):
        async with websockets.connect(
            origin + mobile + '?codec=pcm16&sample_rate=16000&source=phone',
            extra_headers={'Authorization': 'Bearer ' + token},
        ) as ws:
            for i, control in enumerate(controls):
                await ws.send(controls[0]['text'])
                await ws.send(control['text'])
                await ws.send(bytes([i]) * 4)
                await ws.send(bytes(4))
        await asyncio.wait_for(done.wait(), 8)
    # Both the source map and the archive parse the same claim.
    assert set(seen) == {(2 * i, c['after_first']) for i, c in enumerate(controls)}, seen
    assert decoded == [b for i in range(len(controls)) for b in (bytes([i]) * 4, bytes(4))]


async def main():
    db = Emulator(loopback_emulator_host(), project)
    db.seed({
        'account_deletions/uid-test-deleted': {'fields': {'wipe_status': {'stringValue': 'pending_deletion'}}},
        'users/uid-test-tombstone/deleted_conversations/' + cid: {'fields': {'deleted': {'booleanValue': True}}},
    })
    before = db.dump()
    record = sys.argv[2] == '--record'
    if record:
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        origin = 'ws://127.0.0.1:' + str(sock.getsockname()[1])
    else:
        sock = socket.socket(fileno=3)
        origin = sys.argv[2]
    assert re.fullmatch(r'ws://127[.]0[.]0[.]1:[0-9]+', origin)
    server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error', proxy_headers=False))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        while not server.started:
            if task.done():
                await task
                raise RuntimeError('server exited')
            await asyncio.sleep(0.01)
        rows = [await observe(origin, *case) for case in cases]
        await replay_claims(origin, not record)
        LISTEN_DRAIN.closing = True
        rows.append(await observe(origin, web, '', None))
        assert not changed_documents(before, db.dump())
        path = here / 'admission.json'
        if record:
            path.write_bytes(compact(rows) + b'\n')
        else:
            expected = json.loads(path.read_bytes())
            for i, (got, want) in enumerate(zip(rows, expected, strict=True)):
                assert got == want, (i, got, want)
    finally:
        server.should_exit = True
        await task


if __name__ == '__main__':
    asyncio.run(main())
