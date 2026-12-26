"""Record legacy connect failures with real Python sockets and loopback peers."""
import asyncio
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here.parents[2]), str(here.parents[3] / 'backend')]
os.environ.update(OMI_ENV_STAGE='local', MODULATE_API_KEY='unused', FIRESTORE_EMULATOR_HOST='127.0.0.1:8085',
                  ENCRYPTION_SECRET='synthetic' * 8, GOOGLE_CLOUD_PROJECT='demo-fallback', REDIS_DB_HOST='127.0.0.1')

import websockets
from parity.port_goldens.snapshot import compact
from utils.stt import streaming as stt

pcm = b'\x01\x00' * 16000


async def record(primary, language):
    attempts = []
    sent = []
    batches = []
    paths = []
    if primary == 'soniox':
        responses = ['{', '[]', json.dumps(dict(type='partial_utterance', text='preview', start_ms=10)),
                     json.dumps(dict(type='utterance', utterance=dict(
                         text=' Test ', start_ms=10, duration_ms=170, speaker=2, language='en')))]
    else:
        responses = ['{', '[]', json.dumps(dict(text='Test', start=0.01, end=0.18, speaker='SPEAKER_01',
                                                 is_user=False, person_id=None))]
    delivered = asyncio.Event()

    async def serve(ws):
        paths.append(ws.path)
        if primary == 'modulate':
            await ws.send('{"type":"ready"}')
        assert await ws.recv() == pcm
        sent.append('pcm')
        for msg in responses:
            await ws.send(msg)
        if primary == 'modulate':
            sent.append(await ws.recv())
            await ws.send('{"type":"flushed"}')
        sent.append(await ws.recv())
        if primary == 'soniox':
            await ws.send('{"type":"done"}')

    def emit(batch):
        batches.append(batch)
        delivered.set()

    async def reject():
        attempts.append(primary)
        raise RuntimeError('503')

    async def modulate():
        attempts.append('modulate')
        connect = websockets.connect

        def redirect(uri, **kwargs):
            path = uri.split('.com', 1)[1].replace('api_key=unused&', '')
            assert 'api_key' not in path
            return connect('ws://' + host + path, **kwargs)

        with patch.object(stt.websockets, 'connect', redirect):
            return await stt.process_audio_modulate(emit, 16000, language)

    async def parakeet():
        attempts.append('parakeet')
        with patch.dict(os.environ, HOSTED_PARAKEET_API_URL='http://' + host):
            return await stt.process_audio_parakeet(emit, language, 16000, 1)

    async with websockets.serve(serve, '127.0.0.1', 0) as server:
        host = '127.0.0.1:' + str(server.sockets[0].getsockname()[1])
        stream, actual = await stt.connect_stt_socket_with_fallback(
            primary_service=stt.STTService(primary), connect_primary=reject, use_config=False,
            connect_modulate=modulate if primary == 'soniox' else None,
            connect_parakeet=parakeet if primary == 'modulate' else None)
        assert stream.send(pcm)
        await delivered.wait()
        if hasattr(stream, 'checkpoint_flush'):
            await stream.checkpoint_flush()
        await stream.drain_and_close()
    assert attempts == [primary, actual.value] and len(paths) == 1
    return dict(attempts=attempts, language=language, path=paths[0], sent=sent, responses=responses, batches=batches)


async def main():
    rows = [await asyncio.wait_for(record(primary, language), 14)
            for primary, language in [('soniox', 'en'), ('soniox', 'multi'), ('modulate', 'en')]]
    here.joinpath('fallback.json').write_bytes(compact(rows) + b'\n')


asyncio.run(main())
